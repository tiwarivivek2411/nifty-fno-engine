import json
from datetime import datetime, timedelta
from unittest.mock import MagicMock
import pandas as pd

from main import bootstrap_live_from_0915
from src.paper_ledger import PaperTradeLedger
from src.strategy_factory import StrategyFactory


def _load_cfg():
    with open("config/default_config.json", "r") as f:
        return json.load(f)


def test_engine_state_restores_across_restarts_for_month_long_run(tmp_path):
    cfg = _load_cfg()
    csv_p = str(tmp_path / "p.csv")
    jsonl_p = str(tmp_path / "p.jsonl")
    state_p = str(tmp_path / "p_state.json")

    ledger1 = PaperTradeLedger(
        starting_balance=1_000_000.0,
        csv_path=csv_p,
        jsonl_path=jsonl_p,
        state_path=state_p,
    )
    eng1 = StrategyFactory.build_engine(
        algo_name="supertrend",
        execution_mode="HEDGED_OPTION_SELL",
        sl_tp_preset="FIXED_15X",
        config=cfg,
        ledger=ledger1,
        auto_square_off=False,
    )

    # Open position with real quotes, close it for profit, then open a second carry-forward position
    eng1.apply_external_signal(
        "BULLISH",
        24000.0,
        timestamp="2025-03-24 09:30:00",
        quotes={"NIFTY27MAR2523800PE": 60.0, "NIFTY27MAR2524000PE": 140.0},
    )
    assert len(eng1.open_positions) == 1
    eng1.apply_external_signal(
        "EXIT",
        24150.0,
        timestamp="2025-03-24 10:30:00",
        quotes={"NIFTY27MAR2523800PE": 30.0, "NIFTY27MAR2524000PE": 80.0},
    )
    assert len(eng1.open_positions) == 0
    saved_realized = eng1.realized_pnl
    saved_charges = eng1.total_charges
    assert eng1.closed_trades_count == 1

    eng1.apply_external_signal(
        "BEARISH",
        24150.0,
        timestamp="2025-03-24 14:00:00",
        quotes={"NIFTY27MAR2524350CE": 55.0, "NIFTY27MAR2524150CE": 135.0},
    )
    assert len(eng1.open_positions) == 1
    open_id = eng1.open_positions[0].position_id

    # Simulate process restart the next morning at 09:15
    ledger2 = PaperTradeLedger(
        starting_balance=1_000_000.0,
        csv_path=csv_p,
        jsonl_path=jsonl_p,
        state_path=state_p,
    )
    eng2 = StrategyFactory.build_engine(
        algo_name="supertrend",
        execution_mode="HEDGED_OPTION_SELL",
        sl_tp_preset="FIXED_15X",
        config=cfg,
        ledger=ledger2,
        auto_square_off=False,
        restore_state=True,
    )
    assert eng2.realized_pnl == saved_realized
    assert eng2.total_charges == saved_charges
    assert eng2.closed_trades_count == 1
    assert len(eng2.open_positions) == 1
    assert eng2.open_positions[0].position_id == open_id
    assert len(eng2.open_positions[0].legs) == 2


def test_bootstrap_live_from_0915_warms_up_prior_days_and_replays_today(tmp_path):
    cfg = _load_cfg()
    ledger = PaperTradeLedger(
        starting_balance=1_000_000.0,
        csv_path=str(tmp_path / "b.csv"),
        jsonl_path=str(tmp_path / "b.jsonl"),
        state_path=str(tmp_path / "b_state.json"),
    )
    eng = StrategyFactory.build_engine(
        algo_name="ema_crossover",
        execution_mode="HEDGED_OPTION_BUY",
        sl_tp_preset="FIXED_15X",
        config=cfg,
        ledger=ledger,
        auto_square_off=False,
    )
    # Preload live/historical option quotes for strikes in the 23900-24400 range
    for s in range(23700, 24500, 50):
        eng.quote_provider.update_quote(f"NIFTY27MAR25{s}CE", 120.0)
        eng.quote_provider.update_quote(f"NIFTY27MAR25{s}PE", 110.0)

    now_dt = datetime(2025, 3, 24, 9, 40)
    rows = []
    # Prior trading day candles (warmup only, must not open trades)
    prev_start = datetime(2025, 3, 21, 14, 0)
    for i in range(25):
        ts = prev_start + timedelta(minutes=i)
        px = 24000.0 - i * 3.0
        rows.append(
            {"timestamp": ts, "open": px + 1, "high": px + 3, "low": px - 3, "close": px, "volume": 1000}
        )
    # Today from 09:15 to 09:40 (1-min candles rising -> triggers BULLISH crossover)
    today_start = datetime(2025, 3, 24, 9, 15)
    for i in range(25):
        ts = today_start + timedelta(minutes=i)
        px = 23930.0 + i * 10.0
        rows.append(
            {"timestamp": ts, "open": px - 2, "high": px + 4, "low": px - 4, "close": px, "volume": 1200}
        )

    mock_client = MagicMock()
    mock_client.fetch_historical_data.return_value = pd.DataFrame(rows)

    res = bootstrap_live_from_0915(
        client=mock_client,
        engines={"ema": eng},
        interval="ONE_MINUTE",
        replay_today=True,
        now_dt=now_dt,
    )
    assert res["warmup_candles"] == 25
    assert res["today_candles"] == 25
    assert res["replayed_candles"] == 25
    assert eng.last_timestamp.startswith("2025-03-24 09:39")
    assert len(eng.open_positions) == 1

    # Re-running bootstrap up to same timestamp must not duplicate replay
    res2 = bootstrap_live_from_0915(
        client=mock_client,
        engines={"ema": eng},
        interval="ONE_MINUTE",
        replay_today=True,
        now_dt=now_dt,
    )
    assert res2["replayed_candles"] == 0
