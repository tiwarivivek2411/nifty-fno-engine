from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional


class ExecutionMode(str, Enum):
    PLAIN_OPTION_BUY = "PLAIN_OPTION_BUY"
    HEDGED_OPTION_BUY = "HEDGED_OPTION_BUY"
    HEDGED_OPTION_SELL = "HEDGED_OPTION_SELL"


class DTEMode(str, Enum):
    INCLUDE_0DTE = "INCLUDE_0DTE"
    NO_0DTE = "NO_0DTE"
    NEXT_WEEK = "NEXT_WEEK"
    MONTHLY_ONLY = "MONTHLY_ONLY"


class SLTPMode(str, Enum):
    FIXED_PCT = "FIXED_PCT"
    TRAILING_SL = "TRAILING_SL"
    BREAKEVEN_TRAIL = "BREAKEVEN_TRAIL"
    STEP_TRAIL = "STEP_TRAIL"
    ATR_DYNAMIC = "ATR_DYNAMIC"
    NONE_SIGNAL_ONLY = "NONE_SIGNAL_ONLY"


@dataclass
class OptionContract:
    symbol: str
    token: str
    strike: float
    option_type: str  # "CE", "PE", or "FUT"
    expiry: str
    lot_size: int = 75
    exchange: str = "NFO"
    underlying: str = "NIFTY"


@dataclass
class OrderLeg:
    leg_role: str          # "MAIN" or "HEDGE"
    side: str              # "BUY" or "SELL"
    contract: OptionContract
    qty: int
    lots: int
    entry_price: float
    current_price: float = 0.0
    exit_price: Optional[float] = None
    execution_seq: int = 1  # 1 = placed first, 2 = placed second

    def __post_init__(self):
        if self.current_price == 0.0:
            self.current_price = self.entry_price


@dataclass
class SLTPState:
    preset_name: str
    mode: SLTPMode
    multiplier: int
    sl_pct: float
    tp_pct: float
    trail_pct: float = 0.0
    breakeven_trigger_pct: float = 0.0
    steps: List[List[float]] = field(default_factory=list)
    atr_sl_mult: float = 1.5
    atr_tp_mult: float = 3.0
    entry_atr_pct: float = 0.0
    peak_pnl_pct: float = 0.0
    active_sl_pct: float = 0.0  # signed: negative for loss (e.g., -0.30), positive once trailed past breakeven
    breakeven_armed: bool = False
    initialized: bool = False


@dataclass
class Position:
    position_id: str
    algo_name: str
    execution_mode: ExecutionMode
    sl_tp_preset: str
    bias: str  # "BULLISH" or "BEARISH"
    legs: List[OrderLeg]
    entry_time: str
    entry_spot: float
    capital_allocated: float
    margin_used: float
    naked_margin_estimate: float
    margin_saved: float
    max_profit_estimate: float
    max_loss_estimate: float
    sl_state: SLTPState
    status: str = "OPEN"
    current_spot: float = 0.0
    unrealized_pnl: float = 0.0
    realized_pnl: float = 0.0
    charges: float = 0.0
    net_pnl: float = 0.0
    exit_time: Optional[str] = None
    exit_reason: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def net_entry_cashflow_per_unit(self) -> float:
        """Positive = net credit received; Negative = net debit paid."""
        cf = 0.0
        for leg in self.legs:
            if leg.side == "SELL":
                cf += leg.entry_price
            else:
                cf -= leg.entry_price
        return cf

    def current_mtm_pnl(self) -> float:
        pnl = 0.0
        for leg in self.legs:
            if leg.side == "BUY":
                pnl += (leg.current_price - leg.entry_price) * leg.qty
            else:
                pnl += (leg.entry_price - leg.current_price) * leg.qty
        return round(pnl, 2)


def now_ist_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
