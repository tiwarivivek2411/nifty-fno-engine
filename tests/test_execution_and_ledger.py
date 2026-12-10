import json
from datetime import datetime, timedelta

from src.algorithms.base import BaseAlgorithm
from src.engine import PaperTradingEngine
from src.models import ExecutionMode
from src.paper_ledger import PaperTradeLedger


class SequenceAlgo(BaseAlgorithm):
    def __init__(self, signals):
        super().__init__()
        self.signals = list(signals)
        self.idx = 0
        self.name = "SeqAlgo"

    def generate_bias(self) -> str:
        if self.idx < len(self.signals):
            s = self.signals[self.idx]
            self.idx += 1
            return s
        return "HOLD"


def _load_cfg():
    with open("config/default_config.json", "r") as f:
        return json.load(f)


def test_hedged_sell_executes_buy_leg_before_sell_leg_and_confirms_pnl_file(tmp_path):
    cfg = _load_cfg()
    ledger = PaperTradeLedger(
        starting_balance=1_000_000.0,
        csv_path=str(tmp_path / "paper_trades.csv"),
        jsonl_path=str(tmp_path / "trades.jsonl"),
        state_path=str(tmp_path / "portfolio_state.json"),
    )
    algo = SequenceAlgo(["BULLISH", "HOLD", "HOLD"])
    eng = PaperTradingEngine(
        algorithm=algo,
        execution_mode=ExecutionMode.HEDGED_OPTION_SELL,
        sl_tp_preset="FIXED_15X",
        config=cfg,
        ledger=ledger,
        auto_square_off=False,
    )

    # Candle 1: Entry Bull Put Spread at spot 24000
    res = eng.on_candle(
        {"timestamp": "2025-03-24 10:00:00", "open": 23990, "high": 24010, "low": 23980, "close": 24000, "volume": 1000}
    )
    assert res["opened"] is not None
    pos = eng.open_positions[0]

    # Margin cap check: <= 10% of 10 Lakh (1,00,000) AND hedged margin < naked margin
    assert pos.margin_used <= 100_000.0
    assert pos.margin_saved > 0
    assert pos.margin_used < pos.naked_margin_estimate

    # CRITICAL INDIA RULE: Leg 1 MUST be BUY (protective OTM PE), Leg 2 MUST be SELL (short PE)
    assert len(pos.legs) == 2
    assert pos.legs[0].execution_seq == 1
    assert pos.legs[0].side == "BUY"
    assert pos.legs[0].leg_role == "HEDGE"
    assert pos.legs[1].execution_seq == 2
    assert pos.legs[1].side == "SELL"
    assert pos.legs[1].leg_role == "MAIN"
    assert pos.legs[0].contract.strike < pos.legs[1].contract.strike  # OTM PE hedge < ATM PE short

    # Rally to 24300 -> both PEs decay -> credit spread profits & hits TP or square off
    eng.on_tick(24350.0, timestamp="2025-03-24 11:00:00")
    if eng.open_positions:
        eng.square_off_all("TEST_CLOSE", timestamp="2025-03-24 11:05:00")

    rows = ledger.read_trades_csv()
    entry_rows = [r for r in rows if r["event_type"] == "ENTRY"]
    exit_rows = [r for r in rows if r["event_type"] == "EXIT"]

    # Entry CSV order: BUY first, SELL second
    assert [r["side"] for r in entry_rows] == ["BUY", "SELL"]
    # Exit CSV order: cover SELL leg (BUY) first, close BUY hedge (SELL) second!
    assert [r["side"] for r in exit_rows] == ["BUY", "SELL"]
    assert [r["leg_role"] for r in exit_rows] == ["MAIN", "HEDGE"]

    # Account balance updated & confirmed in state file
    state = ledger.read_portfolio_state()
    assert state["closed_trades_count"] == 1
    assert state["realized_pnl"] > 0
    assert state["account_value"] == round(1_000_000.0 + state["realized_pnl"], 2)


def test_plain_option_buy_respects_5_percent_cap_and_sl_tp(tmp_path):
    cfg = _load_cfg()
    ledger = PaperTradeLedger(
        starting_balance=1_000_000.0,
        csv_path=str(tmp_path / "plain.csv"),
        jsonl_path=str(tmp_path / "plain.jsonl"),
        state_path=str(tmp_path / "plain_state.json"),
    )
    algo = SequenceAlgo(["BULLISH", "HOLD"])
    eng = PaperTradingEngine(
        algorithm=algo,
        execution_mode=ExecutionMode.PLAIN_OPTION_BUY,
        sl_tp_preset="FIXED_10X",  # 20% SL, 40% TP
        config=cfg,
        ledger=ledger,
        auto_square_off=False,
    )

    eng.on_candle(
        {"timestamp": "2025-03-24 10:00:00", "open": 24000, "high": 24010, "low": 23990, "close": 24000, "volume": 500}
    )
    assert len(eng.open_positions) == 1
    pos = eng.open_positions[0]
    assert pos.capital_allocated <= 50_000.0  # Strict <= 5% of 10 Lakh

    # Drop option price by 25% via live option quote -> triggers 20% SL!
    sym = pos.legs[0].contract.symbol
    entry_px = pos.legs[0].entry_price
    tick_res = eng.on_tick(23900.0, quotes={sym: round(entry_px * 0.75, 2)}, timestamp="2025-03-24 10:15:00")
    assert pos.position_id in tick_res["closed_positions"]
    assert eng.realized_pnl < 0
    assert eng.closed_positions[0].exit_reason.startswith("SL_HIT")


def test_hedged_option_buy_and_expiry_auto_squareoff(tmp_path):
    cfg = _load_cfg()
    ledger = PaperTradeLedger(
        starting_balance=1_000_000.0,
        csv_path=str(tmp_path / "hb.csv"),
        jsonl_path=str(tmp_path / "hb.jsonl"),
        state_path=str(tmp_path / "hb_state.json"),
    )
    algo = SequenceAlgo(["BEARISH", "HOLD"])
    eng = PaperTradingEngine(
        algorithm=algo,
        execution_mode=ExecutionMode.HEDGED_OPTION_BUY,
        sl_tp_preset="FIXED_20X",
        config=cfg,
        ledger=ledger,
        auto_square_off=True,
    )
    # Thursday 2025-03-27 at 10:00 -> open Bear Put Spread
    eng.on_candle(
        {"timestamp": "2025-03-27 10:00:00", "open": 24000, "high": 24010, "low": 23990, "close": 24000, "volume": 500}
    )
    assert len(eng.open_positions) == 1
    pos = eng.open_positions[0]
    assert pos.margin_used <= 100_000.0
    assert pos.legs[0].side == "BUY" and pos.legs[0].contract.option_type == "PE"
    assert pos.legs[1].side == "SELL" and pos.legs[1].contract.option_type == "PE"

    # Thursday 15:20 -> triggers AUTO_SQUARE_OFF_EXPIRY
    eng.on_tick(23980.0, timestamp="2025-03-27 15:20:00")
    assert len(eng.open_positions) == 0
    assert eng.closed_positions[0].exit_reason == "AUTO_SQUARE_OFF_EXPIRY"
