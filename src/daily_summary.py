"""Daily per-algorithm performance & condition diagnosis report generator."""

import json
import os
from collections import defaultdict
from datetime import date
from typing import Dict, List, Optional

from .orderflow_alerts import ORDERFLOW_ALGO_KEYS


def _safe_float(val, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _load_matrix_states(matrix_dir: str) -> List[dict]:
    rows: List[dict] = []
    if not os.path.isdir(matrix_dir):
        return rows
    for entry in os.scandir(matrix_dir):
        if not entry.name.endswith("_state.json"):
            continue
        try:
            with open(entry.path, encoding="utf-8") as f:
                st = json.load(f)
        except Exception:
            continue
        realized = _safe_float(st.get("realized_pnl"))
        unrealized = _safe_float(st.get("unrealized_pnl"))
        total_pnl = realized + unrealized
        starting = _safe_float(st.get("starting_balance"), 1_000_000.0) or 1_000_000.0
        key = entry.name[: -len("_state.json")]
        rows.append(
            {
                "strategy_key": key,
                "algo_key": key.split("__", 1)[0],
                "algo": st.get("algo") or key.split("__", 1)[0],
                "execution_mode": st.get("execution_mode", "?"),
                "sl_tp_preset": st.get("sl_tp_preset", "?"),
                "timeframe": st.get("timeframe", "?"),
                "strike_offset": st.get("strike_offset", "ATM"),
                "dte_mode": st.get("dte_mode", "INCLUDE_0DTE"),
                "starting_balance": starting,
                "total_pnl": round(total_pnl, 2),
                "return_pct": round((total_pnl / starting) * 100.0, 2),
                "closed_trades": int(st.get("closed_trades_count") or 0),
                "win_rate_pct": _safe_float(st.get("win_rate_pct")),
            }
        )
    return rows


def _diagnose_algo(items: List[dict]) -> str:
    """Explain under which market/config conditions an algorithm performed well or poorly."""
    if not items:
        return "No trades recorded."

    by_tf: Dict[str, List[float]] = defaultdict(list)
    by_exec: Dict[str, List[float]] = defaultdict(list)
    by_strike: Dict[str, List[float]] = defaultdict(list)
    by_sltp: Dict[str, List[float]] = defaultdict(list)
    for r in items:
        by_tf[r["timeframe"]].append(r["return_pct"])
        by_exec[r["execution_mode"]].append(r["return_pct"])
        by_strike[r["strike_offset"]].append(r["return_pct"])
        by_sltp[r["sl_tp_preset"]].append(r["return_pct"])

    best_tf = max(by_tf.items(), key=lambda kv: sum(kv[1]) / len(kv[1]))[0]
    worst_tf = min(by_tf.items(), key=lambda kv: sum(kv[1]) / len(kv[1]))[0]
    best_exec = max(by_exec.items(), key=lambda kv: sum(kv[1]) / len(kv[1]))[0]
    best_strike = max(by_strike.items(), key=lambda kv: sum(kv[1]) / len(kv[1]))[0]
    best_sltp = max(by_sltp.items(), key=lambda kv: sum(kv[1]) / len(kv[1]))[0]

    avg_ret = sum(r["return_pct"] for r in items) / len(items)
    traded = [r for r in items if r["closed_trades"] > 0]
    avg_wr = (sum(r["win_rate_pct"] for r in traded) / len(traded)) if traded else 0.0

    parts = []
    if avg_ret > 2.0 and avg_wr >= 55.0:
        parts.append(f"Strong edge today (avg {avg_ret:+.2f}%, WR {avg_wr:.1f}%)")
    elif avg_ret > 0:
        parts.append(f"Modest positive edge (avg {avg_ret:+.2f}%, WR {avg_wr:.1f}%)")
    elif avg_wr < 40.0 and traded:
        parts.append(f"Hurt by choppy/whipsaw bars (avg {avg_ret:+.2f}%, low WR {avg_wr:.1f}%)")
    else:
        parts.append(f"Underperformed (avg {avg_ret:+.2f}%, WR {avg_wr:.1f}%)")

    parts.append(
        f"Best on {best_tf} {best_strike} {best_exec} ({best_sltp}); weakest on {worst_tf}."
    )
    return " ".join(parts)


def generate_daily_algo_summary(
    matrix_dir: str = "data/paper_trades/matrix",
    report_dir: str = "data/reports",
    report_date: Optional[str] = None,
) -> dict:
    """
    Summarize per-algorithm performance, condition diagnosis, and recommended
    complementary algorithm combinations, saving Markdown and JSON reports.
    """
    day_str = report_date or date.today().isoformat()
    rows = _load_matrix_states(matrix_dir)
    by_algo: Dict[str, List[dict]] = defaultdict(list)
    for r in rows:
        by_algo[r["algo_key"]].append(r)

    algo_summaries: List[dict] = []
    for algo_key, items in by_algo.items():
        best = max(items, key=lambda x: (x["return_pct"], x["win_rate_pct"]))
        worst = min(items, key=lambda x: x["return_pct"])
        avg_ret = round(sum(x["return_pct"] for x in items) / len(items), 2)
        traded = [x for x in items if x["closed_trades"] > 0]
        avg_wr = round(sum(x["win_rate_pct"] for x in traded) / len(traded), 2) if traded else 0.0
        algo_summaries.append(
            {
                "algo_key": algo_key,
                "algo": best["algo"],
                "is_orderflow": algo_key in ORDERFLOW_ALGO_KEYS,
                "variants": len(items),
                "avg_return_pct": avg_ret,
                "best_return_pct": best["return_pct"],
                "best_pnl": best["total_pnl"],
                "best_config": f"{best['timeframe']} {best['strike_offset']} {best['execution_mode']} {best['sl_tp_preset']}",
                "worst_return_pct": worst["return_pct"],
                "avg_win_rate_pct": avg_wr,
                "best_trades": best["closed_trades"],
                "diagnosis": _diagnose_algo(items),
            }
        )

    algo_summaries.sort(key=lambda x: (x["best_return_pct"], x["avg_return_pct"]), reverse=True)

    # Recommend complementary pairs: Top Price-Action + Top Orderflow
    price_algos = [a for a in algo_summaries if not a["is_orderflow"]]
    of_algos = [a for a in algo_summaries if a["is_orderflow"]]
    combos = []
    if price_algos and of_algos:
        p1, o1 = price_algos[0], of_algos[0]
        combos.append(
            {
                "pair": f"{p1['algo_key']} + {o1['algo_key']}",
                "reason": (
                    f"Pairs top price-action ({p1['best_return_pct']:+.2f}% on {p1['best_config']}) "
                    f"with top orderflow ({o1['best_return_pct']:+.2f}% on {o1['best_config']}) "
                    "to filter false breakouts without volume/delta confirmation."
                ),
            }
        )
    if len(price_algos) >= 2:
        p1, p2 = price_algos[0], price_algos[1]
        combos.append(
            {
                "pair": f"{p1['algo_key']} + {p2['algo_key']}",
                "reason": (
                    f"Dual-signal trend/momentum confirmation ({p1['best_return_pct']:+.2f}% & "
                    f"{p2['best_return_pct']:+.2f}%)."
                ),
            }
        )

    summary = {
        "date": day_str,
        "total_variants": len(rows),
        "total_algos": len(algo_summaries),
        "algos": algo_summaries,
        "recommended_combos": combos,
    }

    os.makedirs(report_dir, exist_ok=True)
    json_path = os.path.join(report_dir, f"daily_summary_{day_str}.json")
    md_path = os.path.join(report_dir, f"daily_summary_{day_str}.md")
    with open(json_path, "w", encoding="utf-8") as jf:
        json.dump(summary, jf, indent=2)

    md_lines = [
        f"# NIFTY F&O Daily Algo Summary — {day_str}",
        "",
        f"Analyzed **{len(rows)}** strategy variants across **{len(algo_summaries)}** algorithms.",
        "",
        "| Rank | Algo | Type | Best Ret % | Avg Ret % | Avg WR % | Best Config | Diagnosis |",
        "|---:|---|---|---:|---:|---:|---|---|",
    ]
    for idx, a in enumerate(algo_summaries, 1):
        typ = "Orderflow" if a["is_orderflow"] else "Price-Action"
        md_lines.append(
            f"| {idx} | `{a['algo_key']}` | {typ} | {a['best_return_pct']:+.2f}% | "
            f"{a['avg_return_pct']:+.2f}% | {a['avg_win_rate_pct']:.1f}% | `{a['best_config']}` | {a['diagnosis']} |"
        )
    if combos:
        md_lines.extend(["", "## Recommended Algo Combinations", ""])
        for c in combos:
            md_lines.append(f"- **`{c['pair']}`**: {c['reason']}")
    with open(md_path, "w", encoding="utf-8") as mf:
        mf.write("\n".join(md_lines) + "\n")

    summary["md_path"] = md_path
    summary["json_path"] = json_path
    return summary


def format_telegram_digest(summary: dict, top_n: int = 5) -> str:
    lines = [f"📊 Daily Algo Summary ({summary.get('date')}) — {summary.get('total_algos', 0)} algos"]
    for idx, a in enumerate((summary.get("algos") or [])[:top_n], 1):
        lines.append(
            f"{idx}. {a['algo_key']}: {a['best_return_pct']:+.2f}% ({a['best_config']}) | {a['diagnosis']}"
        )
    for c in summary.get("recommended_combos") or []:
        lines.append(f"🔗 Combo: {c['pair']}")
    return "\n".join(lines)
