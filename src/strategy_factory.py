from typing import Dict, List, Optional

from .algorithms import ALGO_REGISTRY
from .engine import PaperTradingEngine
from .models import ExecutionMode
from .nifty_universe import NiftyUniverse
from .execution_modes import QuoteProvider
from .paper_ledger import PaperTradeLedger


class StrategyFactory:
    """
    Generates NIFTY F&O paper-trading engines across:
    - 10 Directional Algorithms
    - 3 Execution Modes (PLAIN_OPTION_BUY, HEDGED_OPTION_BUY, HEDGED_OPTION_SELL)
    - Multiple SL/TP Modes (10x-20x equity baseline + trailing/step/breakeven/ATR/signal-only)
    """

    @staticmethod
    def list_algorithms() -> List[str]:
        return list(ALGO_REGISTRY.keys())

    @staticmethod
    def list_execution_modes() -> List[str]:
        return [m.value for m in ExecutionMode]

    @staticmethod
    def list_sl_tp_presets(config: dict) -> List[str]:
        return list(config.get("risk_management", {}).get("sl_tp_presets", {}).keys())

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
    ) -> Dict[str, PaperTradingEngine]:
        algos = algo_names or list(ALGO_REGISTRY.keys())
        modes = execution_modes or [m.value for m in ExecutionMode]
        presets = sl_tp_presets or list(config.get("risk_management", {}).get("sl_tp_presets", {}).keys())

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

        for a in algos:
            for m in modes:
                for p in presets:
                    key = f"{a}__{m}__{p}"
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
                        strike_offset=strike_offset,
                    )
        return engines
