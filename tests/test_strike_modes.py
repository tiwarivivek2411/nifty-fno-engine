from datetime import datetime
import json
from types import SimpleNamespace

import pandas as pd
import pytest

from main import build_engines_from_args
from src.backtester import NiftyFNOBacktester
from src.execution_modes import QuoteProvider
from src.models import ExecutionMode
from src.nifty_universe import NiftyUniverse
from src.strategy_factory import StrategyFactory
from src.webhook_server import create_webhook_app


def _load_cfg():
    with open("config/default_config.json", "r") as f:
        return json.load(f)


def test_strike_offset_band_rules_across_spots():
    u = NiftyUniverse(lot_size=65, strike_step=50)
    spots = [24000.0, 24010.0, 24020.0, 24025.0, 24040.0, 24049.0]

    for spot in spots:
        atm_ce = u.get_strike_by_offset(spot, "CE", "ATM")
        atm_pe = u.get_strike_by_offset(spot, "PE", "ATM")
        assert atm_ce == u.get_atm_strike(spot)
        assert atm_pe == u.get_atm_strike(spot)

        otm_ce = u.get_strike_by_offset(spot, "CE", "OTM")
        otm_pe = u.get_strike_by_offset(spot, "PE", "OTM")
        assert spot + 30.0 <= otm_ce <= spot + 130.0, f"spot={spot}, otm_ce={otm_ce}"
        assert spot - 130.0 <= otm_pe <= spot - 30.0, f"spot={spot}, otm_pe={otm_pe}"

        itm_ce = u.get_strike_by_offset(spot, "CE", "ITM")
        itm_pe = u.get_strike_by_offset(spot, "PE", "ITM")
        assert spot - 130.0 <= itm_ce <= spot - 30.0, f"spot={spot}, itm_ce={itm_ce}"
        assert spot + 30.0 <= itm_pe <= spot + 130.0, f"spot={spot}, itm_pe={itm_pe}"

    # Existing numbered offsets remain intact
    assert u.get_strike_by_offset(24000.0, "CE", "OTM1") == 24050.0
    assert u.get_strike_by_offset(24000.0, "CE", "ITM2") == 23900.0
    assert u.get_strike_by_offset(24000.0, "PE", "OTM2") == 23900.0
    # Null/empty offset & option_type safely fall back to ATM
    assert u.get_strike_by_offset(24010.0, "CE", None) == 24000.0
    assert u.get_strike_by_offset(24010.0, "", "OTM") == 24000.0


def test_parse_strike_offset_list():
    assert StrategyFactory.parse_strike_offset_list("all") == ["ATM", "OTM", "ITM"]
    assert StrategyFactory.parse_strike_offset_list("atm,otm,itm") == ["ATM", "OTM", "ITM"]
    assert StrategyFactory.parse_strike_offset_list("OTM") == ["OTM"]
    assert StrategyFactory.parse_strike_offset_list("OTM2,ITM1") == ["OTM2", "ITM1"]
    assert StrategyFactory.parse_strike_offset_list(None) == ["ATM"]

    with pytest.raises(ValueError):
        StrategyFactory.parse_strike_offset_list("INVALID_OFFSET")


def test_strategy_factory_and_leaderboard_strike_modes(tmp_path):
    cfg = _load_cfg()
    engines = StrategyFactory.generate_matrix(
        config=cfg,
        algo_names=["supertrend"],
        execution_modes=[ExecutionMode.PLAIN_OPTION_BUY.value],
        sl_tp_presets=["FIXED_15X"],
        timeframes=["5m"],
        strike_offsets=["ATM", "OTM", "ITM"],
        ledger_root=str(tmp_path / "matrix"),
        reset_ledgers=True,
        restore_state=False,
        use_broker_margin=False,
    )
    assert set(engines.keys()) == {
        "supertrend__PLAIN_OPTION_BUY__FIXED_15X__ATM",
        "supertrend__PLAIN_OPTION_BUY__FIXED_15X__OTM",
        "supertrend__PLAIN_OPTION_BUY__FIXED_15X__ITM",
    }
    assert engines["supertrend__PLAIN_OPTION_BUY__FIXED_15X__OTM"].strike_offset == "OTM"

    lb = StrategyFactory.build_leaderboard(engines)
    assert {r["strike_offset"] for r in lb} == {"ATM", "OTM", "ITM"}

    app = create_webhook_app(engines=engines)
    client = app.test_client()
    resp = client.get("/leaderboard")
    assert resp.status_code == 200
    data = resp.get_json()
    assert {r["strike_offset"] for r in data["leaderboard"]} == {"ATM", "OTM", "ITM"}


def test_backtester_runs_atm_otm_itm_and_selects_band_strikes(tmp_path):
    cfg = _load_cfg()
    u = NiftyUniverse(lot_size=65, strike_step=50, expiry_weekday=1)
    # Build 40 1-minute spot bars that dip then rally then dip so ema_crossover enters both BULLISH (CE) and BEARISH (PE)
    spots = (
        [24100.0 - i * 8.0 for i in range(15)]       # 24100 -> 23988 (downtrend)
        + [23988.0 + i * 12.0 for i in range(15)]    # 23988 -> 24156 (bullish crossover -> CE)
        + [24156.0 - i * 14.0 for i in range(15)]    # 24156 -> 23960 (bearish crossover -> PE)
    )
    rows = []
    quotes_rows = []
    base_dt = datetime(2026, 12, 8, 9, 15)
    for i, spot in enumerate(spots):
        ts = (base_dt + pd.Timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S")
        rows.append(
            {
                "timestamp": ts,
                "open": spot - 2.0,
                "high": spot + 4.0,
                "low": spot - 4.0,
                "close": spot,
                "volume": 1000,
            }
        )
        for strike in range(23750, 24400, 50):
            for opt in ("CE", "PE"):
                sym = f"NIFTY08DEC26{strike}{opt}"
                px = max(20.0, (spot - strike + 120.0) if opt == "CE" else (strike - spot + 120.0))
                quotes_rows.append({"timestamp": ts, "symbol": sym, "close": px})

    spot_df = pd.DataFrame(rows)
    quotes_df = pd.DataFrame(quotes_rows)

    bt = NiftyFNOBacktester(cfg)
    report_dir = tmp_path / "bt"
    summary = bt.run_dataframe(
        df=spot_df,
        algo_names=["ema_crossover"],
        execution_modes=[ExecutionMode.PLAIN_OPTION_BUY.value],
        sl_tp_presets=["SIGNAL_ONLY"],
        timeframes=["1m"],
        strike_offsets=["ATM", "OTM", "ITM"],
        universe=u,
        quotes_df=quotes_df,
        report_dir=str(report_dir),
    )
    assert len(summary) == 3
    assert set(summary["strike_offset"]) == {"ATM", "OTM", "ITM"}
    assert (summary["closed_trades"] >= 1).all(), f"Expected trades in all cohorts:\n{summary}"

    for _, row in summary.iterrows():
        key = row["strategy_key"]
        offset = row["strike_offset"]
        trades_df = pd.read_csv(report_dir / "trades" / f"{key}.csv")
        entries_df = trades_df[trades_df["event_type"] == "ENTRY"]
        assert not entries_df.empty
        for _, trow in entries_df.iterrows():
            entry_spot = float(trow["spot_price"])
            strike = float(trow["strike"])
            opt_type = str(trow["option_type"]).upper()
            if offset == "ATM":
                assert strike == u.get_atm_strike(entry_spot)
            elif offset == "OTM":
                if opt_type == "CE":
                    assert entry_spot + 30.0 <= strike <= entry_spot + 130.0
                else:
                    assert entry_spot - 130.0 <= strike <= entry_spot - 30.0
            elif offset == "ITM":
                if opt_type == "CE":
                    assert entry_spot - 130.0 <= strike <= entry_spot - 30.0
                else:
                    assert entry_spot + 30.0 <= strike <= entry_spot + 130.0


def test_build_engines_from_args_strike_offsets():
    cfg = _load_cfg()
    args_multi = SimpleNamespace(
        algo="supertrend",
        exec_mode="PLAIN_OPTION_BUY",
        sl_tp="FIXED_15X",
        interval="5m",
        dte_mode="INCLUDE_0DTE",
        strike_offset="all",
    )
    engines = build_engines_from_args(args_multi, cfg)
    assert len(engines) == 3
    assert {e.strike_offset for e in engines.values()} == {"ATM", "OTM", "ITM"}

    args_single_otm = SimpleNamespace(
        algo="supertrend",
        exec_mode="PLAIN_OPTION_BUY",
        sl_tp="FIXED_15X",
        interval="5m",
        dte_mode="INCLUDE_0DTE",
        strike_offset="OTM",
    )
    engines_single = build_engines_from_args(args_single_otm, cfg)
    assert list(engines_single.keys()) == ["supertrend__PLAIN_OPTION_BUY__FIXED_15X__OTM"]
    assert next(iter(engines_single.values())).strike_offset == "OTM"
