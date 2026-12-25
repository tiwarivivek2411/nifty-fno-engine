#!/usr/bin/env python3
"""Beautified live leaderboard sidecar for the NIFTY F&O engine.

Why a sidecar?
--------------
The live engine already owns port 5055 and its Flask routes cannot be added to
a *running* process. This script reads the per-engine state files that the
live process already writes (``data/paper_trades/matrix/*_state.json``) and
serves a pretty top-N dashboard on a **separate** port, without touching,
restarting or even calling the live process.

It also keeps an in-memory/on-disk P&L history so the dashboard can draw a
sparkline per strategy "over time".

Usage
-----
    python3 scripts/pretty_leaderboard.py                 # http://127.0.0.1:5057
    python3 scripts/pretty_leaderboard.py --once          # print top 20, exit
    python3 scripts/pretty_leaderboard.py --port 5058 --interval 30
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urlparse

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from src.backtest_board import load_backtest_snapshot  # noqa: E402
from src.leaderboard_ui import dedupe_and_rank, render_leaderboard_html  # noqa: E402
from src.orderflow_alerts import ORDERFLOW_ALGO_KEYS  # noqa: E402
from src.trades_data import build_trades_payload, daily_pnl_series, is_safe_key  # noqa: E402
from src.trades_ui import render_trades_html  # noqa: E402

MAX_POINTS = 240


def _safe_float(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _safe_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


class SnapshotStore:
    """Scans the live state directory and keeps a cached, ranked snapshot."""

    def __init__(self, matrix_dir: str, history_file: str, limit: int = 20):
        self.matrix_dir = matrix_dir
        self.history_file = history_file
        self.limit = limit
        self._file_cache: Dict[str, Tuple[int, int, dict]] = {}
        self._history: Dict[str, List[List[float]]] = {}
        self._lock = threading.Lock()
        self._top: List[dict] = []
        self._engines = 0
        self._updated_at: Optional[str] = None
        self._load_history()

    # -- persistence -----------------------------------------------------
    def _load_history(self) -> None:
        try:
            with open(self.history_file) as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                self._history = {
                    str(k): [[float(p[0]), float(p[1])] for p in pts if isinstance(p, list) and len(p) == 2][-MAX_POINTS:]
                    for k, pts in data.items()
                }
        except (OSError, ValueError, TypeError):
            self._history = {}

    def _save_history(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.history_file) or ".", exist_ok=True)
            tmp = f"{self.history_file}.tmp"
            with open(tmp, "w") as fh:
                json.dump(self._history, fh)
            os.replace(tmp, self.history_file)
        except OSError:
            pass

    # -- scan ------------------------------------------------------------
    def _read_state(self, path: str, mtime_ns: int, size: int) -> Optional[dict]:
        cached = self._file_cache.get(path)
        if cached and cached[0] == mtime_ns and cached[1] == size:
            return cached[2]
        try:
            with open(path) as fh:
                row = json.load(fh)
        except (OSError, ValueError):
            return cached[2] if cached else None
        self._file_cache[path] = (mtime_ns, size, row)
        return row

    def _attach_daily(self, row: dict) -> None:
        key = row.get("strategy_key") or ""
        series = {"days": [], "max_drawdown": 0.0, "max_drawdown_pct": 0.0}
        if is_safe_key(key):
            state = self.read_state(key)
            starting = _safe_float(state.get("starting_balance")) if state else 1_000_000.0
            series = daily_pnl_series(
                os.path.join(self.matrix_dir, f"{key}.csv"),
                starting_balance=starting,
            )
        row["daily"] = series["days"]
        row["max_drawdown"] = series["max_drawdown"]
        row["max_drawdown_pct"] = series["max_drawdown_pct"]

    def read_state(self, key: str) -> Optional[dict]:
        path = os.path.join(self.matrix_dir, f"{key}_state.json")
        try:
            stat = os.stat(path)
        except OSError:
            return None
        return self._read_state(path, stat.st_mtime_ns, stat.st_size)

    def poll(self) -> dict:
        rows: List[dict] = []
        engines = 0
        try:
            entries = list(os.scandir(self.matrix_dir))
        except OSError:
            entries = []
        for entry in entries:
            if not entry.name.endswith("_state.json"):
                continue
            engines += 1
            try:
                stat = entry.stat()
            except OSError:
                continue
            state = self._read_state(entry.path, stat.st_mtime_ns, stat.st_size)
            if not state:
                continue
            realized = _safe_float(state.get("realized_pnl"))
            unrealized = _safe_float(state.get("unrealized_pnl"))
            total = realized + unrealized
            starting = _safe_float(state.get("starting_balance")) or 1_000_000.0
            rows.append(
                {
                    "strategy_key": entry.name[: -len("_state.json")],
                    "algo": state.get("algo"),
                    "execution_mode": state.get("execution_mode"),
                    "sl_tp_preset": state.get("sl_tp_preset"),
                    "timeframe": state.get("timeframe"),
                    "dte_mode": state.get("dte_mode"),
                    "strike_offset": state.get("strike_offset"),
                    "starting_balance": starting,
                    "total_pnl": total,
                    "return_pct": round((total / starting) * 100.0, 2),
                    "closed_trades": _safe_int(state.get("closed_trades_count")),
                    "win_rate_pct": _safe_float(state.get("win_rate_pct")),
                    "open_positions": _safe_int(state.get("open_positions_count")),
                    "last_timestamp": state.get("last_timestamp"),
                }
            )

        ranked = dedupe_and_rank(rows, limit=max(self.limit, 60))
        for row in ranked[: self.limit]:
            self._attach_daily(row)
        now_ms = int(time.time() * 1000)
        for row in ranked[:60]:
            key = row.get("history_key") or row["strategy_key"] or row["algo"]
            points = self._history.setdefault(key, [])
            points.append([now_ms, float(row["total_pnl"])])
            if len(points) > MAX_POINTS:
                del points[: len(points) - MAX_POINTS]

        top = ranked[: self.limit]
        snapshot = {
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "engines": engines,
            "count": len(top),
            "top": top,
            "history": {
                (r.get("history_key") or r["strategy_key"]): self._history.get(
                    r.get("history_key") or r["strategy_key"], []
                )
                for r in top
            },
        }
        extra_rows: List[dict] = []
        extra_dir = os.path.join(os.path.dirname(self.matrix_dir), "matrix_orderflow_1L")
        if os.path.isdir(extra_dir):
            try:
                for entry in os.scandir(extra_dir):
                    if not entry.name.endswith("_state.json"):
                        continue
                    stat = entry.stat()
                    st = self._read_state(entry.path, stat.st_mtime_ns, stat.st_size)
                    if not st:
                        continue
                    r_pnl = _safe_float(st.get("realized_pnl"))
                    u_pnl = _safe_float(st.get("unrealized_pnl"))
                    tot = r_pnl + u_pnl
                    sb = _safe_float(st.get("starting_balance")) or 100_000.0
                    extra_rows.append(
                        {
                            "strategy_key": entry.name[: -len("_state.json")],
                            "algo": st.get("algo"),
                            "execution_mode": st.get("execution_mode"),
                            "sl_tp_preset": st.get("sl_tp_preset"),
                            "timeframe": st.get("timeframe"),
                            "dte_mode": st.get("dte_mode"),
                            "strike_offset": st.get("strike_offset"),
                            "starting_balance": sb,
                            "total_pnl": tot,
                            "return_pct": round((tot / sb) * 100.0, 2),
                            "closed_trades": _safe_int(st.get("closed_trades_count")),
                            "win_rate_pct": _safe_float(st.get("win_rate_pct")),
                            "open_positions": _safe_int(st.get("open_positions_count")),
                            "last_timestamp": st.get("last_timestamp"),
                        }
                    )
            except OSError:
                pass

        with self._lock:
            self._all_rows = list(rows)
            self._extra_rows = extra_rows
            self._top = top
            self._engines = engines
            self._updated_at = snapshot["updated_at"]
            self._save_history()
        return snapshot

    def filtered_snapshot(self, algo_only: bool = False, capital_target: Optional[float] = None) -> dict:
        with self._lock:
            pool = list(getattr(self, "_all_rows", [])) + list(getattr(self, "_extra_rows", []))
            updated_at = self._updated_at
        if algo_only:
            pool = [
                r for r in pool
                if str(r.get("strategy_key", "")).split("__", 1)[0].lower() in ORDERFLOW_ALGO_KEYS
            ]
        if capital_target is not None:
            pool = [
                r for r in pool
                if abs(_safe_float(r.get("starting_balance")) - capital_target) < 1.0
            ]
        ranked = dedupe_and_rank(pool, limit=self.limit, per_algo=False)
        for row in ranked:
            self._attach_daily(row)
        return {
            "updated_at": updated_at,
            "engines": len(pool),
            "count": len(ranked),
            "top": ranked,
            "history": {
                (r.get("history_key") or r["strategy_key"]): self._history.get(
                    r.get("history_key") or r["strategy_key"], []
                )
                for r in ranked
            },
        }

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "updated_at": self._updated_at,
                "engines": self._engines,
                "count": len(self._top),
                "top": list(self._top),
                "history": {
                    (r.get("history_key") or r["strategy_key"]): self._history.get(
                        r.get("history_key") or r["strategy_key"], []
                    )
                    for r in self._top
                },
            }


def _poller(store: SnapshotStore, interval: float, stop: threading.Event) -> None:
    while not stop.is_set():
        started = time.time()
        try:
            store.poll()
        except Exception as exc:  # keep the dashboard alive on any scan error
            print(f"[leaderboard] scan error: {exc}", file=sys.stderr)
        elapsed = time.time() - started
        stop.wait(max(5.0, interval - elapsed))


class Handler(BaseHTTPRequestHandler):
    store: SnapshotStore
    limit: int = 20
    refresh_seconds: int = 60

    def log_message(self, fmt, *args):  # keep the console quiet
        return

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _query_key(self) -> str:
        query = parse_qs(urlparse(self.path).query)
        return (query.get("key") or [""])[0]

    def _trades_payload(self, key: str) -> Optional[dict]:
        if "__BT__" in key:
            suite_id, raw_key = key.split("__BT__", 1)
            if is_safe_key(suite_id) and is_safe_key(raw_key):
                bt_trades_dir = os.path.join(REPO_DIR, "backtest_reports", suite_id, "trades")
                csv_path = os.path.join(bt_trades_dir, f"{raw_key}.csv")
                state_path = os.path.join(bt_trades_dir, f"{raw_key}_state.json")
                starting = 1_000_000.0
                if "30k" in suite_id:
                    starting = 30_000.0
                elif "100k" in suite_id or "1lakh" in suite_id:
                    starting = 100_000.0
                if os.path.isfile(state_path):
                    try:
                        with open(state_path, "r", encoding="utf-8") as fh:
                            starting = _safe_float(json.load(fh).get("starting_balance"), starting)
                    except Exception:
                        pass
                return build_trades_payload(csv_path, key, starting_balance=starting)
        state = self.store.read_state(key)
        starting = _safe_float(state.get("starting_balance")) if state else 1_000_000.0
        return build_trades_payload(
            os.path.join(self.store.matrix_dir, f"{key}.csv"),
            key,
            starting_balance=starting,
        )

    def do_GET(self):  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/", "/top", "/leaderboard", "/leaderboard/top"):
            html = render_leaderboard_html(
                api_url="/api/leaderboard/top",
                refresh_seconds=self.refresh_seconds,
                limit=self.limit,
                title="NIFTY F&O — Live Algo Leaderboard",
            )
            self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/leaderboard/orderflow":
            html = render_leaderboard_html(
                api_url="/api/leaderboard/orderflow",
                refresh_seconds=self.refresh_seconds,
                limit=self.limit,
                title="NIFTY F&O — Orderflow Leaderboard",
                per_algo=False,
            )
            self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/leaderboard/1lakh":
            html = render_leaderboard_html(
                api_url="/api/leaderboard/1lakh",
                refresh_seconds=self.refresh_seconds,
                limit=self.limit,
                title="NIFTY F&O — 1-Lakh Capital Leaderboard",
                per_algo=False,
            )
            self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/leaderboard/backtests":
            query = parse_qs(urlparse(self.path).query)
            suite = (query.get("suite") or ["all"])[0].strip().lower()
            nav = (
                '<div class="chips" style="margin-bottom:14px">'
                '<a class="chip" href="/leaderboard/backtests?suite=all">All Backtests</a>'
                '<a class="chip" href="/leaderboard/backtests?suite=of">BT × Orderflow</a>'
                '<a class="chip" href="/leaderboard/backtests?suite=1lakh">BT × 1 Lakh</a>'
                '<a class="chip" href="/leaderboard/backtests?suite=clean">BT × Clean 1L (No Lookahead)</a>'
                '<a class="chip" href="/leaderboard/backtests?suite=10lakh">BT × 10 Lakh Full</a>'
                "</div>"
            )
            html = render_leaderboard_html(
                api_url=f"/api/leaderboard/backtests?suite={quote(suite)}",
                refresh_seconds=120,
                limit=self.limit,
                title=f"NIFTY F&O — Backtest Results ({suite.upper()})",
                per_algo=False,
                extra_nav_html=nav,
            )
            self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/trades":
            key = self._query_key()
            if not is_safe_key(key):
                self._send(400, b'{"error":"invalid strategy key"}', "application/json")
                return
            html = render_trades_html(
                api_url="/api/trades?key=" + quote(key),
                key=key,
                back_url="/leaderboard/top",
                refresh_seconds=self.refresh_seconds,
            )
            self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/api/leaderboard/top":
            payload = json.dumps(self.store.snapshot(), separators=(",", ":")).encode("utf-8")
            self._send(200, payload, "application/json")
        elif path == "/api/leaderboard/orderflow":
            payload = json.dumps(self.store.filtered_snapshot(algo_only=True), separators=(",", ":")).encode("utf-8")
            self._send(200, payload, "application/json")
        elif path == "/api/leaderboard/1lakh":
            payload = json.dumps(self.store.filtered_snapshot(capital_target=100_000.0), separators=(",", ":")).encode("utf-8")
            self._send(200, payload, "application/json")
        elif path == "/api/leaderboard/backtests":
            query = parse_qs(urlparse(self.path).query)
            suite = (query.get("suite") or ["all"])[0].strip().lower()
            snap = load_backtest_snapshot(
                report_root=os.path.join(REPO_DIR, "backtest_reports"),
                suite=suite,
                limit=self.limit,
            )
            payload = json.dumps(snap, separators=(",", ":")).encode("utf-8")
            self._send(200, payload, "application/json")
        elif path == "/api/trades":
            key = self._query_key()
            if not is_safe_key(key):
                self._send(400, b'{"error":"invalid strategy key"}', "application/json")
                return
            payload = self._trades_payload(key)
            if payload is None:
                self._send(404, b'{"error":"no ledger for strategy"}', "application/json")
                return
            self._send(200, json.dumps(payload, separators=(",", ":")).encode("utf-8"), "application/json")
        elif path == "/health":
            self._send(200, b'{"status":"ok"}', "application/json")
        else:
            self._send(404, b'{"error":"not found"}', "application/json")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Pretty top-N live leaderboard sidecar")
    parser.add_argument("--matrix-dir", default=os.path.join(REPO_DIR, "data", "paper_trades", "matrix"))
    parser.add_argument("--history-file", default=os.path.join(REPO_DIR, "data", "leaderboard_history.json"))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5057)
    parser.add_argument("--interval", type=float, default=60.0, help="Seconds between state scans")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--once", action="store_true", help="Print the top-N snapshot and exit")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    store = SnapshotStore(args.matrix_dir, args.history_file, limit=args.limit)

    if args.once:
        snapshot = store.poll()
        print(json.dumps(snapshot["top"], indent=2))
        print(f"\nScanned {snapshot['engines']} engines at {snapshot['updated_at']}")
        return 0

    stop = threading.Event()
    thread = threading.Thread(target=_poller, args=(store, args.interval, stop), daemon=True)
    thread.start()

    Handler.store = store
    Handler.limit = args.limit
    Handler.refresh_seconds = max(5, int(args.interval))
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Pretty leaderboard: http://{args.host}:{args.port}/leaderboard/top")
    print(f"Reading state from: {args.matrix_dir} (scan every {int(args.interval)}s)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
