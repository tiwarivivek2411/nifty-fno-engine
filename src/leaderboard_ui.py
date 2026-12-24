"""Beautified live leaderboard UI shared by the webhook server and the sidecar.

The page is intentionally dependency-free (no CDN, no framework): a dark
dashboard that keeps only the info you need to judge the best performing
strategies - P&L, return, trades, win rate, open positions and a small
sparkline of P&L over time.
"""
from __future__ import annotations

from typing import Dict, Iterable, List

DEDUPE_FIELDS = ("algo", "execution_mode", "sl_tp_preset", "timeframe", "strike_offset")


def _row_pnl(row: dict) -> float:
    if "total_pnl" in row:
        return float(row.get("total_pnl") or 0.0)
    return float(row.get("realized_pnl") or 0.0) + float(row.get("unrealized_pnl") or 0.0)


def _row_trades(row: dict) -> int:
    try:
        return int(row.get("closed_trades") or row.get("closed_trades_count") or 0)
    except (TypeError, ValueError):
        return 0


def _score(row: dict) -> tuple:
    """Rank P&L first, then prefer more trades and a higher win rate on ties."""
    return (_row_pnl(row), _row_trades(row), float(row.get("win_rate_pct") or 0.0))


def dedupe_and_rank(rows: Iterable[dict], limit: int = 20, per_algo: bool = True) -> List[dict]:
    """Rank the best performing strategies and collapse duplicate cohorts.

    With ``per_algo`` (the default) each algorithm appears exactly once, showing
    the single configuration that produced its best P&L. That is what makes the
    board readable: the live matrix runs every strategy under several SL/TP
    presets, timeframes, strike offsets and both DTE modes, so raw rows are
    dominated by near-identical variants of the same algorithm.

    Set ``per_algo=False`` to rank individual strategy combinations instead,
    collapsing only the duplicate DTE cohorts (identical on non-expiry days).
    """
    best: Dict[tuple, dict] = {}
    for row in rows:
        if per_algo:
            key = (str(row.get("algo", "")),)
        else:
            key = tuple(str(row.get(field, "")) for field in DEDUPE_FIELDS)
        current = best.get(key)
        if current is None or _score(row) > _score(current):
            best[key] = row

    ranked = sorted(best.values(), key=_score, reverse=True)
    out: List[dict] = []
    for rank, row in enumerate(ranked[: max(1, limit)], start=1):
        strategy_key = row.get("strategy_key", "")
        out.append(
            {
                "rank": rank,
                "strategy_key": strategy_key,
                # Stable key for the P&L history sparkline: per algo when
                # grouping, so the line does not jump when the best config
                # changes.
                "history_key": row.get("algo", strategy_key) if per_algo else strategy_key,
                "algo": row.get("algo", "?"),
                "execution_mode": row.get("execution_mode", "?"),
                "sl_tp_preset": row.get("sl_tp_preset", "?"),
                "timeframe": row.get("timeframe", "?"),
                "dte_mode": row.get("dte_mode", "?"),
                "strike_offset": row.get("strike_offset", "?"),
                "total_pnl": round(_row_pnl(row), 2),
                "return_pct": round(float(row.get("return_pct") or 0.0), 2),
                "closed_trades": _row_trades(row),
                "win_rate_pct": round(float(row.get("win_rate_pct") or 0.0), 2),
                "open_positions": int(row.get("open_positions") or row.get("open_positions_count") or 0),
            }
        )
    return out


def render_leaderboard_html(
    api_url: str,
    refresh_seconds: int = 60,
    limit: int = 20,
    title: str = "Live Algo Leaderboard",
    per_algo: bool = True,
    extra_nav_html: str = "",
) -> str:
    """Return the self-contained dashboard HTML.

    ``api_url`` may return either the raw ``{"leaderboard": [...]}`` payload or
    the sidecar ``{"top": [...], "history": {...}}`` payload.
    """
    return (
        _TEMPLATE.replace("__API_URL__", api_url)
        .replace("__REFRESH_SECONDS__", str(int(refresh_seconds)))
        .replace("__LIMIT__", str(int(limit)))
        .replace("__TITLE__", title)
        .replace("__PER_ALGO__", "true" if per_algo else "false")
        .replace("__EXTRA_NAV__", extra_nav_html)
    )


_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>__TITLE__</title>
<style>
  :root {
    --bg: #070b14;
    --panel: #0f172a;
    --panel-2: #111c33;
    --line: #1e2a44;
    --text: #e2e8f0;
    --muted: #8294b0;
    --green: #22c55e;
    --red: #f87171;
    --accent: #38bdf8;
    --gold: #fbbf24;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: radial-gradient(1200px 600px at 20% -10%, #13213d 0%, var(--bg) 55%);
    color: var(--text); font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif;
    min-height: 100vh;
  }
  header {
    padding: 28px 28px 18px; display: flex; flex-wrap: wrap; gap: 16px;
    align-items: flex-end; justify-content: space-between;
    border-bottom: 1px solid var(--line);
    background: linear-gradient(180deg, rgba(56,189,248,0.06), transparent);
  }
  h1 { margin: 0; font-size: 1.45rem; letter-spacing: 0.2px; }
  .sub { color: var(--muted); font-size: 0.85rem; margin-top: 6px; }
  .live { display: inline-flex; align-items: center; gap: 8px; font-size: 0.75rem; color: var(--accent);
          text-transform: uppercase; letter-spacing: 0.12em; font-weight: 700; }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--accent);
         box-shadow: 0 0 0 0 rgba(56,189,248,0.6); animation: pulse 1.8s infinite; }
  @keyframes pulse { 70% { box-shadow: 0 0 0 9px rgba(56,189,248,0); } 100% { box-shadow: 0 0 0 0 rgba(56,189,248,0); } }
  .chips { display: flex; flex-wrap: wrap; gap: 8px; }
  .chip { background: var(--panel); border: 1px solid var(--line); color: var(--muted);
          padding: 7px 11px; border-radius: 999px; font-size: 0.76rem; }
  .chip b { color: var(--text); font-weight: 600; }
  main { padding: 20px 28px 40px; }
  .cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; margin-bottom: 18px; }
  .card { background: linear-gradient(180deg, var(--panel-2), var(--panel)); border: 1px solid var(--line);
          border-radius: 14px; padding: 14px 16px; }
  .card .label { color: var(--muted); font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.08em; }
  .card .value { font-size: 1.35rem; font-weight: 700; margin-top: 6px; font-variant-numeric: tabular-nums; }
  .card .value.small { font-size: 1rem; }
  .up { color: var(--green); } .down { color: var(--red); } .flat { color: var(--muted); }
  .table-wrap { background: var(--panel); border: 1px solid var(--line); border-radius: 16px; overflow: auto; }
  table { width: 100%; border-collapse: collapse; font-size: 0.84rem; min-width: 820px; }
  thead th { position: sticky; top: 0; background: #0b1324; color: var(--muted); font-weight: 600;
             text-align: left; padding: 11px 10px; border-bottom: 1px solid var(--line); font-size: 0.72rem;
             text-transform: uppercase; letter-spacing: 0.07em; white-space: nowrap; z-index: 2; }
  thead th.sortable { cursor: pointer; user-select: none; }
  thead th.sortable:hover { color: var(--text); }
  thead th .arrow { display: inline-block; margin-left: 5px; opacity: 0.4; font-size: 0.95em; }
  thead th.sorted { color: var(--accent); }
  thead th.sorted .arrow { opacity: 1; }
  tbody td { padding: 10px 10px; border-bottom: 1px solid rgba(30,42,68,0.55); vertical-align: middle; white-space: nowrap; }
  tbody tr:hover { background: rgba(56,189,248,0.045); }
  tbody tr:last-child td { border-bottom: none; }
  .rank { font-weight: 700; color: var(--muted); font-variant-numeric: tabular-nums; }
  .rank.r1 { color: var(--gold); } .rank.r2 { color: #cbd5e1; } .rank.r3 { color: #d97706; }
  .algo { font-weight: 600; }
  .algo a { color: inherit; text-decoration: none; }
  .algo a:hover { color: var(--accent); text-decoration: underline; }
  .algo .go { color: var(--accent); font-size: 0.72em; margin-left: 3px; opacity: 0.8; }
  .tags { display: flex; gap: 4px; flex-wrap: nowrap; }
  .tag { font-size: 0.65rem; padding: 2px 6px; border-radius: 6px; background: #16233d; color: #9fb3d1;
         border: 1px solid #223252; }
  .tag.mode { color: #c4b5fd; border-color: #3b2f63; background: #1b1633; }
  .tag.dte { color: #93c5fd; border-color: #1e3a5f; background: #101d33; }
  .num { font-variant-numeric: tabular-nums; text-align: right; }
  th.num, td.num { text-align: right; }
  .winbar { display: inline-block; width: 64px; height: 5px; border-radius: 999px; background: #1b2740; overflow: hidden; vertical-align: middle; margin-right: 8px; }
  .winbar span { display: block; height: 100%; background: linear-gradient(90deg, #22c55e, #4ade80); }
  .open-dot { display: inline-block; width: 6px; height: 6px; border-radius: 50%; background: var(--accent);
              margin-left: 6px; vertical-align: middle; }
  .trendbtn { background: none; border: 0; padding: 0; margin: 0; cursor: pointer; display: inline-flex;
              align-items: center; gap: 4px; color: var(--muted); font: inherit; }
  .trendbtn:hover { color: var(--accent); }
  .trendbtn .chev { font-size: 0.72rem; line-height: 1; transition: transform .15s ease; }
  .trendbtn[aria-expanded="true"] .chev { transform: rotate(180deg); }
  .spark { width: 96px; height: 28px; display: block; }
  .chart-row td { padding: 0; background: #0a1120; border-bottom: 1px solid var(--line); }
  .chart-box { padding: 14px 18px 16px; }
  .chart-head { display: flex; flex-wrap: wrap; gap: 10px 22px; align-items: baseline; justify-content: space-between; margin-bottom: 4px; }
  .chart-title { font-size: 0.78rem; color: var(--muted); }
  .chart-title b { color: var(--text); font-weight: 600; }
  .chart-title .dd { color: var(--red); font-weight: 600; }
  .chart-legend { display: flex; gap: 14px; font-size: 0.7rem; color: var(--muted); flex-wrap: wrap; }
  .lg { display: inline-flex; align-items: center; gap: 5px; }
  .sw { width: 10px; height: 10px; border-radius: 2px; display: inline-block; }
  .chart-svg { width: 100%; height: 256px; display: block; }
  .chart-empty { color: var(--muted); font-size: 0.8rem; padding: 10px 0 4px; }
  .empty { padding: 40px; text-align: center; color: var(--muted); }
  footer { margin-top: 16px; color: var(--muted); font-size: 0.76rem; display: flex; gap: 16px; flex-wrap: wrap; }
  a { color: var(--accent); text-decoration: none; }
  .err { margin-bottom: 14px; padding: 10px 14px; border-radius: 10px; background: #3b1212; border: 1px solid #7f1d1d; color: #fecaca; font-size: 0.82rem; display: none; }
  @media (max-width: 1150px) { th.config, td.config { display: none; } }
  @media (max-width: 1060px) { th.ret, td.ret { display: none; } }
  @media (max-width: 720px) { header, main { padding-left: 14px; padding-right: 14px; } }
</style>
</head>
<body>
<header>
  <div>
    <span class="live"><span class="dot"></span> Live</span>
    <h1>__TITLE__</h1>
    <div class="sub">Top __LIMIT__ strategies by total P&amp;L &middot; click a header to sort &middot; click the trend for a daily P&amp;L / drawdown chart</div>
  </div>
  <div class="chips">
    <a class="chip" href="/leaderboard/top">All</a>
    <a class="chip" href="/leaderboard/orderflow">Orderflow</a>
    <a class="chip" href="/leaderboard/1lakh">1-Lakh</a>
    <a class="chip" href="/leaderboard/backtests">Backtests</a>
    <span class="chip">Engines <b id="chip-engines">–</b></span>
    <span class="chip">Updated <b id="chip-updated">–</b></span>
    <span class="chip">Next refresh <b id="chip-next">–</b>s</span>
    <a class="chip" href="__API_URL__" target="_blank" rel="noopener">Raw JSON ↗</a>
  </div>
</header>
<main>
  __EXTRA_NAV__
  <div class="err" id="err"></div>
  <section class="cards">
    <div class="card"><div class="label">Top P&amp;L</div><div class="value" id="stat-top">–</div></div>
    <div class="card"><div class="label">Best Algo</div><div class="value small" id="stat-best">–</div></div>
    <div class="card"><div class="label">Top-__LIMIT__ Trades</div><div class="value" id="stat-trades">–</div></div>
    <div class="card"><div class="label">Avg Win Rate</div><div class="value" id="stat-win">–</div></div>
    <div class="card"><div class="label">Open Positions</div><div class="value" id="stat-open">–</div></div>
    <div class="card"><div class="label">Worst Drawdown</div><div class="value down" id="stat-dd">–</div></div>
  </section>

  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>#</th>
          <th class="sortable" data-sort="algo" tabindex="0" role="button">Algo<span class="arrow">↕</span></th>
          <th class="config">Config</th>
          <th class="sortable num" data-sort="pnl" tabindex="0" role="button">Total P&amp;L<span class="arrow">↕</span></th>
          <th class="sortable num ret" data-sort="ret" tabindex="0" role="button">Return<span class="arrow">↕</span></th>
          <th class="sortable num" data-sort="trades" tabindex="0" role="button">Trades<span class="arrow">↕</span></th>
          <th class="sortable" data-sort="win" tabindex="0" role="button">Win Rate<span class="arrow">↕</span></th>
          <th class="sortable num" data-sort="dd" tabindex="0" role="button">Max DD<span class="arrow">↕</span></th>
          <th>Trend</th>
        </tr>
      </thead>
      <tbody id="rows"><tr><td colspan="9" class="empty">Loading leaderboard…</td></tr></tbody>
    </table>
  </div>

  <footer>
    <span>One row per algorithm (its best configuration). P&amp;L = realized + unrealized; drawdown and daily bars use realized exits.</span>
    <span id="foot-count"></span>
  </footer>
</main>

<script>
const API_URL = "__API_URL__";
const REFRESH_SECONDS = __REFRESH_SECONDS__;
const LIMIT = __LIMIT__;
const PER_ALGO = __PER_ALGO__;
const HIST_KEY = "nifty-lb-history-v1";
const SORT_KEY = "nifty-lb-sort-v1";
const MAX_POINTS = 240;

let history = loadHistory();
let countdown = REFRESH_SECONDS;
let state = {rows: [], engines: 0};
let sortPref = loadSortPref();
let sortKey = sortPref.key;
let sortDir = sortPref.dir;
let expanded = new Set();

function loadSortPref() {
  const allowed = ["algo", "pnl", "ret", "trades", "win", "dd"];
  try {
    const p = JSON.parse(localStorage.getItem(SORT_KEY) || "null");
    if (p && allowed.includes(p.key) && (p.dir === "asc" || p.dir === "desc")) return p;
  } catch (e) {}
  return {key: "pnl", dir: "desc"};
}
function saveSortPref() {
  try { localStorage.setItem(SORT_KEY, JSON.stringify({key: sortKey, dir: sortDir})); } catch (e) {}
}

function loadHistory() {
  try { return JSON.parse(localStorage.getItem(HIST_KEY) || "{}"); } catch (e) { return {}; }
}
function saveHistory() {
  try { localStorage.setItem(HIST_KEY, JSON.stringify(history)); } catch (e) {}
}
function num(v) { const n = Number(v); return Number.isFinite(n) ? n : 0; }
function money(v) {
  const n = num(v);
  if (n === 0) return "₹0";
  return (n < 0 ? "-" : "+") + "₹" + Math.abs(n).toLocaleString("en-IN", {maximumFractionDigits: 0});
}
function moneyShort(v) {
  const n = Math.abs(num(v));
  if (n >= 1e7) return "₹" + (n / 1e7).toFixed(1) + "Cr";
  if (n >= 1e5) return "₹" + (n / 1e5).toFixed(1) + "L";
  if (n >= 1e3) return "₹" + (n / 1e3).toFixed(1) + "k";
  return "₹" + Math.round(n);
}
function pct(v) { const n = num(v); return (n < 0 ? "" : "+") + n.toFixed(2) + "%"; }
function cls(v) { const n = num(v); return n > 0 ? "up" : n < 0 ? "down" : "flat"; }
function el(tag, clsName, text) {
  const e = document.createElement(tag);
  if (clsName) e.className = clsName;
  if (text !== undefined) e.textContent = text;
  return e;
}
function svgEl(tag, attrs) {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v);
  return e;
}
function svgText(x, y, text, attrs) {
  const t = svgEl("text", Object.assign({x, y, fill: "#8294b0", "font-size": "9"}, attrs || {}));
  t.textContent = text;
  return t;
}
function dateLabel(iso) {
  const parts = String(iso || "").split("-");
  if (parts.length !== 3) return iso;
  const months = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
  return `${Number(parts[2])} ${months[Number(parts[1]) - 1] || parts[1]}`;
}

function normalize(rows) {
  const picked = new Map();
  for (const r of rows || []) {
    const algoKey = PER_ALGO
      ? String(r.algo ?? "?")
      : [r.algo, r.execution_mode, r.sl_tp_preset, r.timeframe, r.strike_offset].join("__");
    const pnl = r.total_pnl !== undefined ? num(r.total_pnl) : num(r.realized_pnl) + num(r.unrealized_pnl);
    const prev = picked.get(algoKey);
    if (!prev || pnl > prev.pnl) {
      picked.set(algoKey, {
        key: r.history_key || r.strategy_key || algoKey,
        strategy: r.strategy_key || "",
        algo: r.algo || "?",
        mode: r.execution_mode || "?",
        sl: r.sl_tp_preset || "?",
        tf: r.timeframe || "?",
        dte: (r.dte_mode || "?").replace("_0DTE", "").replace("INCLUDE", "0DTE+").replace("NO", "no 0DTE"),
        strike: r.strike_offset || "?",
        pnl: pnl,
        ret: num(r.return_pct),
        trades: num(r.closed_trades ?? r.closed_trades_count),
        win: num(r.win_rate_pct),
        open: num(r.open_positions ?? r.open_positions_count),
        daily: Array.isArray(r.daily) ? r.daily : [],
        maxdd: num(r.max_drawdown),
        maxddPct: num(r.max_drawdown_pct),
      });
    }
  }
  return [...picked.values()].sort((a,b) => b.pnl - a.pnl || b.trades - a.trades || b.win - a.win)
    .slice(0, LIMIT)
    .map((r, i) => ({...r, rank: i + 1}));
}

const SORT_FIELDS = {
  algo: r => String(r.algo).toLowerCase(),
  pnl: r => r.pnl,
  ret: r => r.ret,
  trades: r => r.trades,
  win: r => r.win,
  dd: r => r.maxdd,
};

function sortedRows() {
  const rows = [...state.rows];
  const field = SORT_FIELDS[sortKey] || SORT_FIELDS.pnl;
  rows.sort((a, b) => {
    const av = field(a), bv = field(b);
    if (typeof av === "string") return sortDir === "asc" ? av.localeCompare(bv) : bv.localeCompare(av);
    if (av === bv) return b.pnl - a.pnl;
    return sortDir === "asc" ? av - bv : bv - av;
  });
  return rows;
}

function updateHeaders() {
  document.querySelectorAll("th[data-sort]").forEach(th => {
    const active = th.dataset.sort === sortKey;
    th.classList.toggle("sorted", active);
    th.setAttribute("aria-sort", active ? (sortDir === "asc" ? "ascending" : "descending") : "none");
    const arrow = th.querySelector(".arrow");
    if (arrow) arrow.textContent = active ? (sortDir === "asc" ? "↑" : "↓") : "↕";
  });
}

function sparkline(key) {
  const pts = (history[key] || []).slice(-40);
  const svg = svgEl("svg", {class: "spark", viewBox: "0 0 110 30", preserveAspectRatio: "none"});
  if (pts.length < 2) {
    svg.appendChild(svgEl("line", {x1: 2, x2: 108, y1: 15, y2: 15, stroke: "#334155", "stroke-dasharray": "4 4"}));
    return svg;
  }
  const vals = pts.map(p => num(p[1]));
  const min = Math.min(...vals), max = Math.max(...vals), span = (max - min) || 1;
  const coords = vals.map((v, i) => {
    const x = 2 + (i / (vals.length - 1)) * 106;
    const y = 27 - ((v - min) / span) * 24;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  svg.appendChild(svgEl("polyline", {
    points: coords.join(" "), fill: "none", "stroke-width": "1.6", "stroke-linejoin": "round",
    stroke: vals[vals.length - 1] >= vals[0] ? "#22c55e" : "#f87171",
  }));
  return svg;
}

function buildChart(r) {
  const days = r.daily || [];
  if (!days.length) {
    return el("div", "chart-empty", "No realized trades yet — the chart appears after the first closed trade.");
  }
  const W = 1000, H = 256, L = 58, R = 16;
  const TOP = 12, CUM_BOTTOM = 134, BAR_TOP = 160, BAR_BOTTOM = 220;
  const svg = svgEl("svg", {viewBox: `0 0 ${W} ${H}`, class: "chart-svg", preserveAspectRatio: "none"});
  const n = days.length;
  const x = i => n === 1 ? L + (W - L - R) / 2 : L + (i / (n - 1)) * (W - L - R);

  const cums = days.map(d => num(d.cum));
  const lo = Math.min(0, ...cums), hi = Math.max(0, ...cums);
  const span = (hi - lo) || 1;
  const cy = v => CUM_BOTTOM - ((v - lo) / span) * (CUM_BOTTOM - TOP);
  const zeroY = cy(0);

  // deepest peak-to-trough interval for the shaded drawdown band
  let peak = 0, peakIdx = -1, maxDD = 0, ddStart = -1, ddEnd = -1, curPeakIdx = -1;
  days.forEach((d, i) => {
    const v = num(d.cum);
    if (v >= peak) { peak = v; curPeakIdx = i; }
    const dd = peak - v;
    if (dd > maxDD) { maxDD = dd; ddStart = curPeakIdx; ddEnd = i; }
  });
  if (maxDD > 0 && ddEnd > 0) {
    const x1 = ddStart < 0 ? L : x(ddStart);
    const x2 = x(ddEnd);
    const peakValue = ddStart < 0 ? 0 : num(days[ddStart].cum);
    const troughValue = num(days[ddEnd].cum);
    const y1 = cy(peakValue), y2 = cy(troughValue);
    const band = svgEl("rect", {
      x: x1, y: Math.min(y1, y2), width: Math.max(1, x2 - x1), height: Math.max(2, Math.abs(y2 - y1)),
      fill: "rgba(248,113,113,0.16)", stroke: "rgba(248,113,113,0.35)", "stroke-width": "1",
    });
    band.appendChild(svgEl("title"));
    band.lastChild.textContent = `max drawdown ${money(-maxDD)}, peak ${money(peakValue)} -> trough ${money(troughValue)}`;
    svg.appendChild(band);
    svg.appendChild(svgEl("line", {
      x1: x1, x2: x2, y1: y1, y2: y1, stroke: "rgba(248,113,113,0.6)", "stroke-dasharray": "4 4",
    }));
  }

  // cumulative area + line
  const linePts = days.map((d, i) => `${x(i).toFixed(1)},${cy(num(d.cum)).toFixed(1)}`);
  svg.appendChild(svgEl("path", {
    d: `M ${x(0).toFixed(1)},${zeroY.toFixed(1)} L ${linePts.join(" L ")} L ${x(n - 1).toFixed(1)},${zeroY.toFixed(1)} Z`,
    fill: "rgba(56,189,248,0.10)",
  }));
  svg.appendChild(svgEl("line", {
    x1: L, x2: W - R, y1: zeroY, y2: zeroY, stroke: "#223252", "stroke-width": "1",
  }));
  svg.appendChild(svgEl("polyline", {
    points: linePts.join(" "), fill: "none", stroke: "#38bdf8", "stroke-width": "2",
    "stroke-linejoin": "round", "stroke-linecap": "round",
  }));
  days.forEach((d, i) => {
    const dot = svgEl("circle", {cx: x(i), cy: cy(num(d.cum)), r: 2.6, fill: "#38bdf8"});
    dot.appendChild(svgEl("title"));
    dot.lastChild.textContent = `${dateLabel(d.date)} · cumulative ${money(d.cum)}`;
    svg.appendChild(dot);
  });

  // axis labels (cumulative, keep the sign visible)
  const signedShort = v => (num(v) < 0 ? "-" : "") + moneyShort(v);
  svg.appendChild(svgText(4, cy(hi) + 3, signedShort(hi)));
  svg.appendChild(svgText(4, cy(lo) + 3, signedShort(lo)));

  // daily P&L bars
  const maxAbs = Math.max(1, ...days.map(d => Math.abs(num(d.pnl))));
  const barZero = (BAR_TOP + BAR_BOTTOM) / 2;
  const half = (BAR_BOTTOM - BAR_TOP) / 2 - 2;
  const gap = (W - L - R) / Math.max(n, 1);
  const barW = Math.min(34, Math.max(4, gap * 0.5));
  days.forEach((d, i) => {
    const v = num(d.pnl);
    const h = Math.max(1, (Math.abs(v) / maxAbs) * half);
    const rect = svgEl("rect", {
      x: (x(i) - barW / 2).toFixed(1),
      y: (v >= 0 ? barZero - h : barZero).toFixed(1),
      width: barW.toFixed(1), height: h.toFixed(1), rx: 2,
      fill: v >= 0 ? "#22c55e" : "#f87171", opacity: "0.85",
    });
    rect.appendChild(svgEl("title"));
    rect.lastChild.textContent = `${dateLabel(d.date)} · daily ${money(v)}`;
    svg.appendChild(rect);
  });
  svg.appendChild(svgEl("line", {x1: L, x2: W - R, y1: barZero, y2: barZero, stroke: "#223252"}));
  svg.appendChild(svgText(4, barZero - 4, "+" + moneyShort(maxAbs)));
  svg.appendChild(svgText(4, barZero + 11, "-" + moneyShort(maxAbs)));

  // x labels (thin them out when there are many days)
  const step = Math.max(1, Math.ceil(n / 12));
  days.forEach((d, i) => {
    if (i % step !== 0 && i !== n - 1) return;
    svg.appendChild(svgText(x(i), H - 10, dateLabel(d.date), {"text-anchor": "middle", "font-size": "9.5"}));
  });

  return svg;
}

function recordHistory(top) {
  const ts = Date.now();
  for (const r of top) {
    const arr = history[r.key] || (history[r.key] = []);
    arr.push([ts, r.pnl]);
    if (arr.length > MAX_POINTS) arr.splice(0, arr.length - MAX_POINTS);
  }
  saveHistory();
}

function render() {
  const tbody = document.getElementById("rows");
  const rows = sortedRows();
  tbody.innerHTML = "";
  updateHeaders();
  if (!rows.length) {
    const tr = el("tr");
    const td = el("td", "empty", "No strategies yet — waiting for trades.");
    td.colSpan = 9;
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }
  rows.forEach((r, viewIdx) => {
    const tr = el("tr");
    const isOpen = expanded.has(r.strategy || r.key);
    const isDefaultRank = sortKey === "pnl" && sortDir === "desc";
    const rank = el("td", "rank" + (isDefaultRank && viewIdx < 3 ? " r" + (viewIdx + 1) : ""), String(viewIdx + 1));
    tr.appendChild(rank);

    const algoTd = el("td", "algo");
    const algoLink = el("a");
    algoLink.href = "/trades?key=" + encodeURIComponent(r.strategy || "");
    algoLink.title = "View trades for " + r.algo;
    algoLink.appendChild(document.createTextNode(r.algo));
    algoLink.appendChild(el("span", "go", "↗"));
    algoTd.appendChild(algoLink);
    tr.appendChild(algoTd);

    const strat = el("td", "config");
    const tags = el("div", "tags");
    tags.appendChild(el("span", "tag", r.tf));
    tags.appendChild(el("span", "tag dte", r.dte));
    tags.appendChild(el("span", "tag", r.strike));
    tags.appendChild(el("span", "tag mode", r.mode.replace("HEDGED_OPTION_", "HEDGED ").replace("PLAIN_OPTION_", "PLAIN ")));
    tags.appendChild(el("span", "tag", r.sl));
    strat.appendChild(tags);
    tr.appendChild(strat);

    tr.appendChild(el("td", "num " + cls(r.pnl), money(r.pnl)));
    tr.appendChild(el("td", "num ret " + cls(r.ret), pct(r.ret)));

    const tradesTd = el("td", "num", String(r.trades));
    if (r.open) {
      const dot = el("span", "open-dot");
      dot.title = `${r.open} open position${r.open > 1 ? "s" : ""}`;
      tradesTd.appendChild(dot);
    }
    tr.appendChild(tradesTd);

    const winTd = el("td");
    const bar = el("span", "winbar");
    const fill = el("span"); fill.style.width = Math.max(0, Math.min(100, r.win)) + "%";
    bar.appendChild(fill);
    winTd.appendChild(bar);
    winTd.appendChild(document.createTextNode(r.win.toFixed(0) + "%"));
    tr.appendChild(winTd);

    const ddTd = el("td", "num " + (r.maxdd > 0 ? "down" : "flat"));
    ddTd.textContent = r.maxdd > 0 ? "-" + moneyShort(r.maxdd) : "–";
    if (r.maxdd > 0) ddTd.title = `Deepest peak-to-trough drawdown: ${money(-r.maxdd)} (${r.maxddPct.toFixed(2)}% of capital)`;
    tr.appendChild(ddTd);

    const trendTd = el("td", "trend");
    const trendBtn = el("button", "trendbtn");
    trendBtn.type = "button";
    trendBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");
    trendBtn.title = "Show daily P&L and drawdown";
    trendBtn.appendChild(sparkline(r.key));
    trendBtn.appendChild(el("span", "chev", "▾"));
    trendBtn.addEventListener("click", () => {
      const k = r.strategy || r.key;
      expanded.has(k) ? expanded.delete(k) : expanded.add(k);
      render();
    });
    trendTd.appendChild(trendBtn);
    tr.appendChild(trendTd);
    tbody.appendChild(tr);

    if (isOpen) {
      const chartTr = el("tr", "chart-row");
      const chartTd = el("td");
      chartTd.colSpan = 9;
      const box = el("div", "chart-box");
      const head = el("div", "chart-head");
      const title = el("div", "chart-title");
      title.appendChild(el("b", "", r.algo));
      title.appendChild(document.createTextNode(" · daily realized P&L and cumulative realized P&L"));
      if (r.maxdd > 0) {
        title.appendChild(document.createTextNode(" · max drawdown "));
        title.appendChild(el("span", "dd", "-" + moneyShort(r.maxdd)));
      }
      const legend = el("div", "chart-legend");
      const lg1 = el("span", "lg"); const sw1 = el("span", "sw"); sw1.style.background = "#38bdf8";
      lg1.appendChild(sw1); lg1.appendChild(document.createTextNode("cumulative realized P&L"));
      const lg2 = el("span", "lg"); const sw2 = el("span", "sw"); sw2.style.background = "#22c55e";
      lg2.appendChild(sw2); lg2.appendChild(document.createTextNode("daily gain"));
      const lg3 = el("span", "lg"); const sw3 = el("span", "sw"); sw3.style.background = "#f87171";
      lg3.appendChild(sw3); lg3.appendChild(document.createTextNode("daily loss / drawdown"));
      legend.append(lg1, lg2, lg3);
      head.append(title, legend);
      box.append(head, buildChart(r));
      chartTd.appendChild(box);
      chartTr.appendChild(chartTd);
      tbody.appendChild(chartTr);
    }
  });

  const ranked = state.rows;
  if (ranked.length) {
    document.getElementById("stat-top").textContent = money(ranked[0].pnl);
    document.getElementById("stat-top").className = "value " + cls(ranked[0].pnl);
    document.getElementById("stat-best").textContent = ranked[0].algo;
    document.getElementById("stat-trades").textContent = ranked.reduce((s,r) => s + r.trades, 0).toLocaleString("en-IN");
    const avgWin = ranked.reduce((s,r) => s + r.win, 0) / ranked.length;
    document.getElementById("stat-win").textContent = avgWin.toFixed(1) + "%";
    document.getElementById("stat-open").textContent = ranked.reduce((s,r) => s + r.open, 0).toLocaleString("en-IN");
    const worst = ranked.reduce((m,r) => Math.max(m, r.maxdd), 0);
    document.getElementById("stat-dd").textContent = worst > 0 ? "-" + moneyShort(worst) : "–";
  }
  document.getElementById("chip-engines").textContent = (state.engines || 0).toLocaleString("en-IN");
  document.getElementById("foot-count").textContent = state.engines ? `Scanned ${state.engines.toLocaleString("en-IN")} engines.` : "";
}

document.querySelectorAll("th[data-sort]").forEach(th => {
  const activate = () => {
    const key = th.dataset.sort;
    if (sortKey === key) sortDir = sortDir === "desc" ? "asc" : "desc";
    else { sortKey = key; sortDir = key === "algo" ? "asc" : "desc"; }
    saveSortPref();
    render();
  };
  th.addEventListener("click", activate);
  th.addEventListener("keydown", e => {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); activate(); }
  });
});

async function refresh() {
  const err = document.getElementById("err");
  try {
    const res = await fetch(API_URL, {cache: "no-store"});
    if (!res.ok) throw new Error("HTTP " + res.status);
    const data = await res.json();
    const rows = data.top || data.leaderboard || [];
    const top = normalize(rows);
    if (data.history) {
      for (const [k, pts] of Object.entries(data.history)) {
        if (Array.isArray(pts) && pts.length) history[k] = pts.slice(-MAX_POINTS);
      }
    }
    recordHistory(top);
    state.rows = top;
    state.engines = data.engines ?? (data.leaderboard ? data.leaderboard.length : 0);
    render();
    document.getElementById("chip-updated").textContent = new Date().toLocaleTimeString("en-IN", {timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: true}) + " IST";
    err.style.display = "none";
  } catch (e) {
    err.textContent = "Could not refresh leaderboard: " + e.message;
    err.style.display = "block";
  }
  countdown = REFRESH_SECONDS;
}

setInterval(() => {
  countdown -= 1;
  document.getElementById("chip-next").textContent = countdown > 0 ? countdown : 0;
  if (countdown <= 0) { if (!document.hidden) refresh(); else countdown = 5; }
}, 1000);

refresh();
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
</script>
</body>
</html>
"""
