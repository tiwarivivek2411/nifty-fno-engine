import json
import math
from datetime import datetime, timedelta
import pandas as pd

from src.backtester import NiftyFNOBacktester


def _load_cfg():
    with open("config/default_config.json", "r") as f:
        return json.load(f)


def test_backtester_multi_algo_multi_mode_and_sltp(tmp_path):
    cfg = _load_cfg()
    start = datetime(2025, 3, 17, 9, 15)
    rows = []
    for i in range(120):
        ts = start + timedelta(minutes=5 * i)
        spot = 24000.0 + 180.0 * math.sin(i / 8.0) + i * 1.5
        rows.append(
            {
                "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S"),
                "open": spot - 5.0,
                "high": spot + 10.0,
                "low": spot - 10.0,
                "close": spot,
                "volume": 1500 + i * 10,
            }
        )
    df = pd.DataFrame(rows)

    bt = NiftyFNOBacktester(cfg)
    summary = bt.run_dataframe(
        df=df,
        algo_names=["supertrend", "ema_crossover", "keltner"],
        execution_modes=["PLAIN_OPTION_BUY", "HEDGED_OPTION_BUY", "HEDGED_OPTION_SELL"],
        sl_tp_presets=["FIXED_10X", "TRAILING_15X"],
        report_dir=str(tmp_path / "bt_reports"),
    )

    # 3 algos * 3 execution modes * 2 SL/TP presets = 18 combinations
    assert len(summary) == 18
    assert (tmp_path / "bt_reports" / "summary.csv").exists()
    assert set(summary["execution_mode"]) == {
        "PLAIN_OPTION_BUY",
        "HEDGED_OPTION_BUY",
        "HEDGED_OPTION_SELL",
    }
    assert (summary["starting_balance"] == 1_000_000.0).all()

    # Running backtest again to same directory must overwrite rather than duplicate CSV rows
    trade_csv = tmp_path / "bt_reports" / "trades" / "supertrend__PLAIN_OPTION_BUY__FIXED_10X.csv"
    first_count = len(pd.read_csv(trade_csv))
    bt.run_dataframe(
        df=df,
        algo_names=["supertrend"],
        execution_modes=["PLAIN_OPTION_BUY"],
        sl_tp_presets=["FIXED_10X"],
        report_dir=str(tmp_path / "bt_reports"),
    )
    second_count = len(pd.read_csv(trade_csv))
    assert second_count == first_count
