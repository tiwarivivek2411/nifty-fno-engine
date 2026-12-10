import json
import math
from datetime import datetime, timedelta
from unittest.mock import MagicMock
import pandas as pd

from src.backtester import NiftyFNOBacktester
from src.nifty_universe import NIFTY_SPOT_TOKEN, NiftyUniverse


def _load_cfg():
    with open("config/default_config.json", "r") as f:
        return json.load(f)


def test_backtester_multi_algo_multi_mode_sltp_and_timeframes_with_real_quotes(tmp_path):
    cfg = _load_cfg()
    start = datetime(2025, 3, 17, 9, 15)
    rows = []
    quotes_by_ts = {}
    for i in range(120):
        ts = start + timedelta(minutes=i)
        ts_str = ts.strftime("%Y-%m-%d %H:%M:%S")
        spot = 24000.0 + 180.0 * math.sin(i / 8.0) + i * 1.5
        rows.append(
            {
                "timestamp": ts_str,
                "open": spot - 5.0,
                "high": spot + 10.0,
                "low": spot - 10.0,
                "close": spot,
                "volume": 1500 + i * 10,
            }
        )
        # Provide real option quotes for strikes near spot (20MAR25 weekly expiry)
        bar_q = {}
        atm = round(spot / 50.0) * 50.0
        for off in range(-6, 7):
            strike = int(atm + off * 50)
            intrinsic_ce = max(0.0, spot - strike)
            intrinsic_pe = max(0.0, strike - spot)
            bar_q[f"NIFTY20MAR25{strike}CE"] = round(intrinsic_ce + 60.0, 2)
            bar_q[f"NIFTY20MAR25{strike}PE"] = round(intrinsic_pe + 60.0, 2)
        quotes_by_ts[ts_str] = bar_q
    df = pd.DataFrame(rows)

    bt = NiftyFNOBacktester(cfg)
    summary = bt.run_dataframe(
        df=df,
        algo_names=["supertrend", "ema_crossover", "keltner"],
        execution_modes=["PLAIN_OPTION_BUY", "HEDGED_OPTION_BUY", "HEDGED_OPTION_SELL"],
        sl_tp_presets=["FIXED_10X", "TRAILING_15X"],
        timeframes=["1m", "5m"],
        report_dir=str(tmp_path / "bt_reports"),
        quotes_by_ts=quotes_by_ts,
    )

    # 3 algos * 3 execution modes * 2 SL/TP presets * 2 timeframes = 36 combinations
    assert len(summary) == 36
    assert (tmp_path / "bt_reports" / "summary.csv").exists()
    assert set(summary["execution_mode"]) == {
        "PLAIN_OPTION_BUY",
        "HEDGED_OPTION_BUY",
        "HEDGED_OPTION_SELL",
    }
    assert set(summary["timeframe"]) == {"1m", "5m"}
    assert (summary["starting_balance"] == 1_000_000.0).all()
    assert summary["closed_trades"].sum() > 0

    # Running backtest again to same directory must overwrite rather than duplicate CSV rows
    trade_csv = tmp_path / "bt_reports" / "trades" / "supertrend__PLAIN_OPTION_BUY__FIXED_10X.csv"
    bt.run_dataframe(
        df=df,
        algo_names=["supertrend"],
        execution_modes=["PLAIN_OPTION_BUY"],
        sl_tp_presets=["FIXED_10X"],
        timeframes=["1m"],
        report_dir=str(tmp_path / "bt_reports"),
        quotes_by_ts=quotes_by_ts,
    )
    first_count = len(pd.read_csv(trade_csv))
    bt.run_dataframe(
        df=df,
        algo_names=["supertrend"],
        execution_modes=["PLAIN_OPTION_BUY"],
        sl_tp_presets=["FIXED_10X"],
        timeframes=["1m"],
        report_dir=str(tmp_path / "bt_reports"),
        quotes_by_ts=quotes_by_ts,
    )
    second_count = len(pd.read_csv(trade_csv))
    assert second_count == first_count


def test_backtester_fetches_real_nfo_option_candles_from_angel_api(tmp_path):
    cfg = _load_cfg()
    universe = NiftyUniverse()
    universe.load_from_records(
        [
            {
                "token": "51001",
                "symbol": "NIFTY20MAR2524000CE",
                "name": "NIFTY",
                "expiry": "20MAR2025",
                "strike": "2400000.00",
                "lotsize": "65",
                "instrumenttype": "OPTIDX",
                "exch_seg": "NFO",
            },
            {
                "token": "51002",
                "symbol": "NIFTY20MAR2524000PE",
                "name": "NIFTY",
                "expiry": "20MAR2025",
                "strike": "2400000.00",
                "lotsize": "65",
                "instrumenttype": "OPTIDX",
                "exch_seg": "NFO",
            },
        ]
    )

    start = datetime(2025, 3, 17, 9, 15)
    spot_rows = []
    ce_rows = []
    pe_rows = []
    for i in range(45):
        ts = (start + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S")
        spot = 24040.0 - i * 3.0 if i < 22 else 23974.0 + (i - 22) * 6.0
        spot_rows.append({"timestamp": ts, "open": spot - 1, "high": spot + 2, "low": spot - 2, "close": spot, "volume": 1000})
        ce_rows.append({"timestamp": ts, "open": 100.0, "high": 160.0, "low": 80.0, "close": max(60.0, 100.0 + (spot - 24000.0) * 0.6), "volume": 500})
        pe_rows.append({"timestamp": ts, "open": 130.0, "high": 170.0, "low": 80.0, "close": max(40.0, 120.0 - (spot - 24000.0) * 0.6), "volume": 500})

    def fake_fetch(token, interval, from_date, to_date, exchange="NSE", tradingsymbol=None, **kwargs):
        if str(token) == NIFTY_SPOT_TOKEN:
            return pd.DataFrame(spot_rows)
        if str(token) == "51001":
            return pd.DataFrame(ce_rows)
        if str(token) == "51002":
            return pd.DataFrame(pe_rows)
        return pd.DataFrame()

    mock_client = MagicMock()
    mock_client.session_data = {"jwtToken": "ok"}
    mock_client.fetch_historical_data.side_effect = fake_fetch

    bt = NiftyFNOBacktester(cfg)
    summary = bt.run_from_angel_api(
        angel_client=mock_client,
        universe=universe,
        from_date="2025-03-17 09:15",
        to_date="2025-03-17 10:00",
        timeframes=["1m", "3m"],
        algo_names=["ema_crossover"],
        execution_modes=["PLAIN_OPTION_BUY"],
        sl_tp_presets=["FIXED_15X"],
        report_dir=str(tmp_path / "angel_bt"),
    )
    assert len(summary) == 2
    assert set(summary["timeframe"]) == {"1m", "3m"}
    assert summary["closed_trades"].sum() >= 1
