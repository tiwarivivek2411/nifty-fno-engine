#!/usr/bin/env python3
"""Run zero-lookahead MCX CRUDEOIL backtest across all 30 algorithms."""

import argparse
import json
import os
import sys

from dotenv import load_dotenv

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from src.algorithms import ALGO_REGISTRY  # noqa: E402
from src.angel_client import AngelFNOClient  # noqa: E402
from src.backtester import NiftyFNOBacktester  # noqa: E402
from src.crudeoil_universe import CrudeOilUniverse  # noqa: E402
from src.execution_modes import QuoteProvider  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="MCX Crude Oil Zero-Lookahead Backtest")
    parser.add_argument("--totp", default=None, help="6-digit Angel One TOTP")
    parser.add_argument("--from-date", default="2026-11-25 09:00")
    parser.add_argument("--to-date", default="2026-12-24 23:30")
    parser.add_argument("--capital", type=float, default=100000.0)
    parser.add_argument("--report-dir", default="backtest_reports/clean_crudeoil_100k")
    args = parser.parse_args()

    load_dotenv()
    with open(os.path.join(REPO_DIR, "config", "default_config.json"), "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
    cfg["account"]["starting_balance"] = args.capital
    cfg["account"]["plain_buy_max_pct"] = 1.0
    cfg["account"]["hedged_trade_max_pct"] = 1.0

    universe = CrudeOilUniverse()
    universe.load_scrip_master(download=not os.path.isfile(universe.scrip_cache_path))
    fut = universe.get_nearest_futures_contract()
    if fut is None:
        raise RuntimeError("No CRUDEOIL futures contract found in MCX scrip master.")

    client = AngelFNOClient(
        api_key=os.getenv("ANGEL_API_KEY") or os.getenv("SMART_API_KEY"),
        client_code=os.getenv("ANGEL_CLIENT_CODE") or os.getenv("CLIENT_CODE"),
        password=os.getenv("ANGEL_PASSWORD") or os.getenv("CLIENT_PASSWORD"),
        totp_secret=os.getenv("ANGEL_TOTP_SECRET") or os.getenv("TOTP_SECRET"),
    )
    if not client.load_tokens():
        client.login(totp=args.totp)

    res = client.smart_api.getCandleData(
        {
            "exchange": "MCX",
            "symboltoken": str(fut.token),
            "interval": "ONE_MINUTE",
            "fromdate": args.from_date,
            "todate": args.to_date,
        }
    )
    rows = res.get("data") or []
    if not rows:
        raise RuntimeError(f"Angel MCX getCandleData returned 0 rows: {res}")

    import pandas as pd

    fut_df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
    mid = float(fut_df["close"].median())
    qp = QuoteProvider(allow_ltp_fallback=False)
    for opt_type in ("CE", "PE"):
        for off in ("ATM", "OTM", "ITM"):
            try:
                c = universe.resolve_option_contract(mid, opt_type, strike_offset=off)
                ores = client.smart_api.getCandleData(
                    {
                        "exchange": "MCX",
                        "symboltoken": str(c.token),
                        "interval": "ONE_MINUTE",
                        "fromdate": args.from_date,
                        "todate": args.to_date,
                    }
                )
                orows = ores.get("data") or []
                if orows:
                    odf = pd.DataFrame(orows, columns=["timestamp", "open", "high", "low", "close", "volume"])
                    qp.load_option_candles(c.symbol, c.token, odf)
            except Exception:
                continue

    bt = NiftyFNOBacktester(cfg)
    summary = bt.run_dataframe(
        fut_df,
        algo_names=sorted(ALGO_REGISTRY.keys()),
        execution_modes=["PLAIN_OPTION_BUY", "HEDGED_OPTION_BUY", "HEDGED_OPTION_SELL"],
        sl_tp_presets=["SL10_TP20", "SL10_TP30", "FIXED_10X", "SL20_TP50", "FIXED_15X"],
        timeframes=["3m", "5m", "15m"],
        dte_modes=["INCLUDE_0DTE"],
        strike_offsets=["ATM", "OTM", "ITM"],
        universe=universe,
        quote_provider=qp,
        write_trade_files=False,
        report_dir=args.report_dir,
    )
    print(f"Crude Oil backtest complete: {len(summary)} rows -> {args.report_dir}/summary.csv")


if __name__ == "__main__":
    main()
