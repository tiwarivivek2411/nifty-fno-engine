import os
from typing import Dict, List, Optional

import pandas as pd

from .strategy_factory import StrategyFactory


class NiftyFNOBacktester:
    """
    Replays historical NIFTY Spot OHLCV candles across selected algorithms,
    execution modes (PLAIN_OPTION_BUY, HEDGED_OPTION_BUY, HEDGED_OPTION_SELL),
    and 10x-20x SL/TP presets, writing full paper trade logs and comparison summary.
    """

    def __init__(self, config: dict):
        self.config = config

    def run_dataframe(
        self,
        df: pd.DataFrame,
        algo_names: Optional[List[str]] = None,
        execution_modes: Optional[List[str]] = None,
        sl_tp_presets: Optional[List[str]] = None,
        report_dir: str = "backtest_reports",
    ) -> pd.DataFrame:
        os.makedirs(report_dir, exist_ok=True)
        engines = StrategyFactory.generate_matrix(
            config=self.config,
            algo_names=algo_names,
            execution_modes=execution_modes,
            sl_tp_presets=sl_tp_presets,
            isolated_ledgers=True,
            ledger_root=os.path.join(report_dir, "trades"),
            reset_ledgers=True,
            restore_state=False,
            sync_every_bar=False,
        )

        rows = []
        for idx, row in df.iterrows():
            candle = {
                "timestamp": str(row["timestamp"]),
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row.get("volume", 0.0) or 0.0),
            }
            for eng in engines.values():
                eng.on_candle(candle)

        last_ts = str(df.iloc[-1]["timestamp"]) if not df.empty else None
        for key, eng in engines.items():
            eng.square_off_all(reason="BACKTEST_FINAL_SQUAREOFF", timestamp=last_ts)
            s = eng.get_summary()
            rows.append(
                {
                    "strategy_key": key,
                    "algo": s["algo"],
                    "execution_mode": s["execution_mode"],
                    "sl_tp_preset": s["sl_tp_preset"],
                    "starting_balance": s["starting_balance"],
                    "final_balance": s["account_value"],
                    "realized_pnl": s["realized_pnl"],
                    "total_charges": s["total_charges"],
                    "return_pct": s["return_pct"],
                    "closed_trades": s["closed_trades_count"],
                    "win_rate_pct": s["win_rate_pct"],
                }
            )

        summary_df = pd.DataFrame(rows)
        if not summary_df.empty:
            summary_df = summary_df.sort_values(by="realized_pnl", ascending=False).reset_index(drop=True)
            summary_df.to_csv(os.path.join(report_dir, "summary.csv"), index=False)
        return summary_df
