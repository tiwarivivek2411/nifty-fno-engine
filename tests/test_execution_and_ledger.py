import json

from src.algorithms.base import BaseAlgorithm
from src.engine import PaperTradingEngine
from src.models import ExecutionMode
from src.nifty_universe import is_valid_nifty_fno_symbol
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

    # Candle 1: Entry Bull Put Spread at spot 24000 (2025-03-27 expiry: 23800 PE @ 65, 24000 PE @ 145)
    res = eng.on_candle(
        {"timestamp": "2025-03-24 10:00:00", "open": 23990, "high": 24010, "low": 23980, "close": 24000, "volume": 1000},
        quotes={"NIFTY27MAR2523800PE": 65.0, "NIFTY27MAR2524000PE": 145.0},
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

    # Rally to 24350 -> real option quotes decay -> credit spread profits & hits TP or square off
    eng.on_tick(
        24350.0,
        quotes={"NIFTY27MAR2523800PE": 10.0, "NIFTY27MAR2524000PE": 30.0},
        timestamp="2025-03-24 11:00:00",
    )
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

    # Both legs must have valid NIFTY NFO symbols (2-digit year)
    for leg in pos.legs:
        assert is_valid_nifty_fno_symbol(leg.contract.symbol, exchange="NFO")

    # CSV exit rows must NOT double-count net_pnl across legs
    total_csv_gross = round(sum(float(r["gross_pnl"]) for r in exit_rows), 2)
    total_csv_charges = round(sum(float(r["charges"]) for r in exit_rows), 2)
    total_csv_net = round(sum(float(r["net_pnl"]) for r in exit_rows), 2)
    assert round(total_csv_gross - total_csv_charges, 2) == total_csv_net
    assert total_csv_net == state["realized_pnl"]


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
        {"timestamp": "2025-03-24 10:00:00", "open": 24000, "high": 24010, "low": 23990, "close": 24000, "volume": 500},
        quotes={"NIFTY27MAR2524000CE": 150.0},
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
        {"timestamp": "2025-03-27 10:00:00", "open": 24000, "high": 24010, "low": 23990, "close": 24000, "volume": 500},
        quotes={"NIFTY27MAR2524000PE": 140.0, "NIFTY27MAR2523800PE": 55.0},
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


def test_expiry_cutoff_blocks_new_entry_after_squareoff_time(tmp_path):
    cfg = _load_cfg()
    ledger = PaperTradeLedger(
        starting_balance=1_000_000.0,
        csv_path=str(tmp_path / "exp.csv"),
        jsonl_path=str(tmp_path / "exp.jsonl"),
        state_path=str(tmp_path / "exp_state.json"),
    )
    algo = SequenceAlgo(["BULLISH", "BEARISH"])
    eng = PaperTradingEngine(
        algorithm=algo,
        execution_mode=ExecutionMode.PLAIN_OPTION_BUY,
        sl_tp_preset="FIXED_15X",
        config=cfg,
        ledger=ledger,
        auto_square_off=True,
    )
    # Thursday 15:10 -> allowed to open with real quote
    r1 = eng.on_candle(
        {"timestamp": "2025-03-27 15:10:00", "open": 24000, "high": 24010, "low": 23990, "close": 24000, "volume": 500},
        quotes={"NIFTY27MAR2524000CE": 120.0},
    )
    assert r1["opened"] is not None
    assert len(eng.open_positions) == 1

    # Thursday 15:20 -> must square off existing AND block opening BEARISH trade at 15:20
    r2 = eng.on_candle(
        {"timestamp": "2025-03-27 15:20:00", "open": 24000, "high": 24005, "low": 23995, "close": 24000, "volume": 500},
        quotes={"NIFTY27MAR2524000PE": 120.0},
    )
    assert len(eng.open_positions) == 0
    assert r2["opened"] is None
    assert eng.closed_positions[0].exit_reason == "AUTO_SQUARE_OFF_EXPIRY"


def test_missing_real_option_quote_does_not_fabricate_black_scholes(tmp_path):
    cfg = _load_cfg()
    ledger = PaperTradeLedger(
        starting_balance=1_000_000.0,
        csv_path=str(tmp_path / "nq.csv"),
        jsonl_path=str(tmp_path / "nq.jsonl"),
        state_path=str(tmp_path / "nq_state.json"),
    )
    algo = SequenceAlgo(["BULLISH"])
    eng = PaperTradingEngine(
        algorithm=algo,
        execution_mode=ExecutionMode.PLAIN_OPTION_BUY,
        sl_tp_preset="FIXED_15X",
        config=cfg,
        ledger=ledger,
        auto_square_off=False,
    )
    res = eng.on_candle(
        {"timestamp": "2025-03-24 10:00:00", "open": 24000, "high": 24010, "low": 23990, "close": 24000, "volume": 500}
    )
    assert res["opened"] is None
    assert len(eng.open_positions) == 0
    assert len(eng.rejected_trades) == 1
    assert "No real option quote available" in eng.rejected_trades[0]["reason"]
