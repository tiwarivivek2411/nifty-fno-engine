"""Parse a per-strategy paper-trade ledger into a UI-friendly payload.

The live engine appends one CSV row per leg event (ENTRY / EXIT) to
``data/paper_trades/matrix/<strategy_key>.csv``. This module folds those leg
events back into one record per position so the trades page can show real
trades (entry -> exit, P&L, reason) instead of raw leg noise.
"""
from __future__ import annotations

import csv
import os
import re
from datetime import datetime
from typing import Dict, List, Optional

_KEY_RE = re.compile(r"^[A-Za-z0-9_]+$")


def is_safe_key(key: str) -> bool:
    """True for a plain strategy key (no slashes, no traversal)."""
    return bool(key) and len(key) <= 300 and bool(_KEY_RE.match(key))


def _float(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _int(value) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _parse_ts(value: str) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _stamp(dt: Optional[datetime]) -> Optional[str]:
    return dt.strftime("%Y-%m-%d %H:%M") if dt else None


def _weighted_price(rows: List[dict], field: str = "entry_price") -> Optional[float]:
    total_qty = sum(_int(r.get("qty")) for r in rows)
    if total_qty <= 0:
        return _float(rows[0].get(field)) if rows else None
    return round(sum(_float(r.get(field)) * _int(r.get("qty")) for r in rows) / total_qty, 2)


def _group_positions(rows: List[dict]) -> List[dict]:
    order: List[str] = []
    groups: Dict[str, List[dict]] = {}
    for row in rows:
        pid = str(row.get("position_id") or "").strip() or "UNKNOWN"
        if pid not in groups:
            groups[pid] = []
            order.append(pid)
        groups[pid].append(row)

    trades: List[dict] = []
    for pid in order:
        events = groups[pid]
        entries = [r for r in events if str(r.get("event_type", "")).upper() == "ENTRY"]
        exits = [r for r in events if str(r.get("event_type", "")).upper() == "EXIT"]
        first = events[0]
        last = events[-1]

        entry_time = _parse_ts(entries[0].get("timestamp")) if entries else _parse_ts(first.get("timestamp"))
        exit_time = _parse_ts(exits[-1].get("timestamp")) if exits else None
        closed = bool(exits)
        duration = round((exit_time - entry_time).total_seconds() / 60.0) if entry_time and exit_time else None

        symbols: List[str] = []
        for row in entries or events:
            symbol = str(row.get("symbol") or "").strip()
            if symbol and symbol not in symbols:
                symbols.append(symbol)

        net_pnl = round(sum(_float(r.get("net_pnl")) for r in exits), 2)
        charges = round(sum(_float(r.get("charges")) for r in exits), 2)
        capital = sum(_float(r.get("capital_allocated")) for r in entries)
        entry_price = _weighted_price(entries) if entries else None
        exit_price = _weighted_price(exits, "exit_price") if exits else None
        pnl_pct = round((net_pnl / capital) * 100.0, 2) if capital > 0 else _float(exits[-1].get("net_pnl_pct")) if exits else 0.0

        trades.append(
            {
                "position_id": pid,
                "status": "CLOSED" if closed else "OPEN",
                "bias": str(first.get("bias") or ""),
                "symbols": symbols,
                "legs": len(entries) or len(events),
                "lots": max((_int(r.get("lots")) for r in entries), default=0),
                "qty": sum(_int(r.get("qty")) for r in entries),
                "entry_time": _stamp(entry_time),
                "exit_time": _stamp(exit_time),
                "duration_min": duration,
                "entry_price": entry_price,
                "exit_price": exit_price,
                "capital": round(capital, 2),
                "net_pnl": net_pnl,
                "net_pnl_pct": pnl_pct,
                "charges": charges,
                "reason": str((exits[-1].get("exit_reason") if exits else "") or ""),
                "_sort": exit_time or entry_time or datetime.min,
            }
        )
    trades.sort(key=lambda t: t["_sort"], reverse=True)
    for trade in trades:
        trade.pop("_sort", None)
    return trades


def build_trades_payload(
    csv_path: str,
    key: str,
    starting_balance: float = 1_000_000.0,
    limit: int = 500,
) -> Optional[dict]:
    """Return the trades payload for one strategy, or None if there is no ledger."""
    if not os.path.exists(csv_path):
        return None
    try:
        with open(csv_path, newline="") as fh:
            rows = list(csv.DictReader(fh))
    except OSError:
        return None

    meta = rows[0] if rows else {}
    # strategy_key = algo__mode__preset__timeframe__dte__strike
    parts = key.split("__")
    timeframe = parts[3] if len(parts) > 3 else ""
    dte_mode = parts[4] if len(parts) > 4 else ""
    strike_offset = parts[5] if len(parts) > 5 else ""
    trades = _group_positions(rows)
    closed = [t for t in trades if t["status"] == "CLOSED"]
    open_trades = [t for t in trades if t["status"] == "OPEN"]
    realized = round(sum(t["net_pnl"] for t in closed), 2)
    wins = sum(1 for t in closed if t["net_pnl"] > 0)
    starting = _float(starting_balance) or 1_000_000.0

    bal = starting
    for t in reversed(closed):
        bal = round(bal + t["net_pnl"], 2)
        t["balance_after"] = bal
    for t in open_trades:
        t["balance_after"] = None

    return {
        "key": key,
        "algo": str(meta.get("algo_name") or key.split("__")[0]),
        "execution_mode": str(meta.get("execution_mode") or ""),
        "sl_tp_preset": str(meta.get("sl_tp_preset") or ""),
        "timeframe": timeframe,
        "dte_mode": dte_mode,
        "strike_offset": strike_offset,
        "summary": {
            "realized_pnl": realized,
            "return_pct": round((realized / starting) * 100.0, 2),
            "closed_trades": len(closed),
            "wins": wins,
            "win_rate_pct": round((wins / len(closed)) * 100.0, 2) if closed else 0.0,
            "charges": round(sum(t["charges"] for t in closed), 2),
            "open_positions": len(open_trades),
            "starting_balance": starting,
        },
        "total_trades": len(trades),
        "truncated": len(trades) > limit,
        "trades": trades[: max(1, limit)],
    }


def daily_pnl_series(csv_path: str, starting_balance: float = 1_000_000.0) -> dict:
    """Realized P&L per calendar day plus the cumulative curve and max drawdown.

    Built from the EXIT rows of a strategy ledger (one row per leg, so hedged
    exits are summed). Returned shape:
        {"days": [{"date": "2026-12-11", "pnl": 1234.0, "cum": 1234.0}, ...],
         "max_drawdown": 567.0, "max_drawdown_pct": 0.06}
    ``max_drawdown`` is a positive magnitude of the deepest peak-to-trough dip.
    """
    empty = {"days": [], "max_drawdown": 0.0, "max_drawdown_pct": 0.0}
    if not csv_path or not os.path.exists(csv_path):
        return empty
    try:
        with open(csv_path, newline="") as fh:
            rows = list(csv.DictReader(fh))
    except OSError:
        return empty

    by_day: Dict[str, float] = {}
    for row in rows:
        if str(row.get("event_type", "")).upper() != "EXIT":
            continue
        ts = _parse_ts(row.get("timestamp"))
        if ts is None:
            continue
        day = ts.strftime("%Y-%m-%d")
        by_day[day] = by_day.get(day, 0.0) + _float(row.get("net_pnl"))

    if not by_day:
        return empty

    days: List[dict] = []
    cumulative = 0.0
    peak = 0.0
    max_dd = 0.0
    for day in sorted(by_day):
        pnl = round(by_day[day], 2)
        cumulative = round(cumulative + pnl, 2)
        peak = max(peak, cumulative)
        max_dd = min(max_dd, cumulative - peak)
        days.append({"date": day, "pnl": pnl, "cum": cumulative})

    starting = _float(starting_balance) or 1_000_000.0
    drawdown = round(-max_dd, 2)
    if drawdown == 0:
        drawdown = 0.0  # avoid JSON -0.0
    return {
        "days": days,
        "max_drawdown": drawdown,
        "max_drawdown_pct": round((drawdown / starting) * 100.0, 2),
    }
