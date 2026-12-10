from datetime import datetime
import json
import os

import pandas as pd

from src.backtester import NiftyFNOBacktester
from src.execution_modes import QuoteProvider
from src.models import DTEMode, ExecutionMode
from src.nifty_universe import NiftyUniverse
from src.paper_ledger import PaperTradeLedger
from src.strategy_factory import StrategyFactory


def _load_cfg():
    with open("config/default_config.json", "r") as f:
        return json.load(f)


def _make_universe_with_two_expiries():
    u = NiftyUniverse(lot_size=75, strike_step=50, expiry_weekday=1)
    records = [
        {
            "exch_seg": "NFO",
            "name": "NIFTY",
            "instrumenttype": "OPTIDX",
            "symbol": "NIFTY15DEC2625500CE",
            "strike": "2550000",
            "expiry": "15DEC2026",
            "lotsize": "75",
            "token": "10001",
        },
        {
            "exch_seg": "NFO",
            "name": "NIFTY",
            "instrumenttype": "OPTIDX",
            "symbol": "NIFTY22DEC2625500CE",
            "strike": "2550000",
            "expiry": "22DEC2026",
            "lotsize": "75",
            "token": "10002",
        },
        {
            "exch_seg": "NFO",
            "name": "NIFTY",
            "instrumenttype": "OPTIDX",
            "symbol": "NIFTY15DEC2625500PE",
            "strike": "2550000",
            "expiry": "15DEC2026",
            "lotsize": "75",
            "token": "10003",
        },
        {
            "exch_seg": "NFO",
            "name": "NIFTY",
            "instrumenttype": "OPTIDX",
            "symbol": "NIFTY22DEC2625500PE",
            "strike": "2550000",
            "expiry": "22DEC2026",
            "lotsize": "75",
            "token": "10004",
        },
    ]
    u.load_from_records(records)
    return u


def test_universe_min_dte_skips_zero_dte():
    u = _make_universe_with_two_expiries()
    expiry_day = datetime(2026, 12, 15, 10, 0)

    c_0dte = u.resolve_option_contract(25500.0, "CE", ref_date=expiry_day, min_dte=0)
    c_no0dte = u.resolve_option_contract(25500.0, "CE", ref_date=expiry_day, min_dte=1)

    assert c_0dte.symbol == "NIFTY15DEC2625500CE"
    assert c_no0dte.symbol == "NIFTY22DEC2625500CE"

    # Synthetic fallback without scrip master
    syn_u = NiftyUniverse(lot_size=75, strike_step=50, expiry_weekday=1)
    s0 = syn_u.resolve_option_contract(25500.0, "CE", ref_date=expiry_day, min_dte=0)
    s1 = syn_u.resolve_option_contract(25500.0, "CE", ref_date=expiry_day, min_dte=1)
    assert s0.expiry == "15DEC2026"
    assert s1.expiry == "22DEC2026"


def test_engine_include_0dte_vs_no_0dte_behavior(tmp_path):
    cfg = _load_cfg()
    u = _make_universe_with_two_expiries()
    qp = QuoteProvider()
    qp.update_quote("NIFTY15DEC2625500CE", 80.0)
    qp.update_quote("NIFTY22DEC2625500CE", 150.0)

    eng_inc = StrategyFactory.build_engine(
        algo_name="supertrend",
        execution_mode=ExecutionMode.PLAIN_OPTION_BUY.value,
        sl_tp_preset="SIGNAL_ONLY",
        config=cfg,
        universe=u,
        quote_provider=qp,
        ledger=PaperTradeLedger(
            starting_balance=1_000_000.0,
            csv_path=str(tmp_path / "inc.csv"),
            jsonl_path=str(tmp_path / "inc.jsonl"),
            state_path=str(tmp_path / "inc.json"),
            reset_on_init=True,
        ),
        restore_state=False,
        dte_mode=DTEMode.INCLUDE_0DTE.value,
    )
    eng_no = StrategyFactory.build_engine(
        algo_name="supertrend",
        execution_mode=ExecutionMode.PLAIN_OPTION_BUY.value,
        sl_tp_preset="SIGNAL_ONLY",
        config=cfg,
        universe=u,
        quote_provider=qp,
        ledger=PaperTradeLedger(
            starting_balance=1_000_000.0,
            csv_path=str(tmp_path / "no.csv"),
            jsonl_path=str(tmp_path / "no.jsonl"),
            state_path=str(tmp_path / "no.json"),
            reset_on_init=True,
        ),
        restore_state=False,
        dte_mode=DTEMode.NO_0DTE.value,
    )

    # On expiry day 2026-12-15 at 10:00 -> INCLUDE_0DTE trades 15DEC2026, NO_0DTE trades 22DEC2026
    eng_inc.apply_external_signal("BULLISH", 25500.0, timestamp="2026-12-15 10:00:00")
    eng_no.apply_external_signal("BULLISH", 25500.0, timestamp="2026-12-15 10:00:00")

    assert len(eng_inc.open_positions) == 1
    assert eng_inc.open_positions[0].legs[0].contract.symbol == "NIFTY15DEC2625500CE"

    assert len(eng_no.open_positions) == 1
    assert eng_no.open_positions[0].legs[0].contract.symbol == "NIFTY22DEC2625500CE"

    # At 15:16 on 2026-12-15 -> INCLUDE_0DTE squares off 15DEC2026, NO_0DTE keeps 22DEC2026 open
    eng_inc.on_tick(25510.0, timestamp="2026-12-15 15:16:00")
    eng_no.on_tick(25510.0, timestamp="2026-12-15 15:16:00")

    assert len(eng_inc.open_positions) == 0
    assert eng_inc.closed_positions[-1].exit_reason == "AUTO_SQUARE_OFF_EXPIRY"
    assert len(eng_no.open_positions) == 1


def test_no_0dte_rolls_out_if_position_reaches_0dte(tmp_path):
    cfg = _load_cfg()
    u = _make_universe_with_two_expiries()
    qp = QuoteProvider()
    qp.update_quote("NIFTY15DEC2625500CE", 100.0)

    eng_no = StrategyFactory.build_engine(
        algo_name="supertrend",
        execution_mode=ExecutionMode.PLAIN_OPTION_BUY.value,
        sl_tp_preset="SIGNAL_ONLY",
        config=cfg,
        universe=u,
        quote_provider=qp,
        ledger=PaperTradeLedger(
            starting_balance=1_000_000.0,
            csv_path=str(tmp_path / "roll.csv"),
            jsonl_path=str(tmp_path / "roll.jsonl"),
            state_path=str(tmp_path / "roll.json"),
            reset_on_init=True,
        ),
        restore_state=False,
        dte_mode=DTEMode.NO_0DTE.value,
    )

    # Opened on Dec 14 (1 DTE) -> allowed
    eng_no.apply_external_signal("BULLISH", 25500.0, timestamp="2026-12-14 14:00:00")
    assert len(eng_no.open_positions) == 1
    assert eng_no.open_positions[0].legs[0].contract.symbol == "NIFTY15DEC2625500CE"

    # Next morning Dec 15 (0 DTE) -> NO_0DTE must exit it with NO_0DTE_ROLL_EXIT
    eng_no.on_tick(25510.0, timestamp="2026-12-15 09:16:00")
    assert len(eng_no.open_positions) == 0
    assert eng_no.closed_positions[-1].exit_reason == "NO_0DTE_ROLL_EXIT"


def test_strategy_factory_and_backtester_both_dte_cohorts(tmp_path):
    cfg = _load_cfg()
    u = _make_universe_with_two_expiries()

    dte_list = StrategyFactory.parse_dte_mode_list("all")
    assert dte_list == ["INCLUDE_0DTE", "NO_0DTE"]

    # Build minimal dataframe across Dec 15 (0 DTE for 15DEC2026)
    rows = []
    quotes_rows = []
    base = datetime(2026, 12, 15, 9, 15)
    for i in range(40):
        ts = (base + pd.Timedelta(minutes=5 * i)).strftime("%Y-%m-%d %H:%M:%S")
        px = 25500.0 + (i - 15) * 4.0
        rows.append({"timestamp": ts, "open": px - 2, "high": px + 5, "low": px - 5, "close": px, "volume": 1000})
        for sym, base_p in [
            ("NIFTY15DEC2625500CE", 80.0),
            ("NIFTY15DEC2625500PE", 80.0),
            ("NIFTY22DEC2625500CE", 150.0),
            ("NIFTY22DEC2625500PE", 150.0),
        ]:
            quotes_rows.append({"timestamp": ts, "symbol": sym, "close": base_p + (i * 0.5)})

    df = pd.DataFrame(rows)
    q_df = pd.DataFrame(quotes_rows)

    bt = NiftyFNOBacktester(cfg)
    summary = bt.run_dataframe(
        df=df,
        algo_names=["supertrend", "ema_crossover"],
        execution_modes=["PLAIN_OPTION_BUY"],
        sl_tp_presets=["FIXED_15X"],
        timeframes=["5m"],
        dte_modes=dte_list,
        report_dir=str(tmp_path / "bt"),
        universe=u,
        quotes_df=q_df,
    )
    assert len(summary) == 4
    assert set(summary["dte_mode"]) == {"INCLUDE_0DTE", "NO_0DTE"}
    assert os.path.exists(tmp_path / "bt" / "summary.csv")
