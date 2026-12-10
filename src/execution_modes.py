from datetime import datetime
from typing import Dict, List, Optional

from .models import ExecutionMode, OptionContract, OrderLeg
from .nifty_universe import NiftyUniverse
from .option_pricing import (
    estimate_hedged_buy_capital,
    estimate_hedged_sell_margin,
    estimate_naked_sell_margin,
)


class MissingOptionQuoteError(RuntimeError):
    """Raised when no real live or historical Angel NFO option quote is available."""


class QuoteProvider:
    """
    Resolves real NIFTY option premiums without Black-Scholes fabrication:
    1. Live quote cache (populated by Angel WebSocket ticks / webhook option quotes / bar quotes)
    2. Preloaded or Angel SmartAPI historical NFO option candles (for real-data backtests)
    3. Angel SmartAPI `ltpData` call (if live Angel client is authenticated with real NFO tokens)
    Returns `None` if no real option quote is available.
    """

    def __init__(
        self,
        angel_client=None,
        default_iv: float = 0.14,
        risk_free_rate: float = 0.065,
        candle_interval: str = "ONE_MINUTE",
        allow_ltp_fallback: bool = True,
    ):
        self.angel_client = angel_client
        self.default_iv = default_iv
        self.risk_free_rate = risk_free_rate
        self.candle_interval = candle_interval
        self.allow_ltp_fallback = allow_ltp_fallback
        self.live_quotes: Dict[str, float] = {}  # symbol or token -> LTP
        self.historical_series: Dict[str, Dict[str, float]] = {}  # symbol/token -> {ts_str -> close}
        self._sorted_history: Dict[str, List[tuple]] = {}  # symbol/token -> sorted [(ts_min_str, price)]
        self._fetched_history_keys: set = set()

    def update_quote(self, symbol_or_token: str, ltp: float) -> None:
        if symbol_or_token and ltp > 0:
            self.live_quotes[str(symbol_or_token).upper()] = float(ltp)

    def load_option_candles(self, symbol: str, token: str, df) -> int:
        if df is None or getattr(df, "empty", True):
            return 0
        mapping: Dict[str, float] = {}
        for _, row in df.iterrows():
            ts = str(row["timestamp"])[:19].replace("T", " ")
            px = float(row["close"])
            if px > 0:
                mapping[ts] = px
                mapping[ts[:16]] = px
        if symbol:
            sym_up = symbol.upper()
            self.historical_series.setdefault(sym_up, {}).update(mapping)
            self._rebuild_sorted_history(sym_up)
        if token:
            tok_up = str(token).upper()
            self.historical_series.setdefault(tok_up, {}).update(mapping)
            self._rebuild_sorted_history(tok_up)
        return len(mapping)

    def _rebuild_sorted_history(self, key: str) -> None:
        series = self.historical_series.get(key, {})
        # Keep YYYY-MM-DD HH:MM entries sorted for fast same-day forward-fill
        pts = sorted((k, v) for k, v in series.items() if len(k) == 16)
        self._sorted_history[key] = pts

    def _lookup_historical(self, sym_key: str, tok_key: str, current_dt: Optional[datetime]) -> Optional[float]:
        if current_dt is None:
            return None
        ts_full = current_dt.strftime("%Y-%m-%d %H:%M:%S")
        ts_min = current_dt.strftime("%Y-%m-%d %H:%M")
        day_prefix = current_dt.strftime("%Y-%m-%d")
        for key in (sym_key, tok_key):
            series = self.historical_series.get(key)
            if not series:
                continue
            if ts_full in series:
                return series[ts_full]
            if ts_min in series:
                return series[ts_min]
            # Same-day forward-fill up to 15 minutes for illiquid 1m gaps
            pts = self._sorted_history.get(key)
            if pts:
                import bisect
                idx = bisect.bisect_right(pts, (ts_min, float("inf"))) - 1
                if idx >= 0:
                    prev_ts, prev_px = pts[idx]
                    if prev_ts.startswith(day_prefix):
                        try:
                            prev_dt = datetime.strptime(prev_ts, "%Y-%m-%d %H:%M")
                            if 0 <= (current_dt - prev_dt).total_seconds() <= 900:
                                return prev_px
                        except ValueError:
                            pass
        return None

    def get_option_price(
        self,
        contract: OptionContract,
        spot_price: float = 0.0,
        current_dt: Optional[datetime] = None,
        allow_api: bool = True,
    ) -> Optional[float]:
        sym_key = contract.symbol.upper()
        tok_key = str(contract.token).upper()
        if sym_key in self.live_quotes:
            return self.live_quotes[sym_key]
        if tok_key in self.live_quotes:
            return self.live_quotes[tok_key]

        hist_px = self._lookup_historical(sym_key, tok_key, current_dt)
        if hist_px is not None and hist_px > 0:
            return hist_px

        if allow_api and self.angel_client and getattr(self.angel_client, "session_data", None):
            if not str(contract.token).startswith("SYN_"):
                if current_dt is not None:
                    day_str = current_dt.strftime("%Y-%m-%d")
                    fetch_key = f"{sym_key}:{day_str}"
                    if fetch_key not in self._fetched_history_keys:
                        self._fetched_history_keys.add(fetch_key)
                        try:
                            df = self.angel_client.fetch_historical_data(
                                token=str(contract.token),
                                interval=self.candle_interval,
                                from_date=f"{day_str} 09:15",
                                to_date=f"{day_str} 15:30",
                                exchange=contract.exchange,
                                tradingsymbol=contract.symbol,
                            )
                            self.load_option_candles(contract.symbol, str(contract.token), df)
                            hist_px = self._lookup_historical(sym_key, tok_key, current_dt)
                            if hist_px is not None and hist_px > 0:
                                return hist_px
                        except Exception:
                            pass
                if self.allow_ltp_fallback:
                    try:
                        ltp = self.angel_client.get_ltp(
                            contract.exchange, contract.symbol, contract.token
                        )
                        if ltp and ltp > 0:
                            self.live_quotes[sym_key] = ltp
                            self.live_quotes[tok_key] = ltp
                            return ltp
                    except Exception:
                        pass

        return None


class ExecutionPlanBuilder:
    """
    Constructs NIFTY F&O trade structures for:
    - PLAIN_OPTION_BUY: Single long CE (Bullish) or PE (Bearish). Max 5% account value.
    - HEDGED_OPTION_BUY: Debit Spread (Bull Call / Bear Put). BUY main leg first, SELL OTM cap leg second. Max 10% account value.
    - HEDGED_OPTION_SELL: Credit Spread (Bull Put / Bear Call).
      CRITICAL INDIA MARGIN RULE: ALWAYS BUY protective OTM wing FIRST, THEN SELL short option SECOND
      to collapse margin requirement dramatically from naked short cost (~1.5L+/lot) down to spread margin (~20k-35k/lot).
      Max 10% account value.
    """

    def __init__(
        self,
        universe: NiftyUniverse,
        quote_provider: QuoteProvider,
        config: dict,
        angel_client=None,
        use_broker_margin: bool = True,
    ):
        self.universe = universe
        self.quote_provider = quote_provider
        self.config = config
        self.angel_client = angel_client
        self.use_broker_margin = use_broker_margin
        self.hedge_width_steps = int(config.get("nifty", {}).get("hedge_width_steps", 4))

    def _require_price(
        self,
        contract: OptionContract,
        spot_price: float,
        current_dt: Optional[datetime],
    ) -> float:
        px = self.quote_provider.get_option_price(contract, spot_price, current_dt=current_dt)
        if px is None or px <= 0:
            raise MissingOptionQuoteError(
                f"No real option quote available for {contract.symbol} ({contract.token})"
            )
        return float(px)

    def build_trade_spec(
        self,
        bias: str,
        execution_mode: ExecutionMode,
        spot_price: float,
        strike_offset: str = "ATM",
        hedge_width_steps: Optional[int] = None,
        current_dt: Optional[datetime] = None,
        expiry: Optional[str] = None,
        min_dte: int = 0,
    ) -> dict:
        if bias not in ("BULLISH", "BEARISH"):
            raise ValueError(f"Unsupported directional bias: {bias}")

        steps = hedge_width_steps if hedge_width_steps is not None else self.hedge_width_steps
        step_pts = self.universe.strike_step

        if execution_mode == ExecutionMode.PLAIN_OPTION_BUY:
            opt_type = "CE" if bias == "BULLISH" else "PE"
            main_contract = self.universe.resolve_option_contract(
                spot_price, opt_type, strike_offset=strike_offset, expiry=expiry, ref_date=current_dt, min_dte=min_dte
            )
            price = self._require_price(main_contract, spot_price, current_dt)
            lot = main_contract.lot_size
            cost_per_lot = round(price * lot, 2)
            return {
                "execution_mode": execution_mode,
                "bias": bias,
                "lot_size": lot,
                "cost_per_lot": cost_per_lot,
                "naked_margin_per_lot": 0.0,
                "margin_saved_per_lot": 0.0,
                "max_profit_per_lot": float("inf"),
                "max_loss_per_lot": cost_per_lot,
                "leg_specs": [
                    {
                        "leg_role": "MAIN",
                        "side": "BUY",
                        "contract": main_contract,
                        "entry_price": price,
                        "execution_seq": 1,
                    }
                ],
            }

        if execution_mode == ExecutionMode.HEDGED_OPTION_BUY:
            # Bull Call Spread (Bullish) or Bear Put Spread (Bearish)
            opt_type = "CE" if bias == "BULLISH" else "PE"
            long_contract = self.universe.resolve_option_contract(
                spot_price, opt_type, strike_offset=strike_offset, expiry=expiry, ref_date=current_dt, min_dte=min_dte
            )
            short_strike = (
                long_contract.strike + steps * step_pts
                if opt_type == "CE"
                else long_contract.strike - steps * step_pts
            )
            short_contract = self.universe.resolve_option_contract(
                spot_price,
                opt_type,
                explicit_strike=short_strike,
                expiry=expiry or long_contract.expiry,
                ref_date=current_dt,
                min_dte=min_dte,
            )
            long_price = self._require_price(long_contract, spot_price, current_dt)
            short_price = self._require_price(short_contract, spot_price, current_dt)
            if long_price < short_price:
                raise MissingOptionQuoteError(
                    f"Inverted/illiquid debit spread for {long_contract.symbol} ({long_price}) vs {short_contract.symbol} ({short_price})"
                )
            lot = long_contract.lot_size

            cap = estimate_hedged_buy_capital(
                long_strike=long_contract.strike,
                short_strike=short_contract.strike,
                long_price=long_price,
                short_price=short_price,
                qty=lot,
            )
            naked_est = estimate_naked_sell_margin(
                spot_price, short_contract.strike, opt_type, lot, short_price
            )
            cost_per_lot = cap["capital_required"]

            # Query Angel margin API if connected with real tokens
            broker_margin = self._try_angel_basket_margin(
                [("BUY", long_contract), ("SELL", short_contract)], lot
            )
            if broker_margin is not None and broker_margin > 0:
                cost_per_lot = round(max(broker_margin, cap["net_debit"]), 2)

            return {
                "execution_mode": execution_mode,
                "bias": bias,
                "lot_size": lot,
                "cost_per_lot": cost_per_lot,
                "naked_margin_per_lot": round(naked_est + long_price * lot, 2),
                "margin_saved_per_lot": round(max(0.0, naked_est - (cost_per_lot - cap["net_debit"])), 2),
                "max_profit_per_lot": cap["max_profit"],
                "max_loss_per_lot": cap["max_loss"],
                # BUY leg executed FIRST (seq=1), SELL leg SECOND (seq=2)
                "leg_specs": [
                    {
                        "leg_role": "MAIN",
                        "side": "BUY",
                        "contract": long_contract,
                        "entry_price": long_price,
                        "execution_seq": 1,
                    },
                    {
                        "leg_role": "HEDGE",
                        "side": "SELL",
                        "contract": short_contract,
                        "entry_price": short_price,
                        "execution_seq": 2,
                    },
                ],
            }

        if execution_mode == ExecutionMode.HEDGED_OPTION_SELL:
            # Bullish -> Bull Put Spread: BUY far OTM PE FIRST, THEN SELL ATM/OTM1 PE
            # Bearish -> Bear Call Spread: BUY far OTM CE FIRST, THEN SELL ATM/OTM1 CE
            opt_type = "PE" if bias == "BULLISH" else "CE"
            sell_offset = "ATM" if strike_offset == "ATM" else strike_offset
            short_contract = self.universe.resolve_option_contract(
                spot_price, opt_type, strike_offset=sell_offset, expiry=expiry, ref_date=current_dt, min_dte=min_dte
            )
            hedge_strike = (
                short_contract.strike - steps * step_pts
                if opt_type == "PE"
                else short_contract.strike + steps * step_pts
            )
            long_hedge_contract = self.universe.resolve_option_contract(
                spot_price,
                opt_type,
                explicit_strike=hedge_strike,
                expiry=expiry or short_contract.expiry,
                ref_date=current_dt,
                min_dte=min_dte,
            )
            long_price = self._require_price(long_hedge_contract, spot_price, current_dt)
            short_price = self._require_price(short_contract, spot_price, current_dt)
            lot = short_contract.lot_size

            spread = estimate_hedged_sell_margin(
                short_strike=short_contract.strike,
                long_strike=long_hedge_contract.strike,
                short_price=short_price,
                long_price=long_price,
                qty=lot,
            )
            naked_margin = estimate_naked_sell_margin(
                spot_price, short_contract.strike, opt_type, lot, short_price
            )
            hedged_margin = spread["hedged_margin"]

            # Query Angel margin API if connected with real tokens (BUY leg passed FIRST!)
            broker_margin = self._try_angel_basket_margin(
                [("BUY", long_hedge_contract), ("SELL", short_contract)], lot
            )
            if broker_margin is not None and broker_margin > 0:
                hedged_margin = round(broker_margin, 2)

            return {
                "execution_mode": execution_mode,
                "bias": bias,
                "lot_size": lot,
                "cost_per_lot": hedged_margin,
                "naked_margin_per_lot": naked_margin,
                "margin_saved_per_lot": round(max(0.0, naked_margin - hedged_margin), 2),
                "max_profit_per_lot": spread["max_profit"],
                "max_loss_per_lot": spread["max_loss"],
                # CRITICAL: BUY protective hedge BEFORE SELL short option!
                "leg_specs": [
                    {
                        "leg_role": "HEDGE",
                        "side": "BUY",
                        "contract": long_hedge_contract,
                        "entry_price": long_price,
                        "execution_seq": 1,
                    },
                    {
                        "leg_role": "MAIN",
                        "side": "SELL",
                        "contract": short_contract,
                        "entry_price": short_price,
                        "execution_seq": 2,
                    },
                ],
            }

        raise ValueError(f"Unsupported execution mode: {execution_mode}")

    def _try_angel_basket_margin(self, leg_pairs: list, qty: int) -> Optional[float]:
        if not self.use_broker_margin or not self.angel_client or not self.angel_client.session_data:
            return None
        positions = []
        for side, contract in leg_pairs:
            if str(contract.token).startswith("SYN_"):
                return None
            positions.append(
                {
                    "exchange": contract.exchange,
                    "qty": int(qty),
                    "price": 0,
                    "productType": "CARRYFORWARD",
                    "orderType": "MARKET",
                    "token": str(contract.token),
                    "tradeType": side,
                }
            )
        return self.angel_client.get_basket_margin(positions)

    @staticmethod
    def instantiate_legs(leg_specs: List[dict], lots: int) -> List[OrderLeg]:
        legs: List[OrderLeg] = []
        for spec in sorted(leg_specs, key=lambda x: x["execution_seq"]):
            contract = spec["contract"]
            qty = lots * contract.lot_size
            legs.append(
                OrderLeg(
                    leg_role=spec["leg_role"],
                    side=spec["side"],
                    contract=contract,
                    qty=qty,
                    lots=lots,
                    entry_price=spec["entry_price"],
                    current_price=spec["entry_price"],
                    execution_seq=spec["execution_seq"],
                )
            )
        return legs
