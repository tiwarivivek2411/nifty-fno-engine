import re
from typing import Dict, List, Optional

from .algorithms import ALGO_REGISTRY
from .data_feed import DEFAULT_MULTI_TIMEFRAMES, parse_timeframe
from .engine import PaperTradingEngine
from .models import DTEMode, ExecutionMode
from .nifty_universe import NiftyUniverse
from .execution_modes import QuoteProvider
from .paper_ledger import PaperTradeLedger
from .risk_manager import AlgoCapitalPool


class StrategyFactory:
    """
    Generates NIFTY F&O paper-trading engines across:
    - 20 Directional Algorithms
    - 3 Execution Modes (PLAIN_OPTION_BUY, HEDGED_OPTION_BUY, HEDGED_OPTION_SELL)
    - Multiple SL/TP Modes (10x-20x equity baseline + trailing/step/breakeven/ATR/signal-only)
    - 2 DTE Modes (INCLUDE_0DTE, NO_0DTE)
    """

    @staticmethod
    def list_algorithms() -> List[str]:
        return list(ALGO_REGISTRY.keys())

    @staticmethod
    def list_execution_modes() -> List[str]:
        return [m.value for m in ExecutionMode]

    @staticmethod
    def list_dte_modes() -> List[str]:
        return [m.value for m in DTEMode]

    @staticmethod
    def list_strike_offsets() -> List[str]:
        return ["ATM", "OTM", "ITM"]

    @staticmethod
    def parse_strike_offset_list(spec: Optional[str]) -> List[str]:
        raw = (spec or "ATM").strip().lower()
        if raw in ("all", "both"):
            return ["ATM", "OTM", "ITM"]
        out: List[str] = []
        for part in raw.split(","):
            p = part.strip().upper()
            if not p:
                continue
            if p not in {"ATM", "OTM", "ITM"} and not re.match(r"^(ITM|OTM)\d+$", p):
                raise ValueError(
                    f"Invalid strike offset {p!r}. Expected ATM, OTM, ITM, ITM1/OTM1..., or 'all'."
                )
            if p not in out:
                out.append(p)
        return out or ["ATM"]

    @staticmethod
    def parse_dte_mode_list(spec: Optional[str]) -> List[str]:
        raw = (spec or DTEMode.INCLUDE_0DTE.value).strip().lower()
        if raw in ("all", "both"):
            return [DTEMode.INCLUDE_0DTE.value, DTEMode.NO_0DTE.value]
        if raw == "all_expiries":
            return [m.value for m in DTEMode]
        alias_map = {
            "include_0dte": DTEMode.INCLUDE_0DTE.value,
            "0dte": DTEMode.INCLUDE_0DTE.value,
            "with_0dte": DTEMode.INCLUDE_0DTE.value,
            "no_0dte": DTEMode.NO_0DTE.value,
            "exclude_0dte": DTEMode.NO_0DTE.value,
            "non_0dte": DTEMode.NO_0DTE.value,
            "next_week": DTEMode.NEXT_WEEK.value,
            "monthly": DTEMode.MONTHLY_ONLY.value,
            "monthly_only": DTEMode.MONTHLY_ONLY.value,
        }
        out: List[str] = []
        for part in raw.split(","):
            p = part.strip().lower()
            if not p:
                continue
            val = alias_map.get(p) or DTEMode(p.upper()).value
            if val not in out:
                out.append(val)
        return out or [DTEMode.INCLUDE_0DTE.value]

    @staticmethod
    def list_sl_tp_presets(config: dict) -> List[str]:
        return list(config.get("risk_management", {}).get("sl_tp_presets", {}).keys())

    @staticmethod
    def list_timeframes() -> List[str]:
        return list(DEFAULT_MULTI_TIMEFRAMES)

    @staticmethod
    def build_engine(
        algo_name: str,
        execution_mode: str,
        sl_tp_preset: str,
        config: dict,
        universe: Optional[NiftyUniverse] = None,
        quote_provider: Optional[QuoteProvider] = None,
        ledger: Optional[PaperTradeLedger] = None,
        angel_client=None,
        strike_offset: str = "ATM",
        auto_square_off: bool = True,
        restore_state: bool = True,
        sync_every_bar: bool = True,
        timeframe: str = "1m",
        dte_mode: str = DTEMode.INCLUDE_0DTE.value,
        use_broker_margin: bool = True,
        capital_pool: Optional[AlgoCapitalPool] = None,
        algo_key: Optional[str] = None,
    ) -> PaperTradingEngine:
        if algo_name not in ALGO_REGISTRY:
            raise ValueError(f"Unknown algorithm {algo_name!r}. Available: {sorted(ALGO_REGISTRY.keys())}")
        algo = ALGO_REGISTRY[algo_name]()
        mode = ExecutionMode(execution_mode)
        return PaperTradingEngine(
            algorithm=algo,
            execution_mode=mode,
            sl_tp_preset=sl_tp_preset,
            config=config,
            universe=universe,
            quote_provider=quote_provider,
            ledger=ledger,
            angel_client=angel_client,
            strike_offset=strike_offset,
            auto_square_off=auto_square_off,
            restore_state=restore_state,
            sync_every_bar=sync_every_bar,
            timeframe=timeframe,
            dte_mode=dte_mode,
            use_broker_margin=use_broker_margin,
            capital_pool=capital_pool,
            algo_key=algo_key or algo_name,
        )

    @staticmethod
    def generate_matrix(
        config: dict,
        algo_names: Optional[List[str]] = None,
        execution_modes: Optional[List[str]] = None,
        sl_tp_presets: Optional[List[str]] = None,
        universe: Optional[NiftyUniverse] = None,
        quote_provider: Optional[QuoteProvider] = None,
        angel_client=None,
        isolated_ledgers: bool = True,
        ledger_root: str = "data/paper_trades/matrix",
        reset_ledgers: bool = False,
        strike_offset: str = "ATM",
        restore_state: bool = True,
        sync_every_bar: bool = True,
        timeframes: Optional[List[str]] = None,
        dte_modes: Optional[List[str]] = None,
        strike_offsets: Optional[List[str]] = None,
        use_broker_margin: bool = True,
    ) -> Dict[str, PaperTradingEngine]:
        algos = algo_names or list(ALGO_REGISTRY.keys())
        modes = execution_modes or [m.value for m in ExecutionMode]
        presets = sl_tp_presets or list(config.get("risk_management", {}).get("sl_tp_presets", {}).keys())
        tfs = [parse_timeframe(t)[0] for t in (timeframes or ["1m"])]
        dtes = [DTEMode(str(d).upper()).value for d in (dte_modes or [DTEMode.INCLUDE_0DTE.value])]
        offsets = [str(o).strip().upper() for o in (strike_offsets or [strike_offset or "ATM"])]
        multi_tf = len(tfs) > 1
        multi_dte = len(dtes) > 1
        multi_offset = len(offsets) > 1

        engines: Dict[str, PaperTradingEngine] = {}
        shared_qp = quote_provider or QuoteProvider(
            angel_client=angel_client,
            default_iv=float(config.get("nifty", {}).get("default_iv", 0.14)),
            risk_free_rate=float(config.get("nifty", {}).get("risk_free_rate", 0.065)),
        )
        shared_universe = universe or NiftyUniverse(
            lot_size=int(config.get("nifty", {}).get("lot_size", 75)),
            strike_step=int(config.get("nifty", {}).get("strike_step", 50)),
            expiry_weekday=int(config.get("nifty", {}).get("expiry_weekday", 3)),
        )
        starting_bal = float(config.get("account", {}).get("starting_balance", 1_000_000.0))
        ledger_root = str(config.get("account", {}).get("ledger_root") or ledger_root)
        share_pool = bool(config.get("account", {}).get("share_algo_capital_pool", True))
        global_pool = bool(config.get("account", {}).get("global_capital_pool", False))
        capital_pool = AlgoCapitalPool(starting_bal) if share_pool else None

        for off in offsets:
            for dte in dtes:
                for tf in tfs:
                    for a in algos:
                        for m in modes:
                            for p in presets:
                                parts = [a, m, p]
                                if multi_tf:
                                    parts.append(tf)
                                if multi_dte or dte == DTEMode.NO_0DTE.value:
                                    parts.append(dte)
                                if multi_offset or off != "ATM":
                                    parts.append(off)
                                key = "__".join(parts)
                                ledger = None
                                if isolated_ledgers:
                                    ledger = PaperTradeLedger(
                                        starting_balance=starting_bal,
                                        csv_path=f"{ledger_root}/{key}.csv",
                                        jsonl_path=f"{ledger_root}/{key}.jsonl",
                                        state_path=f"{ledger_root}/{key}_state.json",
                                        reset_on_init=reset_ledgers,
                                    )
                                engines[key] = StrategyFactory.build_engine(
                                    algo_name=a,
                                    execution_mode=m,
                                    sl_tp_preset=p,
                                    config=config,
                                    universe=shared_universe,
                                    quote_provider=shared_qp,
                                    ledger=ledger,
                                    angel_client=angel_client,
                                    strike_offset=off,
                                    restore_state=restore_state and not reset_ledgers,
                                    sync_every_bar=sync_every_bar,
                                    timeframe=tf,
                                    dte_mode=dte,
                                    use_broker_margin=use_broker_margin,
                                    capital_pool=capital_pool,
                                    algo_key="__GLOBAL__" if global_pool else a,
                                )
        return engines

    @staticmethod
    def build_leaderboard(engines: Dict[str, PaperTradingEngine]) -> List[dict]:
        """Ranks engines by total P&L (realized + unrealized) to identify the best algo/mode/SL-TP/timeframe."""
        rows = []
        for key, eng in engines.items():
            s = eng.get_summary()
            total_pnl = round(s["realized_pnl"] + s["unrealized_pnl"], 2)
            rows.append(
                {
                    "strategy_key": key,
                    "algo": s["algo"],
                    "execution_mode": s["execution_mode"],
                    "sl_tp_preset": s["sl_tp_preset"],
                    "timeframe": s.get("timeframe", "1m"),
                    "dte_mode": s.get("dte_mode", DTEMode.INCLUDE_0DTE.value),
                    "strike_offset": s.get("strike_offset", "ATM"),
                    "starting_balance": s["starting_balance"],
                    "account_value": s["account_value"],
                    "realized_pnl": s["realized_pnl"],
                    "unrealized_pnl": s["unrealized_pnl"],
                    "total_pnl": total_pnl,
                    "return_pct": round((total_pnl / s["starting_balance"]) * 100.0, 2),
                    "total_charges": s["total_charges"],
                    "closed_trades": s["closed_trades_count"],
                    "open_positions": s["open_positions_count"],
                    "win_rate_pct": s["win_rate_pct"],
                }
            )
        rows.sort(key=lambda r: (r["total_pnl"], r["win_rate_pct"]), reverse=True)
        for rank, row in enumerate(rows, start=1):
            row["rank"] = rank
        return rows
