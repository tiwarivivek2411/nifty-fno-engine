import threading
import uuid
from datetime import datetime
from typing import Dict, List, Optional

from .algorithms.base import BaseAlgorithm
from .data_feed import parse_timeframe
from .execution_modes import ExecutionPlanBuilder, MissingOptionQuoteError, QuoteProvider
from .models import (
    DTEMode,
    ExecutionMode,
    OptionContract,
    OrderLeg,
    Position,
    SLTPMode,
    SLTPState,
    now_ist_str,
)
from .nifty_universe import NiftyUniverse
from .paper_ledger import PaperTradeLedger
from .risk_manager import AlgoCapitalPool, RiskManager
from .sl_tp_engine import SLTPEvaluator, build_sl_tp_state


class PaperTradingEngine:
    """
    Core NIFTY F&O Paper Trading Engine.
    - Starting account balance: 10,00,000 INR (10 Lakh)
    - Plain Option Buy: max 5% of account value
    - Hedged Option Buy / Hedged Option Sell: max 10% of account value
    - Supports 6 SL/TP modes with 10x-20x equity-baseline scaling
    - Persists all trades & confirmed P&L to CSV + JSONL + portfolio_state.json
    """

    def __init__(
        self,
        algorithm: BaseAlgorithm,
        execution_mode: ExecutionMode,
        sl_tp_preset: str,
        config: dict,
        universe: Optional[NiftyUniverse] = None,
        quote_provider: Optional[QuoteProvider] = None,
        ledger: Optional[PaperTradeLedger] = None,
        angel_client=None,
        strike_offset: str = "ATM",
        hedge_width_steps: Optional[int] = None,
        auto_square_off: bool = True,
        restore_state: bool = True,
        sync_every_bar: bool = True,
        timeframe: str = "1m",
        dte_mode: str = DTEMode.INCLUDE_0DTE.value,
        use_broker_margin: bool = True,
        capital_pool: Optional[AlgoCapitalPool] = None,
        algo_key: Optional[str] = None,
    ):
        self.algorithm = algorithm
        self.execution_mode = (
            execution_mode
            if isinstance(execution_mode, ExecutionMode)
            else ExecutionMode(execution_mode)
        )
        self.sl_tp_preset = sl_tp_preset
        self.config = config
        self.strike_offset = str(strike_offset or "ATM").strip().upper()
        self.hedge_width_steps = hedge_width_steps
        self.auto_square_off = auto_square_off
        self.restore_state = restore_state
        self.sync_every_bar = sync_every_bar
        self.timeframe = parse_timeframe(timeframe)[0]
        self.dte_mode = (
            dte_mode if isinstance(dte_mode, DTEMode) else DTEMode(str(dte_mode).upper())
        )
        if self.dte_mode == DTEMode.NEXT_WEEK:
            self.min_dte = 7
        elif self.dte_mode in (DTEMode.NO_0DTE, DTEMode.MONTHLY_ONLY):
            self.min_dte = 1
        else:
            self.min_dte = 0

        nifty_cfg = config.get("nifty", {})
        self.universe = universe or NiftyUniverse(
            lot_size=int(nifty_cfg.get("lot_size", 75)),
            strike_step=int(nifty_cfg.get("strike_step", 50)),
            expiry_weekday=int(nifty_cfg.get("expiry_weekday", 3)),
        )
        self.quote_provider = quote_provider or QuoteProvider(
            angel_client=angel_client,
            default_iv=float(nifty_cfg.get("default_iv", 0.14)),
            risk_free_rate=float(nifty_cfg.get("risk_free_rate", 0.065)),
        )
        self.risk_manager = RiskManager(config)
        self.plan_builder = ExecutionPlanBuilder(
            universe=self.universe,
            quote_provider=self.quote_provider,
            config=config,
            angel_client=angel_client,
            use_broker_margin=use_broker_margin,
        )

        paper_cfg = config.get("paper_trading", {})
        self.ledger = ledger or PaperTradeLedger(
            starting_balance=self.risk_manager.starting_balance,
            csv_path=paper_cfg.get("trades_csv", "data/paper_trades/paper_trades.csv"),
            jsonl_path=paper_cfg.get("trades_jsonl", "data/paper_trades/trades.jsonl"),
            state_path=paper_cfg.get("state_json", "data/paper_trades/portfolio_state.json"),
        )

        self.starting_balance = self.risk_manager.starting_balance
        self.capital_pool = capital_pool
        self.algo_key = (algo_key or algorithm.name).strip()
        self.realized_pnl = 0.0
        self.total_charges = 0.0
        self.closed_trades_count = 0
        self.wins_count = 0
        self.open_positions: List[Position] = []
        self.closed_positions: List[Position] = []
        self.last_spot: float = 0.0
        self.last_timestamp: str = ""
        self.rejected_trades: List[dict] = []
        self._lock = threading.RLock()

        if self.restore_state:
            self._restore_state()
        self._sync_state()

    @property
    def account_value(self) -> float:
        return round(self.starting_balance + self.realized_pnl, 2)

    @property
    def margin_locked(self) -> float:
        return round(sum(p.margin_used for p in self.open_positions), 2)

    @property
    def available_margin(self) -> float:
        return round(max(0.0, self.account_value - self.margin_locked), 2)

    @property
    def unrealized_pnl(self) -> float:
        return round(sum(p.current_mtm_pnl() for p in self.open_positions), 2)

    def _parse_dt(self, ts) -> datetime:
        if isinstance(ts, datetime):
            return ts
        if hasattr(ts, "to_pydatetime"):
            return ts.to_pydatetime()
        if ts:
            s = str(ts).strip()
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%d-%m-%Y %H:%M"):
                try:
                    return datetime.strptime(s[:19], fmt)
                except ValueError:
                    continue
            try:
                return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
            except ValueError:
                pass
        return datetime.now()

    def _update_quotes(self, quotes: Optional[Dict[str, float]]) -> None:
        if not quotes:
            return
        for k, v in quotes.items():
            try:
                self.quote_provider.update_quote(k, float(v))
            except (TypeError, ValueError):
                continue

    def _is_expiry_cutoff(self, current_dt: datetime, pos: Optional[Position] = None) -> bool:
        if not self.auto_square_off:
            return False
        sq_time = self.config.get("nifty", {}).get("auto_square_off_time", "15:15")
        hh, mm = [int(x) for x in sq_time.split(":")]
        curr_mins = current_dt.hour * 60 + current_dt.minute
        cutoff_mins = hh * 60 + mm
        if curr_mins < cutoff_mins:
            return False
        if pos is not None:
            for leg in pos.legs:
                exp_dt = NiftyUniverse.parse_expiry_date(leg.contract.expiry)
                if exp_dt is not None and exp_dt.date() == current_dt.date():
                    return True
            return False
        if self.universe.expiries:
            active_exps = self.universe._active_expiries(current_dt, min_dte=self.min_dte)
            if active_exps:
                nearest_dt = NiftyUniverse.parse_expiry_date(active_exps[0])
                if nearest_dt is not None:
                    return nearest_dt.date() == current_dt.date()
        if self.dte_mode == DTEMode.NO_0DTE:
            return False
        exp_weekday = int(self.config.get("nifty", {}).get("expiry_weekday", 3))
        return current_dt.weekday() == exp_weekday

    def _is_zero_dte_position(self, pos: Position, current_dt: datetime) -> bool:
        for leg in pos.legs:
            exp_dt = NiftyUniverse.parse_expiry_date(leg.contract.expiry)
            if exp_dt is not None and exp_dt.date() <= current_dt.date():
                return True
        return False

    def _position_expired(self, pos: Position, current_dt: datetime) -> bool:
        for leg in pos.legs:
            exp_dt = NiftyUniverse.parse_expiry_date(leg.contract.expiry)
            if exp_dt is not None and exp_dt.date() < current_dt.date():
                return True
        return False

    def _refresh_open_positions(self, spot_price: float, current_dt: datetime) -> List[Position]:
        """Updates MTM prices from real quotes and evaluates SL/TP & expiry auto square-off."""
        closed_now: List[Position] = []
        ts_str = current_dt.strftime("%Y-%m-%d %H:%M:%S")
        global_cutoff = self._is_expiry_cutoff(current_dt)

        for pos in list(self.open_positions):
            pos.current_spot = spot_price
            for leg in pos.legs:
                px = self.quote_provider.get_option_price(
                    leg.contract, spot_price, current_dt=current_dt
                )
                if px is not None and px > 0:
                    leg.current_price = float(px)
            pos.unrealized_pnl = pos.current_mtm_pnl()

            # 1. Check SL/TP
            triggered, reason, _ = SLTPEvaluator.evaluate(pos)
            if triggered:
                self._close_position(pos, ts_str, reason or "SL_TP_TRIGGER")
                closed_now.append(pos)
                continue

            # 2. If NO_0DTE mode, exit any open position whose contract has reached 0 DTE
            if self.dte_mode == DTEMode.NO_0DTE and self._is_zero_dte_position(pos, current_dt):
                self._close_position(pos, ts_str, "NO_0DTE_ROLL_EXIT")
                closed_now.append(pos)
                continue

            # 3. Check Auto Square-off (15:15 on expiry day or already-expired contract)
            pos_cutoff = self._is_expiry_cutoff(current_dt, pos=pos)
            if self.auto_square_off and (pos_cutoff or self._position_expired(pos, current_dt)):
                self._close_position(pos, ts_str, "AUTO_SQUARE_OFF_EXPIRY")
                closed_now.append(pos)

        return closed_now

    def on_tick(
        self,
        spot_price: float,
        quotes: Optional[Dict[str, float]] = None,
        timestamp: Optional[str] = None,
    ) -> dict:
        """
        Processes a live NIFTY tick (e.g. from Angel WebSocket or /webhook/tick).
        Continuously monitors SL/TP on open positions.
        """
        with self._lock:
            self.last_spot = float(spot_price)
            dt = self._parse_dt(timestamp)
            self.last_timestamp = dt.strftime("%Y-%m-%d %H:%M:%S")
            self._update_quotes(quotes)
            closed = self._refresh_open_positions(self.last_spot, dt)
            if self.sync_every_bar or closed:
                self._sync_state()
            return {
                "spot": self.last_spot,
                "closed_positions": [p.position_id for p in closed],
                "open_positions": len(self.open_positions),
                "unrealized_pnl": self.unrealized_pnl,
                "realized_pnl": self.realized_pnl,
            }

    def on_candle(
        self,
        candle: dict,
        quotes: Optional[Dict[str, float]] = None,
        expiry: Optional[str] = None,
    ) -> dict:
        """
        Processes a NIFTY OHLC candle, refreshes SL/TP on open positions,
        runs the algorithm to generate BULLISH/BEARISH/HOLD, and executes paper trades.
        """
        with self._lock:
            spot_price = float(candle["close"])
            self.last_spot = spot_price
            dt = self._parse_dt(candle.get("timestamp"))
            ts_str = dt.strftime("%Y-%m-%d %H:%M:%S")
            self.last_timestamp = ts_str

            self._update_quotes(quotes)
            closed_on_sltp = self._refresh_open_positions(spot_price, dt)

            self.algorithm.on_data(candle)
            bias = self.algorithm.generate_bias()

            opened_pos: Optional[Position] = None
            closed_on_reverse: List[Position] = []

            if bias in ("BULLISH", "BEARISH"):
                # Close opposite-bias positions first
                for pos in list(self.open_positions):
                    if pos.bias != bias:
                        self._close_position(pos, ts_str, f"SIGNAL_REVERSE_TO_{bias}")
                        closed_on_reverse.append(pos)

                same_bias_open = any(p.bias == bias for p in self.open_positions)
                can_open = (
                    not same_bias_open
                    and len(self.open_positions) < self.risk_manager.max_open_positions
                    and not self._is_expiry_cutoff(dt)
                )
                if can_open:
                    opened_pos = self._open_position(
                        bias=bias,
                        spot_price=spot_price,
                        ts_str=ts_str,
                        current_dt=dt,
                        expiry=expiry,
                    )

            if self.sync_every_bar or opened_pos or closed_on_sltp or closed_on_reverse:
                self._sync_state()
            return {
                "timestamp": ts_str,
                "spot": spot_price,
                "algo": self.algorithm.name,
                "bias": bias,
                "opened": opened_pos.position_id if opened_pos else None,
                "closed_sl_tp": [p.position_id for p in closed_on_sltp],
                "closed_reverse": [p.position_id for p in closed_on_reverse],
                "account_value": self.account_value,
                "realized_pnl": self.realized_pnl,
                "unrealized_pnl": self.unrealized_pnl,
            }

    def apply_external_signal(
        self,
        bias: str,
        spot_price: float,
        timestamp: Optional[str] = None,
        quotes: Optional[Dict[str, float]] = None,
        expiry: Optional[str] = None,
    ) -> dict:
        """Thread-safe handler for external directional/exit signals (e.g. /webhook/signal)."""
        with self._lock:
            dt = self._parse_dt(timestamp)
            ts_str = dt.strftime("%Y-%m-%d %H:%M:%S")
            self._update_quotes(quotes)
            self.last_spot = float(spot_price)
            self.last_timestamp = ts_str
            self._refresh_open_positions(self.last_spot, dt)

            if bias in {"EXIT", "FLAT"}:
                closed = self.square_off_all(reason="WEBHOOK_EXIT", timestamp=ts_str)
                return {"action": "SQUARED_OFF", "closed": [p.position_id for p in closed]}

            for pos in list(self.open_positions):
                if pos.bias != bias:
                    self._close_position(pos, ts_str, f"WEBHOOK_REVERSE_TO_{bias}")

            opened = None
            can_open = (
                not any(p.bias == bias for p in self.open_positions)
                and len(self.open_positions) < self.risk_manager.max_open_positions
                and not self._is_expiry_cutoff(dt)
            )
            if can_open:
                opened = self._open_position(
                    bias=bias,
                    spot_price=self.last_spot,
                    ts_str=ts_str,
                    current_dt=dt,
                    expiry=expiry,
                )
            self._sync_state()
            return {
                "action": bias,
                "opened": opened.position_id if opened else None,
                "account_value": self.account_value,
            }

    def _open_position(
        self,
        bias: str,
        spot_price: float,
        ts_str: str,
        current_dt: datetime,
        expiry: Optional[str] = None,
    ) -> Optional[Position]:
        if expiry is None and self.dte_mode == DTEMode.MONTHLY_ONLY and hasattr(self.universe, "get_monthly_expiry"):
            expiry = self.universe.get_monthly_expiry(current_dt, min_dte=self.min_dte)
        try:
            spec = self.plan_builder.build_trade_spec(
                bias=bias,
                execution_mode=self.execution_mode,
                spot_price=spot_price,
                strike_offset=self.strike_offset,
                hedge_width_steps=self.hedge_width_steps,
                current_dt=current_dt,
                expiry=expiry,
                min_dte=self.min_dte,
            )
        except MissingOptionQuoteError as exc:
            self.rejected_trades.append(
                {
                    "timestamp": ts_str,
                    "algo": self.algorithm.name,
                    "mode": self.execution_mode.value,
                    "reason": str(exc),
                }
            )
            return None

        if self.dte_mode == DTEMode.NO_0DTE:
            for ls in spec.get("leg_specs", []):
                exp_dt = NiftyUniverse.parse_expiry_date(ls["contract"].expiry)
                if exp_dt is not None and exp_dt.date() <= current_dt.date():
                    self.rejected_trades.append(
                        {
                            "timestamp": ts_str,
                            "algo": self.algorithm.name,
                            "mode": self.execution_mode.value,
                            "reason": f"NO_0DTE mode blocked 0 DTE contract {ls['contract'].symbol}",
                        }
                    )
                    return None

        effective_available = self.available_margin
        if self.capital_pool is not None:
            effective_available = min(effective_available, self.capital_pool.available_for(self.algo_key))

        sizing = self.risk_manager.calculate_lots(
            cost_or_margin_per_lot=spec["cost_per_lot"],
            execution_mode=self.execution_mode,
            account_value=self.account_value,
            available_margin=effective_available,
        )
        lots = int(sizing["lots"])
        if lots < 1:
            self.rejected_trades.append(
                {
                    "timestamp": ts_str,
                    "algo": self.algorithm.name,
                    "mode": self.execution_mode.value,
                    "reason": f"Insufficient allocation budget ({sizing['budget']}) for 1 lot cost ({spec['cost_per_lot']})",
                }
            )
            return None

        legs = self.plan_builder.instantiate_legs(spec["leg_specs"], lots=lots)
        margin_used = round(spec["cost_per_lot"] * lots, 2)
        naked_est = round(spec["naked_margin_per_lot"] * lots, 2)
        margin_saved = round(spec["margin_saved_per_lot"] * lots, 2)
        max_profit = (
            round(spec["max_profit_per_lot"] * lots, 2)
            if spec["max_profit_per_lot"] != float("inf")
            else float("inf")
        )
        max_loss = round(spec["max_loss_per_lot"] * lots, 2)

        sl_state = build_sl_tp_state(
            preset_name=self.sl_tp_preset,
            config=self.config,
            entry_atr_pct=self.algorithm.current_atr_pct(),
        )

        pos = Position(
            position_id=f"POS-{uuid.uuid4().hex[:8].upper()}",
            algo_name=self.algorithm.name,
            execution_mode=self.execution_mode,
            sl_tp_preset=self.sl_tp_preset,
            bias=bias,
            legs=legs,
            entry_time=ts_str,
            entry_spot=spot_price,
            capital_allocated=margin_used,
            margin_used=margin_used,
            naked_margin_estimate=naked_est,
            margin_saved=margin_saved,
            max_profit_estimate=max_profit,
            max_loss_estimate=max_loss,
            sl_state=sl_state,
            current_spot=spot_price,
        )
        self.open_positions.append(pos)
        if self.capital_pool is not None:
            self.capital_pool.reserve(self.algo_key, pos.position_id, margin_used)
        self.ledger.record_entry(pos, account_balance=self.account_value)
        return pos

    def _close_position(self, pos: Position, ts_str: str, reason: str) -> None:
        if pos not in self.open_positions:
            return
        turnovers = []
        for leg in pos.legs:
            leg.exit_price = leg.current_price
            turnovers.append(leg.entry_price * leg.qty)
            turnovers.append(leg.exit_price * leg.qty)

        gross_pnl = pos.current_mtm_pnl()
        charges = self.risk_manager.estimate_charges(turnovers)
        net_pnl = round(gross_pnl - charges, 2)

        pos.status = "CLOSED"
        pos.exit_time = ts_str
        pos.exit_reason = reason
        pos.realized_pnl = gross_pnl
        pos.charges = charges
        pos.net_pnl = net_pnl
        pos.unrealized_pnl = 0.0

        self.open_positions.remove(pos)
        if self.capital_pool is not None:
            self.capital_pool.release(self.algo_key, pos.position_id)
        self.closed_positions.append(pos)
        self.closed_trades_count += 1
        if net_pnl > 0:
            self.wins_count += 1
        self.realized_pnl = round(self.realized_pnl + net_pnl, 2)
        self.total_charges = round(self.total_charges + charges, 2)

        self.ledger.record_exit(pos, account_balance_after=self.account_value)

    def square_off_all(self, reason: str = "MANUAL_SQUARE_OFF", timestamp: Optional[str] = None) -> List[Position]:
        with self._lock:
            ts_str = timestamp or self.last_timestamp or now_ist_str()
            closed = list(self.open_positions)
            for pos in closed:
                self._close_position(pos, ts_str, reason)
            self._sync_state()
            return closed

    def get_summary(self) -> dict:
        with self._lock:
            total_closed = self.closed_trades_count
            wins = self.wins_count
            win_rate = round((wins / total_closed) * 100.0, 2) if total_closed > 0 else 0.0
            return {
                "algo": self.algorithm.name,
                "execution_mode": self.execution_mode.value,
                "sl_tp_preset": self.sl_tp_preset,
                "timeframe": self.timeframe,
                "dte_mode": self.dte_mode.value,
                "strike_offset": self.strike_offset,
                "starting_balance": self.starting_balance,
                "account_value": self.account_value,
                "available_margin": self.available_margin,
                "margin_locked": self.margin_locked,
                "realized_pnl": self.realized_pnl,
                "unrealized_pnl": self.unrealized_pnl,
                "total_charges": self.total_charges,
                "return_pct": round((self.realized_pnl / self.starting_balance) * 100.0, 2),
                "open_positions_count": len(self.open_positions),
                "closed_trades_count": total_closed,
                "wins_count": wins,
                "win_rate_pct": win_rate,
                "last_spot": self.last_spot,
                "last_timestamp": self.last_timestamp,
                "open_positions": [
                    {
                        "position_id": p.position_id,
                        "bias": p.bias,
                        "entry_time": p.entry_time,
                        "entry_spot": p.entry_spot,
                        "capital_allocated": p.capital_allocated,
                        "margin_used": p.margin_used,
                        "naked_margin_estimate": p.naked_margin_estimate,
                        "margin_saved": p.margin_saved,
                        "max_profit_estimate": (
                            None if p.max_profit_estimate == float("inf") else p.max_profit_estimate
                        ),
                        "max_loss_estimate": p.max_loss_estimate,
                        "unrealized_pnl": p.unrealized_pnl,
                        "sl_state": {
                            "preset_name": p.sl_state.preset_name,
                            "mode": p.sl_state.mode.value,
                            "multiplier": p.sl_state.multiplier,
                            "sl_pct": p.sl_state.sl_pct,
                            "tp_pct": p.sl_state.tp_pct,
                            "trail_pct": p.sl_state.trail_pct,
                            "breakeven_trigger_pct": p.sl_state.breakeven_trigger_pct,
                            "steps": p.sl_state.steps,
                            "atr_sl_mult": p.sl_state.atr_sl_mult,
                            "atr_tp_mult": p.sl_state.atr_tp_mult,
                            "entry_atr_pct": p.sl_state.entry_atr_pct,
                            "peak_pnl_pct": p.sl_state.peak_pnl_pct,
                            "active_sl_pct": p.sl_state.active_sl_pct,
                            "breakeven_armed": p.sl_state.breakeven_armed,
                            "initialized": p.sl_state.initialized,
                        },
                        "legs": [
                            {
                                "seq": l.execution_seq,
                                "role": l.leg_role,
                                "side": l.side,
                                "symbol": l.contract.symbol,
                                "token": l.contract.token,
                                "strike": l.contract.strike,
                                "option_type": l.contract.option_type,
                                "expiry": l.contract.expiry,
                                "lot_size": l.contract.lot_size,
                                "exchange": l.contract.exchange,
                                "lots": l.lots,
                                "qty": l.qty,
                                "entry_price": l.entry_price,
                                "current_price": l.current_price,
                            }
                            for l in p.legs
                        ],
                    }
                    for p in self.open_positions
                ],
            }

    def _restore_state(self) -> None:
        state = self.ledger.read_portfolio_state()
        if not state:
            return
        if (
            state.get("algo") != self.algorithm.name
            or state.get("execution_mode") != self.execution_mode.value
            or state.get("sl_tp_preset") != self.sl_tp_preset
            or (state.get("timeframe") and state.get("timeframe") != self.timeframe)
            or (state.get("dte_mode") and state.get("dte_mode") != self.dte_mode.value)
            or (state.get("strike_offset") and str(state.get("strike_offset")).upper() != self.strike_offset)
        ):
            return
        try:
            self.realized_pnl = float(state.get("realized_pnl", 0.0) or 0.0)
            self.total_charges = float(state.get("total_charges", 0.0) or 0.0)
            self.closed_trades_count = int(state.get("closed_trades_count", 0) or 0)
            if "wins_count" in state:
                self.wins_count = int(state.get("wins_count", 0) or 0)
            else:
                win_rate = float(state.get("win_rate_pct", 0.0) or 0.0)
                self.wins_count = int(round((win_rate / 100.0) * self.closed_trades_count))
            self.last_spot = float(state.get("last_spot", 0.0) or 0.0)
            self.last_timestamp = str(state.get("last_timestamp", "") or "")

            restored: List[Position] = []
            for pdata in state.get("open_positions", []):
                legs_raw = pdata.get("legs", [])
                if not legs_raw or "token" not in legs_raw[0]:
                    continue
                legs = [
                    OrderLeg(
                        leg_role=l["role"],
                        side=l["side"],
                        contract=OptionContract(
                            symbol=l["symbol"],
                            token=str(l["token"]),
                            strike=float(l["strike"]),
                            option_type=l["option_type"],
                            expiry=l["expiry"],
                            lot_size=int(l.get("lot_size", self.universe.lot_size)),
                            exchange=l.get("exchange", "NFO"),
                            underlying="NIFTY",
                        ),
                        qty=int(l["qty"]),
                        lots=int(l.get("lots", max(1, int(l["qty"]) // self.universe.lot_size))),
                        entry_price=float(l["entry_price"]),
                        current_price=float(l.get("current_price", l["entry_price"])),
                        execution_seq=int(l.get("seq", 1)),
                    )
                    for l in legs_raw
                ]
                sl_raw = pdata.get("sl_state") or {}
                if sl_raw:
                    sl_state = SLTPState(
                        preset_name=sl_raw.get("preset_name", self.sl_tp_preset),
                        mode=SLTPMode(sl_raw["mode"]),
                        multiplier=int(sl_raw.get("multiplier", 15)),
                        sl_pct=float(sl_raw.get("sl_pct", 0.30)),
                        tp_pct=float(sl_raw.get("tp_pct", 0.60)),
                        trail_pct=float(sl_raw.get("trail_pct", 0.0)),
                        breakeven_trigger_pct=float(sl_raw.get("breakeven_trigger_pct", 0.0)),
                        steps=list(sl_raw.get("steps", [])),
                        atr_sl_mult=float(sl_raw.get("atr_sl_mult", 1.5)),
                        atr_tp_mult=float(sl_raw.get("atr_tp_mult", 3.0)),
                        entry_atr_pct=float(sl_raw.get("entry_atr_pct", 0.0)),
                        peak_pnl_pct=float(sl_raw.get("peak_pnl_pct", 0.0)),
                        active_sl_pct=float(sl_raw.get("active_sl_pct", -0.30)),
                        breakeven_armed=bool(sl_raw.get("breakeven_armed", False)),
                        initialized=bool(sl_raw.get("initialized", False)),
                    )
                else:
                    sl_state = build_sl_tp_state(self.sl_tp_preset, self.config)

                max_prof = pdata.get("max_profit_estimate")
                restored.append(
                    Position(
                        position_id=pdata["position_id"],
                        algo_name=self.algorithm.name,
                        execution_mode=self.execution_mode,
                        sl_tp_preset=self.sl_tp_preset,
                        bias=pdata["bias"],
                        legs=legs,
                        entry_time=pdata["entry_time"],
                        entry_spot=float(pdata.get("entry_spot", self.last_spot)),
                        capital_allocated=float(pdata.get("capital_allocated", pdata.get("margin_used", 0.0))),
                        margin_used=float(pdata.get("margin_used", 0.0)),
                        naked_margin_estimate=float(pdata.get("naked_margin_estimate", 0.0)),
                        margin_saved=float(pdata.get("margin_saved", 0.0)),
                        max_profit_estimate=float("inf") if max_prof is None else float(max_prof),
                        max_loss_estimate=float(pdata.get("max_loss_estimate", 0.0)),
                        sl_state=sl_state,
                        current_spot=self.last_spot,
                        unrealized_pnl=float(pdata.get("unrealized_pnl", 0.0)),
                    )
                )
            self.open_positions = restored
        except Exception:
            pass

    def _sync_state(self) -> None:
        self.ledger.write_portfolio_state(self.get_summary())
