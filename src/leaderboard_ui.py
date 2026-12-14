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


def render_leaderboard_html(api_url: str, refresh_seconds: int = 60, limit: int = 20, title: str = "Live Algo Leaderboard") -> str:
    """Return the self-contained dashboard HTML.

    ``api_url`` may return either the raw ``{"leaderboard": [...]}`` payload or
    the sidecar ``{"top": [...], "history": {...}}`` payload.
    """
    return (
        _TEMPLATE.replace("__API_URL__", api_url)
        .replace("__REFRESH_SECONDS__", str(int(refresh_seconds)))
        .replace("__LIMIT__", str(int(limit)))
        .replace("__TITLE__", title)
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
  .cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin-bottom: 18px; }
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
  .spark { width: 96px; height: 28px; display: block; }
  .empty { padding: 40px; text-align: center; color: var(--muted); }
  footer { margin-top: 16px; color: var(--muted); font-size: 0.76rem; display: flex; gap: 16px; flex-wrap: wrap; }
  a { color: var(--accent); text-decoration: none; }
  .err { margin-bottom: 14px; padding: 10px 14px; border-radius: 10px; background: #3b1212; border: 1px solid #7f1d1d; color: #fecaca; font-size: 0.82rem; display: none; }
  @media (max-width: 1150px) { th.open, td.open { display: none; } }
  @media (max-width: 1060px) { th.ret, td.ret { display: none; } }
  @media (max-width: 720px) { header, main { padding-left: 14px; padding-right: 14px; } }
</style>
</head>
<body>
<header>
  <div>
    <span class="live"><span class="dot"></span> Live</span>
    <h1>__TITLE__</h1>
    <div class="sub">Top __LIMIT__ strategies by total P&amp;L &middot; click an algo for its trades &middot; auto-refreshes every __REFRESH_SECONDS__s</div>
  </div>
  <div class="chips">
    <span class="chip">Engines <b id="chip-engines">–</b></span>
    <span class="chip">Updated <b id="chip-updated">–</b></span>
    <span class="chip">Next refresh <b id="chip-next">–</b>s</span>
    <a class="chip" href="__API_URL__" target="_blank" rel="noopener">Raw JSON ↗</a>
  </div>
</header>
<main>
  <div class="err" id="err"></div>
  <section class="cards">
    <div class="card"><div class="label">Top P&amp;L</div><div class="value" id="stat-top">–</div></div>
    <div class="card"><div class="label">Best Algo</div><div class="value small" id="stat-best">–</div></div>
    <div class="card"><div class="label">Top-__LIMIT__ Trades</div><div class="value" id="stat-trades">–</div></div>
    <div class="card"><div class="label">Avg Win Rate</div><div class="value" id="stat-win">–</div></div>
    <div class="card"><div class="label">Open Positions</div><div class="value" id="stat-open">–</div></div>
  </section>

  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>#</th><th>Algo</th><th>Config</th>
          <th class="num">Total P&amp;L</th><th class="num ret">Return</th><th class="num">Trades</th>
          <th>Win Rate</th><th class="num open">Open</th><th>Trend</th>
        </tr>
      </thead>
      <tbody id="rows"><tr><td colspan="9" class="empty">Loading leaderboard…</td></tr></tbody>
    </table>
  </div>

  <footer>
    <span>One row per algorithm (its best configuration). P&amp;L = realized + unrealized.</span>
    <span id="foot-count"></span>
  </footer>
</main>

<script>
const API_URL = "__API_URL__";
const REFRESH_SECONDS = __REFRESH_SECONDS__;
const LIMIT = __LIMIT__;
const HIST_KEY = "nifty-lb-history-v1";
const MAX_POINTS = 240;


let history = loadHistory();
let countdown = REFRESH_SECONDS;

function loadHistory() {
  try { return JSON.parse(localStorage.getItem(HIST_KEY) || "{}"); } catch (e) { return {}; }
}
function saveHistory() {
  try { localStorage.setItem(HIST_KEY, JSON.stringify(history)); } catch (e) {}
}
function num(v) { const n = Number(v); return Number.isFinite(n) ? n : 0; }
function money(v) {
  const n = num(v);
  return (n < 0 ? "-" : "+") + "₹" + Math.abs(n).toLocaleString("en-IN", {maximumFractionDigits: 0});
}
function pct(v) { const n = num(v); return (n < 0 ? "" : "+") + n.toFixed(2) + "%"; }
function cls(v) { const n = num(v); return n > 0 ? "up" : n < 0 ? "down" : "flat"; }
function el(tag, clsName, text) {
  const e = document.createElement(tag);
  if (clsName) e.className = clsName;
  if (text !== undefined) e.textContent = text;
  return e;
}

function normalize(rows) {
  const picked = new Map();
  for (const r of rows || []) {
    // One row per algorithm: keep its best-performing configuration.
    const key = String(r.algo ?? "?");
    const pnl = r.total_pnl !== undefined ? num(r.total_pnl) : num(r.realized_pnl) + num(r.unrealized_pnl);
    const prev = picked.get(key);
    if (!prev || pnl > prev.pnl) {
      picked.set(key, {
        key: r.history_key || r.strategy_key || key,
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
      });
    }
  }
  return [...picked.values()].sort((a,b) => b.pnl - a.pnl || b.trades - a.trades || b.win - a.win)
    .slice(0, LIMIT)
    .map((r, i) => ({...r, rank: i + 1}));
}

function sparkline(key) {
  const pts = (history[key] || []).slice(-40);
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "spark");
  svg.setAttribute("viewBox", "0 0 110 30");
  svg.setAttribute("preserveAspectRatio", "none");
  if (pts.length < 2) {
    const line = document.createElementNS(svg.namespaceURI, "line");
    line.setAttribute("x1","2"); line.setAttribute("x2","108");
    line.setAttribute("y1","15"); line.setAttribute("y2","15");
    line.setAttribute("stroke","#334155"); line.setAttribute("stroke-dasharray","4 4");
    svg.appendChild(line);
    return svg;
  }
  const vals = pts.map(p => num(p[1]));
  const min = Math.min(...vals), max = Math.max(...vals), span = (max - min) || 1;
  const coords = vals.map((v, i) => {
    const x = 2 + (i / (vals.length - 1)) * 106;
    const y = 27 - ((v - min) / span) * 24;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const poly = document.createElementNS(svg.namespaceURI, "polyline");
  poly.setAttribute("points", coords.join(" "));
  poly.setAttribute("fill", "none");
  poly.setAttribute("stroke", vals[vals.length-1] >= vals[0] ? "#22c55e" : "#f87171");
  poly.setAttribute("stroke-width", "1.6");
  poly.setAttribute("stroke-linejoin", "round");
  svg.appendChild(poly);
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

function render(top, meta) {
  const tbody = document.getElementById("rows");
  tbody.innerHTML = "";
  if (!top.length) {
    const tr = el("tr");
    const td = el("td", "empty", "No strategies yet — waiting for trades.");
    td.colSpan = 9;
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }
  for (const r of top) {
    const tr = el("tr");
    const rank = el("td", "rank" + (r.rank <= 3 ? " r" + r.rank : ""), String(r.rank));
    tr.appendChild(rank);
    const algoTd = el("td", "algo");
    const algoLink = el("a");
    algoLink.href = "/trades?key=" + encodeURIComponent(r.strategy || "");
    algoLink.title = "View trades for " + r.algo;
    algoLink.appendChild(document.createTextNode(r.algo));
    algoLink.appendChild(el("span", "go", "↗"));
    algoTd.appendChild(algoLink);
    tr.appendChild(algoTd);

    const strat = el("td");
    const tags = el("div", "tags");
    tags.appendChild(el("span", "tag", r.tf));
    tags.appendChild(el("span", "tag dte", r.dte));
    tags.appendChild(el("span", "tag", r.strike));
    tags.appendChild(el("span", "tag mode", r.mode.replace("HEDGED_OPTION_", "HEDGED ").replace("PLAIN_OPTION_", "PLAIN ")));
    tags.appendChild(el("span", "tag", r.sl));
    strat.appendChild(tags);
    tr.appendChild(strat);

    const pnl = el("td", "num " + cls(r.pnl), money(r.pnl)); tr.appendChild(pnl);
    const ret = el("td", "num ret " + cls(r.ret), pct(r.ret)); tr.appendChild(ret);
    tr.appendChild(el("td", "num", String(r.trades)));

    const winTd = el("td");
    const bar = el("span", "winbar");
    const fill = el("span"); fill.style.width = Math.max(0, Math.min(100, r.win)) + "%";
    bar.appendChild(fill);
    winTd.appendChild(bar);
    winTd.appendChild(document.createTextNode(r.win.toFixed(0) + "%"));
    tr.appendChild(winTd);

    tr.appendChild(el("td", "num open", r.open ? String(r.open) : "–"));

    const sparkTd = el("td", "trend");
    sparkTd.appendChild(sparkline(r.key));
    tr.appendChild(sparkTd);
    tbody.appendChild(tr);
  }

  document.getElementById("stat-top").textContent = money(top[0].pnl);
  document.getElementById("stat-top").className = "value " + cls(top[0].pnl);
  document.getElementById("stat-best").textContent = top[0].algo;
  document.getElementById("stat-trades").textContent = top.reduce((s,r) => s + r.trades, 0).toLocaleString("en-IN");
  const avgWin = top.reduce((s,r) => s + r.win, 0) / top.length;
  document.getElementById("stat-win").textContent = avgWin.toFixed(1) + "%";
  document.getElementById("stat-open").textContent = top.reduce((s,r) => s + r.open, 0).toLocaleString("en-IN");
  document.getElementById("chip-engines").textContent = (meta.engines || 0).toLocaleString("en-IN");
  document.getElementById("foot-count").textContent = meta.engines ? `Scanned ${meta.engines.toLocaleString("en-IN")} engines.` : "";
}

async function refresh() {
  const err = document.getElementById("err");
  try {
    const res = await fetch(API_URL, {cache: "no-store"});
    if (!res.ok) throw new Error("HTTP " + res.status);
    const data = await res.json();
    const rows = data.top || data.leaderboard || [];
    const top = normalize(rows);
    // prefer server-provided history when present
    if (data.history) {
      for (const [k, pts] of Object.entries(data.history)) {
        if (Array.isArray(pts) && pts.length) history[k] = pts.slice(-MAX_POINTS);
      }
    }
    recordHistory(top);
    const engines = data.engines ?? (data.leaderboard ? data.leaderboard.length : 0);
    render(top, {engines});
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
