#!/usr/bin/env python3
"""Re-run the top backtest combinations on the longest *cached* real-quote window.

Safety notes
------------
- Reads only ``data/historical/*.csv`` (no Angel API calls, no new logins), so a
  concurrently running ``--mode live`` process is not affected.
- Writes results to a fresh ``backtest_reports/top10_validation`` directory and
  never touches ``data/paper_trades/`` or the existing ``backtest_reports/summary.csv``.

Usage
-----
    python3 scripts/run_top10_backtest.py            # both cached windows
    python3 scripts/run_top10_backtest.py --window 5m
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

import pandas as pd

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from src.backtester import NiftyFNOBacktester  # noqa: E402
from src.execution_modes import QuoteProvider  # noqa: E402
from src.nifty_universe import NiftyUniverse  # noqa: E402

SPOT_TOKEN = "99926000"
HISTORICAL_DIR = os.path.join(REPO_DIR, "data", "historical")
REPORT_ROOT = os.path.join(REPO_DIR, "backtest_reports", "top10_validation")

# Top-10 combinations taken from backtest_reports/summary.csv (>=10 closed trades,
# deduplicated per algorithm, ranked by realized P&L).
TOP_COMBOS = [
    {"algo": "vwap_intraday", "label": "VWAP_Intraday", "execution_mode": "HEDGED_OPTION_BUY", "sl_tp_preset": "SL50_TP100", "timeframe": "15m", "dte_mode": "INCLUDE_0DTE", "strike_offset": "OTM"},
    {"algo": "atr_breakout", "label": "ATRBreakout_14_0.9", "execution_mode": "HEDGED_OPTION_BUY", "sl_tp_preset": "SL10_TP20", "timeframe": "5m", "dte_mode": "NO_0DTE", "strike_offset": "OTM"},
    {"algo": "parabolic_sar", "label": "ParabolicSAR_0.02_0.2", "execution_mode": "HEDGED_OPTION_BUY", "sl_tp_preset": "SL50_TP100", "timeframe": "5m", "dte_mode": "NO_0DTE", "strike_offset": "OTM"},
    {"algo": "williams_r", "label": "WilliamsR_14", "execution_mode": "HEDGED_OPTION_BUY", "sl_tp_preset": "FIXED_15X", "timeframe": "5m", "dte_mode": "NO_0DTE", "strike_offset": "OTM"},
    {"algo": "stochastic", "label": "Stoch_14_3", "execution_mode": "HEDGED_OPTION_BUY", "sl_tp_preset": "SL50_TP100", "timeframe": "3m", "dte_mode": "NO_0DTE", "strike_offset": "OTM"},
    {"algo": "adx_trend", "label": "ADX_14_20", "execution_mode": "HEDGED_OPTION_BUY", "sl_tp_preset": "SL20_TP60", "timeframe": "3m", "dte_mode": "INCLUDE_0DTE", "strike_offset": "OTM"},
    {"algo": "price_action", "label": "PriceAction_BOTH", "execution_mode": "HEDGED_OPTION_BUY", "sl_tp_preset": "SL10_TP30", "timeframe": "3m", "dte_mode": "NO_0DTE", "strike_offset": "OTM"},
    {"algo": "macd_trend", "label": "MACD_12_26_9", "execution_mode": "HEDGED_OPTION_BUY", "sl_tp_preset": "FIXED_15X", "timeframe": "3m", "dte_mode": "INCLUDE_0DTE", "strike_offset": "ATM"},
    {"algo": "cci", "label": "CCI_20", "execution_mode": "HEDGED_OPTION_BUY", "sl_tp_preset": "FIXED_15X", "timeframe": "3m", "dte_mode": "INCLUDE_0DTE", "strike_offset": "OTM"},
    {"algo": "momentum", "label": "Momentum_RSI14_MACD", "execution_mode": "HEDGED_OPTION_BUY", "sl_tp_preset": "FIXED_15X", "timeframe": "3m", "dte_mode": "INCLUDE_0DTE", "strike_offset": "OTM"},
]

# Longest contiguous cached windows (from data/historical file names).
WINDOWS = {
    "5m": {"interval": "FIVE_MINUTE", "from_date": "2026-11-12 09:15", "to_date": "2026-12-10 15:30", "timeframes": {"5m", "15m"}},
    "1m": {"interval": "ONE_MINUTE", "from_date": "2026-12-01 09:15", "to_date": "2026-12-10 15:30", "timeframes": {"3m"}},
}


def _cache_clean(value: str) -> str:
    return value.replace(" ", "_").replace(":", "")


def load_spot(interval: str, from_date: str, to_date: str) -> pd.DataFrame | None:
    path = os.path.join(HISTORICAL_DIR, f"NSE_{SPOT_TOKEN}_{interval}_{_cache_clean(from_date)}_{_cache_clean(to_date)}.csv")
    if not os.path.exists(path):
        return None
    df = pd.read_csv(path)
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    return df


def load_quote_provider(universe: NiftyUniverse, interval: str) -> QuoteProvider:
    qp = QuoteProvider(angel_client=None, candle_interval=interval, allow_ltp_fallback=False)
    token_to_symbol = {str(c.token): c.symbol for c in universe.contracts.values()}
    pattern = re.compile(rf"^NFO_(\d+)_{re.escape(interval)}_.*\.csv$")
    loaded = 0
    for name in os.listdir(HISTORICAL_DIR):
        match = pattern.match(name)
        if not match:
            continue
        token = match.group(1)
        symbol = token_to_symbol.get(token)
        if not symbol:
            continue
        df = pd.read_csv(os.path.join(HISTORICAL_DIR, name))
        if df.empty:
            continue
        df["timestamp"] = pd.to_datetime(df["timestamp"])
        qp.load_option_candles(symbol, token, df)
        loaded += 1
    print(f"Loaded {loaded} cached {interval} option files for {len(token_to_symbol)} universe contracts.")
    return qp


def run_combo(backtester, config, universe, qp, spot_df, combo, report_dir, window) -> dict | None:
    result = backtester.run_dataframe(
        df=spot_df,
        algo_names=[combo["algo"]],
        execution_modes=[combo["execution_mode"]],
        sl_tp_presets=[combo["sl_tp_preset"]],
        timeframes=[combo["timeframe"]],
        dte_modes=[combo["dte_mode"]],
        strike_offsets=[combo["strike_offset"]],
        report_dir=report_dir,
        universe=universe,
        quote_provider=qp,
        write_trade_files=False,
    )
    if result is None or result.empty:
        return None
    row = result.iloc[0].to_dict()
    row["algo_label"] = combo.get("label", combo["algo"])
    row["window"] = window
    return row


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--window", choices=["5m", "1m", "all"], default="all")
    parser.add_argument("--out", default=REPORT_ROOT)
    args = parser.parse_args()

    with open(os.path.join(REPO_DIR, "config", "default_config.json")) as fh:
        config = json.load(fh)

    universe = NiftyUniverse(
        lot_size=int(config["nifty"]["lot_size"]),
        strike_step=int(config["nifty"]["strike_step"]),
        expiry_weekday=int(config["nifty"]["expiry_weekday"]),
    )
    universe.load_scrip_master(download=False)

    backtester = NiftyFNOBacktester(config)
    selected = ["5m", "1m"] if args.window == "all" else [args.window]
    rows = []

    for window in selected:
        spec = WINDOWS[window]
        spot_df = load_spot(spec["interval"], spec["from_date"], spec["to_date"])
        if spot_df is None or spot_df.empty:
            print(f"[{window}] No cached spot data for {spec['from_date']} -> {spec['to_date']}, skipping.")
            continue
        print(f"[{window}] spot {spec['from_date']} -> {spec['to_date']} ({len(spot_df)} bars)")
        qp = load_quote_provider(universe, spec["interval"])
        report_dir = os.path.join(args.out, window)
        os.makedirs(report_dir, exist_ok=True)
        for combo in TOP_COMBOS:
            if combo["timeframe"] not in spec["timeframes"]:
                continue
            row = run_combo(backtester, config, universe, qp, spot_df, combo, report_dir, window)
            if row:
                rows.append(row)
                print(f"  {combo.get('label', combo['algo']):<24} {combo['timeframe']:>3}  pnl={row['realized_pnl']:>12,.0f}  trades={int(row['closed_trades']):>4}  win={row['win_rate_pct']:.1f}%")

    if not rows:
        print("No results produced.")
        return 1
    summary = pd.DataFrame(rows).sort_values("realized_pnl", ascending=False).reset_index(drop=True)
    os.makedirs(args.out, exist_ok=True)
    out_path = os.path.join(args.out, "summary.csv")
    summary.to_csv(out_path, index=False)
    print(f"\nWrote {len(summary)} rows -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
