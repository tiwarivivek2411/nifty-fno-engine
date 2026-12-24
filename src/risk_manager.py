import math
import threading
from typing import Dict

from .models import ExecutionMode


class AlgoCapitalPool:
    """
    Thread-safe capital cap shared across all engine variants of an algorithm.
    Ensures one algorithm never locks more than `max_capital` across all
    concurrently open trades.
    """

    def __init__(self, max_capital: float):
        self.max_capital = max(0.0, float(max_capital))
        self._lock = threading.RLock()
        self._open_margins: Dict[str, Dict[str, float]] = {}

    def used_for(self, algo_key: str) -> float:
        with self._lock:
            return round(sum(self._open_margins.get(algo_key, {}).values()), 2)

    def available_for(self, algo_key: str) -> float:
        with self._lock:
            return round(max(0.0, self.max_capital - self.used_for(algo_key)), 2)

    def reserve(self, algo_key: str, position_id: str, margin_used: float) -> None:
        with self._lock:
            self._open_margins.setdefault(algo_key, {})[position_id] = max(0.0, float(margin_used))

    def release(self, algo_key: str, position_id: str) -> None:
        with self._lock:
            bucket = self._open_margins.get(algo_key)
            if bucket is not None:
                bucket.pop(position_id, None)


class RiskManager:
    """
    Enforces account sizing and risk guardrails:
    - Starting capital: 10,00,000 INR (10 Lakh)
    - Plain Option Buy: max 5% of current account value per trade
    - Hedged Option Buy / Hedged Option Sell: max 10% of current account value per trade
    - 10x-20x F&O SL/TP presets relative to 2% equity baseline
    """

    def __init__(self, config: dict):
        self.config = config
        acct = config.get("account", {})
        self.starting_balance = float(acct.get("starting_balance", 1_000_000.0))
        self.plain_buy_max_pct = float(acct.get("plain_buy_max_pct", 0.05))
        self.hedged_trade_max_pct = float(acct.get("hedged_trade_max_pct", 0.10))
        self.max_open_positions = int(acct.get("max_open_positions", 5))
        self.brokerage_per_order = float(acct.get("brokerage_per_order", 20.0))
        self.statutory_charges_pct = float(acct.get("statutory_charges_pct", 0.0008))

    def max_allocation_for_mode(
        self,
        execution_mode: ExecutionMode,
        account_value: float,
        available_margin: float,
    ) -> float:
        if execution_mode == ExecutionMode.PLAIN_OPTION_BUY:
            cap_pct = self.plain_buy_max_pct  # 5% max
        elif execution_mode in (ExecutionMode.HEDGED_OPTION_BUY, ExecutionMode.HEDGED_OPTION_SELL):
            cap_pct = self.hedged_trade_max_pct  # 10% max
        else:
            raise ValueError(f"Unsupported execution mode: {execution_mode}")

        mode_budget = round(max(0.0, account_value) * cap_pct, 2)
        return round(min(mode_budget, max(0.0, available_margin)), 2)

    def calculate_lots(
        self,
        cost_or_margin_per_lot: float,
        execution_mode: ExecutionMode,
        account_value: float,
        available_margin: float,
    ) -> Dict[str, float]:
        """
        Determines integer number of lots affordable within strict 5% (plain buy)
        or 10% (hedged buy/sell) budget and available margin.
        """
        budget = self.max_allocation_for_mode(execution_mode, account_value, available_margin)
        if cost_or_margin_per_lot <= 0 or budget <= 0:
            return {"lots": 0, "budget": budget, "allocated": 0.0}

        lots = math.floor(budget / cost_or_margin_per_lot)
        if lots < 1:
            return {"lots": 0, "budget": budget, "allocated": 0.0}

        allocated = round(lots * cost_or_margin_per_lot, 2)
        # Double-check invariant
        if allocated > budget + 1e-6:
            lots = max(0, lots - 1)
            allocated = round(lots * cost_or_margin_per_lot, 2)

        return {"lots": int(lots), "budget": budget, "allocated": allocated}

    def estimate_charges(self, leg_turnovers: list) -> float:
        """
        Estimates Indian F&O round-trip/single-side charges:
        Flat Rs 20 per executed order + statutory STT/Exchange/SEBI/GST (~0.08% of turnover).
        """
        num_orders = len(leg_turnovers)
        brokerage = num_orders * self.brokerage_per_order
        statutory = sum(abs(t) for t in leg_turnovers) * self.statutory_charges_pct
        return round(brokerage + statutory, 2)
