from datetime import datetime
from typing import Dict, List, Optional

from .models import ExecutionMode, OptionContract, OrderLeg
from .nifty_universe import NiftyUniverse
from .option_pricing import (
    black_scholes_price,
    estimate_hedged_buy_capital,
    estimate_hedged_sell_margin,
    estimate_naked_sell_margin,
    years_to_expiry,
)


class QuoteProvider:
    """
    Resolves live NIFTY option premiums in priority order:
    1. Live quote cache (populated by WebSocket ticks / webhook option chain quotes)
    2. Angel SmartAPI `ltpData` call (if live Angel client is authenticated)
    3. Pure-Python Black-Scholes model (for spot-only feeds & backtests)
    """

    def __init__(
        self,
        angel_client=None,
        default_iv: float = 0.14,
        risk_free_rate: float = 0.065,
    ):
        self.angel_client = angel_client
        self.default_iv = default_iv
        self.risk_free_rate = risk_free_rate
        self.live_quotes: Dict[str, float] = {}  # symbol or token -> LTP

    def update_quote(self, symbol_or_token: str, ltp: float) -> None:
        if symbol_or_token and ltp > 0:
            self.live_quotes[str(symbol_or_token).upper()] = float(ltp)

    def get_option_price(
        self,
        contract: OptionContract,
        spot_price: float,
        current_dt: Optional[datetime] = None,
        allow_api: bool = True,
    ) -> float:
        sym_key = contract.symbol.upper()
        tok_key = str(contract.token).upper()
        if sym_key in self.live_quotes:
            return self.live_quotes[sym_key]
        if tok_key in self.live_quotes:
            return self.live_quotes[tok_key]

        if allow_api and self.angel_client and self.angel_client.session_data:
            if not str(contract.token).startswith("SYN_"):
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

        t_years = years_to_expiry(contract.expiry, current_dt=current_dt)
        return black_scholes_price(
            spot=spot_price,
            strike=contract.strike,
            time_years=t_years,
            option_type=contract.option_type,
            iv=self.default_iv,
            rate=self.risk_free_rate,
        )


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
    ):
        self.universe = universe
        self.quote_provider = quote_provider
        self.config = config
        self.angel_client = angel_client
        self.hedge_width_steps = int(config.get("nifty", {}).get("hedge_width_steps", 4))

    def build_trade_spec(
        self,
        bias: str,
        execution_mode: ExecutionMode,
        spot_price: float,
        strike_offset: str = "ATM",
        hedge_width_steps: Optional[int] = None,
        current_dt: Optional[datetime] = None,
        expiry: Optional[str] = None,
    ) -> dict:
        if bias not in ("BULLISH", "BEARISH"):
            raise ValueError(f"Unsupported directional bias: {bias}")

        steps = hedge_width_steps if hedge_width_steps is not None else self.hedge_width_steps
        step_pts = self.universe.strike_step

        if execution_mode == ExecutionMode.PLAIN_OPTION_BUY:
            opt_type = "CE" if bias == "BULLISH" else "PE"
            main_contract = self.universe.resolve_option_contract(
                spot_price, opt_type, strike_offset=strike_offset, expiry=expiry, ref_date=current_dt
            )
            price = self.quote_provider.get_option_price(main_contract, spot_price, current_dt=current_dt)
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
                spot_price, opt_type, strike_offset=strike_offset, expiry=expiry, ref_date=current_dt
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
            )
            long_price = self.quote_provider.get_option_price(long_contract, spot_price, current_dt=current_dt)
            short_price = self.quote_provider.get_option_price(short_contract, spot_price, current_dt=current_dt)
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
                spot_price, opt_type, strike_offset=sell_offset, expiry=expiry, ref_date=current_dt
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
            )
            long_price = self.quote_provider.get_option_price(
                long_hedge_contract, spot_price, current_dt=current_dt
            )
            short_price = self.quote_provider.get_option_price(
                short_contract, spot_price, current_dt=current_dt
            )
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
        if not self.angel_client or not self.angel_client.session_data:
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
