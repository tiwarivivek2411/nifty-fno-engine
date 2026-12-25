"""Self-contained trades page that matches the live leaderboard styling."""
from __future__ import annotations


def render_trades_html(api_url: str, key: str, back_url: str = "/leaderboard/top", refresh_seconds: int = 30) -> str:
    """Return the dashboard-consistent trades page for one strategy key."""
    return (
        _TEMPLATE.replace("__API_URL__", api_url)
        .replace("__KEY__", key)
        .replace("__BACK_URL__", back_url)
        .replace("__REFRESH_SECONDS__", str(int(refresh_seconds)))
    )


_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Trades — NIFTY F&amp;O</title>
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
    padding: 24px 28px 18px; display: flex; flex-wrap: wrap; gap: 16px;
    align-items: flex-end; justify-content: space-between;
    border-bottom: 1px solid var(--line);
    background: linear-gradient(180deg, rgba(56,189,248,0.06), transparent);
  }
  .back { display: inline-flex; align-items: center; gap: 6px; color: var(--accent); text-decoration: none;
          font-size: 0.8rem; margin-bottom: 10px; }
  .back:hover { text-decoration: underline; }
  h1 { margin: 0; font-size: 1.4rem; letter-spacing: 0.2px; }
  .sub { color: var(--muted); font-size: 0.85rem; margin-top: 6px; }
  .chips { display: flex; flex-wrap: wrap; gap: 8px; }
  .chip { background: var(--panel); border: 1px solid var(--line); color: var(--muted);
          padding: 7px 11px; border-radius: 999px; font-size: 0.76rem; text-decoration: none; }
  .chip b { color: var(--text); font-weight: 600; }
  .live { display: inline-flex; align-items: center; gap: 8px; font-size: 0.75rem; color: var(--accent);
          text-transform: uppercase; letter-spacing: 0.12em; font-weight: 700; }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--accent); }
  main { padding: 20px 28px 40px; }
  .cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; margin-bottom: 18px; }
  .card { background: linear-gradient(180deg, var(--panel-2), var(--panel)); border: 1px solid var(--line);
          border-radius: 14px; padding: 14px 16px; }
  .card .label { color: var(--muted); font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.08em; }
  .card .value { font-size: 1.3rem; font-weight: 700; margin-top: 6px; font-variant-numeric: tabular-nums; }
  .up { color: var(--green); } .down { color: var(--red); } .flat { color: var(--muted); }
  .toolbar { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 12px; }
  .filter { background: var(--panel); border: 1px solid var(--line); color: var(--muted);
            padding: 6px 12px; border-radius: 999px; font-size: 0.76rem; cursor: pointer; }
  .filter.active { color: #04101f; background: var(--accent); border-color: var(--accent); font-weight: 700; }
  .note { color: var(--muted); font-size: 0.76rem; }
  .table-wrap { background: var(--panel); border: 1px solid var(--line); border-radius: 16px; overflow: auto; }
  table { width: 100%; border-collapse: collapse; font-size: 0.84rem; min-width: 900px; }
  thead th { position: sticky; top: 0; background: #0b1324; color: var(--muted); font-weight: 600;
             text-align: left; padding: 11px 10px; border-bottom: 1px solid var(--line); font-size: 0.72rem;
             text-transform: uppercase; letter-spacing: 0.07em; white-space: nowrap; z-index: 2; }
  tbody td { padding: 10px 10px; border-bottom: 1px solid rgba(30,42,68,0.55); vertical-align: middle; white-space: nowrap; }
  tbody tr:hover { background: rgba(56,189,248,0.045); }
  tbody tr:last-child td { border-bottom: none; }
  .idx { color: var(--muted); font-variant-numeric: tabular-nums; }
  .pos { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.76rem; color: #93a7c4; }
  .sym { white-space: normal; max-width: 260px; }
  .num { font-variant-numeric: tabular-nums; text-align: right; }
  th.num, td.num { text-align: right; }
  .bias-bull { color: var(--green); } .bias-bear { color: var(--red); }
  .badge { display: inline-block; font-size: 0.66rem; font-weight: 700; letter-spacing: 0.06em;
           padding: 2px 7px; border-radius: 6px; text-transform: uppercase; }
  .badge.closed { background: #10261a; color: #86efac; border: 1px solid #1f5133; }
  .badge.open { background: #101d33; color: #93c5fd; border: 1px solid #1e3a5f; }
  .reason { display: block; color: var(--muted); font-size: 0.7rem; margin-top: 3px; max-width: 210px;
            white-space: normal; }
  .empty { padding: 40px; text-align: center; color: var(--muted); }
  footer { margin-top: 16px; color: var(--muted); font-size: 0.76rem; display: flex; gap: 16px; flex-wrap: wrap; }
  a { color: var(--accent); text-decoration: none; }
  .err { margin-bottom: 14px; padding: 10px 14px; border-radius: 10px; background: #3b1212;
         border: 1px solid #7f1d1d; color: #fecaca; font-size: 0.82rem; display: none; }
  @media (max-width: 1000px) { th.lots, td.lots { display: none; } }
  @media (max-width: 860px) { th.bias, td.bias { display: none; } }
  @media (max-width: 720px) { header, main { padding-left: 14px; padding-right: 14px; } }
</style>
</head>
<body>
<header>
  <div>
    <a class="back" href="__BACK_URL__">← Leaderboard</a>
    <span class="live"><span class="dot"></span> Live</span>
    <h1 id="title">Trades</h1>
    <div class="sub" id="sub">Loading…</div>
  </div>
  <div class="chips">
    <span class="chip">Updated <b id="chip-updated">–</b></span>
    <span class="chip">Next refresh <b id="chip-next">–</b>s</span>
    <a class="chip" href="__API_URL__" target="_blank" rel="noopener">Raw JSON ↗</a>
  </div>
</header>
<main>
  <div class="err" id="err"></div>
  <section class="cards">
    <div class="card"><div class="label">Realized P&amp;L</div><div class="value" id="stat-pnl">–</div></div>
    <div class="card"><div class="label">Return</div><div class="value" id="stat-ret">–</div></div>
    <div class="card"><div class="label">Closed Trades</div><div class="value" id="stat-closed">–</div></div>
    <div class="card"><div class="label">Win Rate</div><div class="value" id="stat-win">–</div></div>
    <div class="card"><div class="label">Charges</div><div class="value" id="stat-charges">–</div></div>
    <div class="card"><div class="label">Open</div><div class="value" id="stat-open">–</div></div>
  </section>

  <div class="toolbar">
    <button class="filter active" data-filter="all">All</button>
    <button class="filter" data-filter="CLOSED">Closed</button>
    <button class="filter" data-filter="OPEN">Open</button>
    <span class="note" id="note"></span>
  </div>

  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>#</th><th>Time</th><th>Position</th><th class="bias">Bias</th>
          <th>Symbol</th><th class="num lots">Lots</th>
          <th class="num">Entry</th><th class="num">Exit</th>
          <th class="num">P&amp;L</th><th class="num">P&amp;L %</th><th class="num">Avail Bal</th><th>Status</th>
        </tr>
      </thead>
      <tbody id="rows"><tr><td colspan="12" class="empty">Loading trades…</td></tr></tbody>
    </table>
  </div>

  <footer>
    <span>One row per position (legs folded together). P&amp;L is net of charges.</span>
    <span id="foot"></span>
  </footer>
</main>

<script>
const API_URL = "__API_URL__";
const KEY = "__KEY__";
const REFRESH_SECONDS = __REFRESH_SECONDS__;
let countdown = REFRESH_SECONDS;
let filter = "all";
let data = null;

const MONTHS = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];

function num(v) { const n = Number(v); return Number.isFinite(n) ? n : 0; }
function money(v) {
  const n = num(v);
  return (n < 0 ? "-" : n > 0 ? "+" : "") + "₹" + Math.abs(n).toLocaleString("en-IN", {maximumFractionDigits: 0});
}
function pct(v) { const n = num(v); return (n < 0 ? "" : n > 0 ? "+" : "") + n.toFixed(2) + "%"; }
function cls(v) { const n = num(v); return n > 0 ? "up" : n < 0 ? "down" : "flat"; }
function price(v) { return v === null || v === undefined ? "–" : num(v).toLocaleString("en-IN", {minimumFractionDigits: 2, maximumFractionDigits: 2}); }
function fmtTs(s) {
  if (!s) return "–";
  const [d, t] = String(s).split(" ");
  const [y, m, day] = (d || "").split("-");
  if (!m) return s;
  return `${day} ${MONTHS[Number(m) - 1] || m} ${(t || "").slice(0, 5)}`;
}
function el(tag, clsName, text) {
  const e = document.createElement(tag);
  if (clsName) e.className = clsName;
  if (text !== undefined) e.textContent = text;
  return e;
}

function render() {
  if (!data) return;
  const s = data.summary || {};
  document.getElementById("title").textContent = "Trades — " + (data.algo || KEY);
  const mode = (data.execution_mode || "")
    .replace("HEDGED_OPTION_", "HEDGED ").replace("PLAIN_OPTION_", "PLAIN ");
  const dte = (data.dte_mode || "")
    .replace("_0DTE", "").replace("INCLUDE", "0DTE+").replace("NO", "no 0DTE");
  const cfg = [data.timeframe, dte, data.strike_offset, mode, data.sl_tp_preset]
    .filter(Boolean).join(" · ");
  document.getElementById("sub").textContent = cfg ? cfg + " · live paper ledger" : "live paper ledger";

  const pnlEl = document.getElementById("stat-pnl");
  pnlEl.textContent = money(s.realized_pnl);
  pnlEl.className = "value " + cls(s.realized_pnl);
  const retEl = document.getElementById("stat-ret");
  retEl.textContent = pct(s.return_pct);
  retEl.className = "value " + cls(s.return_pct);
  document.getElementById("stat-closed").textContent = num(s.closed_trades).toLocaleString("en-IN");
  document.getElementById("stat-win").textContent = num(s.win_rate_pct).toFixed(1) + "%";
  document.getElementById("stat-charges").textContent = "₹" + Math.abs(num(s.charges)).toLocaleString("en-IN", {maximumFractionDigits: 0});
  document.getElementById("stat-open").textContent = num(s.open_positions).toLocaleString("en-IN");

  const all = data.trades || [];
  const shown = all.filter(t => filter === "all" || t.status === filter);
  const tbody = document.getElementById("rows");
  tbody.innerHTML = "";
  if (!shown.length) {
    const tr = el("tr");
    const td = el("td", "empty", filter === "all" ? "No trades yet for this strategy." : "No " + filter.toLowerCase() + " trades.");
    td.colSpan = 11;
    tr.appendChild(td);
    tbody.appendChild(tr);
  }
  shown.forEach((t, i) => {
    const tr = el("tr");
    tr.appendChild(el("td", "idx", String(i + 1)));
    tr.appendChild(el("td", "", fmtTs(t.exit_time || t.entry_time)));

    const pos = el("td");
    pos.appendChild(el("span", "pos", t.position_id || ""));
    pos.title = `entry ${t.entry_time || "?"} · exit ${t.exit_time || "open"}` + (t.duration_min != null ? ` · ${t.duration_min} min` : "");
    tr.appendChild(pos);

    const bias = el("td", "bias");
    bias.appendChild(el("span", t.bias === "BULLISH" ? "bias-bull" : t.bias === "BEARISH" ? "bias-bear" : "", t.bias || "–"));
    tr.appendChild(bias);

    tr.appendChild(el("td", "sym", (t.symbols || []).join(" + ") || "–"));

    const lots = el("td", "num lots");
    lots.textContent = t.lots ? `${t.lots}×` : "–";
    if (t.legs > 1) lots.title = `${t.legs} legs · qty ${t.qty}`;
    tr.appendChild(lots);

    tr.appendChild(el("td", "num", price(t.entry_price)));
    tr.appendChild(el("td", "num", t.exit_price === null || t.exit_price === undefined ? "–" : price(t.exit_price)));

    tr.appendChild(el("td", "num " + cls(t.net_pnl), t.status === "CLOSED" ? money(t.net_pnl) : "–"));
    tr.appendChild(el("td", "num " + cls(t.net_pnl), t.status === "CLOSED" ? pct(t.net_pnl_pct) : "–"));
    const balText = t.balance_after === null || t.balance_after === undefined
      ? "–"
      : "₹" + Number(t.balance_after).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    tr.appendChild(el("td", "num", balText));

    const status = el("td");
    status.appendChild(el("span", "badge " + (t.status === "OPEN" ? "open" : "closed"), t.status));
    if (t.reason) status.appendChild(el("span", "reason", t.reason.replaceAll("_", " ").toLowerCase()));
    tr.appendChild(status);
    tbody.appendChild(tr);
  });

  document.getElementById("note").textContent =
    `${shown.length} of ${all.length} trades` + (data.truncated ? ` (showing latest ${all.length} of ${data.total_trades})` : "");
  document.getElementById("foot").textContent = "Key: " + KEY;
}

async function refresh() {
  const err = document.getElementById("err");
  try {
    const res = await fetch(API_URL, {cache: "no-store"});
    if (!res.ok) throw new Error("HTTP " + res.status);
    data = await res.json();
    render();
    document.getElementById("chip-updated").textContent = new Date().toLocaleTimeString("en-IN", {timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: true}) + " IST";
    err.style.display = "none";
  } catch (e) {
    err.textContent = "Could not load trades: " + e.message;
    err.style.display = "block";
  }
  countdown = REFRESH_SECONDS;
}

document.querySelectorAll(".filter").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".filter").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    filter = btn.dataset.filter;
    render();
  });
});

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
