"""Shared loader/filter for backtest summary CSVs across suites (All, Orderflow, 1-Lakh, 10-Lakh)."""

import csv
import os
from typing import Dict, List, Optional

from .leaderboard_ui import dedupe_and_rank
from .orderflow_alerts import ORDERFLOW_ALGO_KEYS


def _safe_float(val, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _safe_int(val, default: int = 0) -> int:
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def discover_summary_csvs(report_root: str = "backtest_reports") -> List[Dict[str, str]]:
    """Find root and subdirectory summary.csv files under `report_root`."""
    found: List[Dict[str, str]] = []
    if not os.path.isdir(report_root):
        return found
    root_csv = os.path.join(report_root, "summary.csv")
    if os.path.isfile(root_csv):
        found.append({"id": "10lakh", "label": "BT x 10L Full", "path": root_csv})
    for entry in sorted(os.scandir(report_root), key=lambda e: e.name):
        if not entry.is_dir():
            continue
        sub_csv = os.path.join(entry.path, "summary.csv")
        if os.path.isfile(sub_csv):
            found.append({"id": entry.name, "label": entry.name, "path": sub_csv})
    return found


def load_backtest_snapshot(
    report_root: str = "backtest_reports",
    suite: str = "all",
    limit: int = 20,
) -> dict:
    """
    Load backtest rows from `summary.csv` files and filter by suite:
    - `all`: all backtest runs combined
    - `of` / `orderflow`: orderflow & footprint algorithms across backtests
    - `1lakh` / `1l`: 1-Lakh capital (`starting_balance == 100000`) backtests
    - `10lakh` / `10l`: 10-Lakh capital (`starting_balance == 1000000`) backtests
    """
    suite_norm = (suite or "all").strip().lower()
    files = discover_summary_csvs(report_root)
    rows: List[dict] = []

    for f_info in files:
        try:
            with open(f_info["path"], newline="", encoding="utf-8") as fh:
                reader = csv.DictReader(fh)
                for r in reader:
                    closed = _safe_int(r.get("closed_trades"))
                    if closed <= 0:
                        continue
                    key = str(r.get("strategy_key") or "")
                    algo_key = key.split("__", 1)[0].lower()
                    sb = _safe_float(r.get("starting_balance"), 1_000_000.0)
                    if suite_norm in ("of", "orderflow") and algo_key not in ORDERFLOW_ALGO_KEYS:
                        continue
                    if suite_norm in ("1lakh", "1l") and abs(sb - 100_000.0) >= 1.0:
                        continue
                    if suite_norm in ("10lakh", "10l") and abs(sb - 1_000_000.0) >= 1.0:
                        continue
                    if suite_norm in ("clean", "nolookahead") and not f_info["id"].startswith("clean_hedged_"):
                        continue
                    pnl = _safe_float(r.get("realized_pnl"))
                    rows.append(
                        {
                            "strategy_key": f"{f_info['id']}__BT__{key}",
                            "algo": f"{r.get('algo', algo_key)} [{f_info['id']}]",
                            "execution_mode": r.get("execution_mode", "?"),
                            "sl_tp_preset": r.get("sl_tp_preset", "?"),
                            "timeframe": r.get("timeframe", "?"),
                            "dte_mode": r.get("dte_mode", "INCLUDE_0DTE"),
                            "strike_offset": r.get("strike_offset", "ATM"),
                            "starting_balance": sb,
                            "total_pnl": round(pnl, 2),
                            "return_pct": round(_safe_float(r.get("return_pct")), 2),
                            "closed_trades": closed,
                            "win_rate_pct": round(_safe_float(r.get("win_rate_pct")), 2),
                            "open_positions": 0,
                        }
                    )
        except Exception:
            continue

    ranked = dedupe_and_rank(rows, limit=limit, per_algo=False)
    return {
        "suite": suite_norm,
        "engines": len(rows),
        "count": len(ranked),
        "top": ranked,
        "history": {},
    }
