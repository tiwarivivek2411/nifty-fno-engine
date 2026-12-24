import os
from typing import Dict, List, Optional

import pandas as pd

from .algorithms import ALGO_REGISTRY
from .algorithms.base import BaseAlgorithm
from .data_feed import parse_timeframe, resample_ohlc_dataframe
from .execution_modes import QuoteProvider
from .nifty_universe import NIFTY_SPOT_TOKEN, NiftyUniverse
from .strategy_factory import StrategyFactory


class _NullLedger:
    """In-memory no-op ledger for fast multi-thousand-engine parameter sweeps."""

    def record_entry(self, *args, **kwargs) -> None:
        pass

    def record_exit(self, *args, **kwargs) -> None:
        pass

    def write_portfolio_state(self, *args, **kwargs) -> None:
        pass

    def read_trades_csv(self) -> List[dict]:
        return []

    def read_portfolio_state(self) -> Optional[dict]:
        return None


class _PrecomputedSignalAlgo(BaseAlgorithm):
    """Replays precomputed (bias, atr_pct) arrays so N-way grid sweeps compute indicators only once per (tf, algo)."""

    def __init__(self, name: str, biases: List[str], atr_pcts: List[float]):
        self.name = name
        self.biases = biases
        self.atr_pcts = atr_pcts
        self.idx = -1

    def on_data(self, candle: dict) -> None:
        self.idx += 1

    def generate_bias(self) -> str:
        if 0 <= self.idx < len(self.biases):
            return self.biases[self.idx]
        return "HOLD"

    def current_atr_pct(self) -> float:
        if 0 <= self.idx < len(self.atr_pcts):
            return self.atr_pcts[self.idx]
        return 0.0


class NiftyFNOBacktester:
    """
    Replays historical NIFTY Spot + real NIFTY NFO option OHLCV candles across selected
    algorithms, execution modes, 10x-20x SL/TP presets, and timeframes (1m, 3m, 5m, 15m, ...),
    without Black-Scholes fabrication.
    """

    def __init__(self, config: dict):
        self.config = config

    @staticmethod
    def build_quotes_by_timestamp(quotes_df: Optional[pd.DataFrame]) -> Dict[str, Dict[str, float]]:
        """Indexes a `timestamp,symbol,close` (or `ltp`) DataFrame into `{ts_str: {symbol: price}}`."""
        if quotes_df is None or quotes_df.empty:
            return {}
        price_col = "close" if "close" in quotes_df.columns else "ltp"
        out: Dict[str, Dict[str, float]] = {}
        for _, row in quotes_df.iterrows():
            ts_str = str(row["timestamp"])[:19].replace("T", " ")
            sym = str(row["symbol"]).strip().upper()
            px = float(row[price_col])
            if sym and px > 0:
                out.setdefault(ts_str, {})[sym] = px
                out.setdefault(ts_str[:16], {})[sym] = px
        return out

    def fetch_angel_option_candles(
        self,
        angel_client,
        universe: NiftyUniverse,
        spot_df: pd.DataFrame,
        from_date: str,
        to_date: str,
        interval: str = "ONE_MINUTE",
        strike_steps: int = 8,
        expiries_count: int = 2,
    ) -> QuoteProvider:
        """
        Fetches real historical NIFTY NFO option candles from Angel SmartAPI for active contracts
        covering the observed spot range across the nearest `expiries_count` expiries.
        Returns a populated `QuoteProvider`.
        """
        qp = QuoteProvider(angel_client=angel_client, candle_interval=interval, allow_ltp_fallback=False)
        if spot_df is None or spot_df.empty or not universe.contracts:
            return qp

        min_spot = float(spot_df["close"].min())
        max_spot = float(spot_df["close"].max())
        mid_spot = (min_spot + max_spot) / 2.0
        half_range_steps = max(strike_steps, int(round((max_spot - min_spot) / max(universe.strike_step, 1))) + 4)

        ref_dt = pd.to_datetime(spot_df["timestamp"].iloc[0]).to_pydatetime().replace(tzinfo=None)
        active_expiries = universe._active_expiries(ref_date=ref_dt)[:max(1, expiries_count)]
        contracts = []
        seen_tokens = set()
        for exp in active_expiries:
            for c in universe.get_option_chain_contracts(mid_spot, steps=half_range_steps, expiry=exp):
                if str(c.token) not in seen_tokens:
                    seen_tokens.add(str(c.token))
                    contracts.append(c)

        loaded_contracts = 0
        for c in contracts:
            if str(c.token).startswith("SYN_"):
                continue
            try:
                opt_df = angel_client.fetch_historical_data(
                    token=str(c.token),
                    interval=interval,
                    from_date=from_date,
                    to_date=to_date,
                    exchange="NFO",
                    tradingsymbol=c.symbol,
                )
                if opt_df is not None and not opt_df.empty:
                    qp.load_option_candles(c.symbol, str(c.token), opt_df)
                    loaded_contracts += 1
            except Exception:
                continue
        if loaded_contracts == 0:
            print(
                "Note: Angel API returned 0 historical NFO option candles for the requested dates "
                "(Angel SmartAPI generally only retains candles for active/unexpired NFO contracts). "
                "Use live Angel WebSocket / webhook data from 09:15 for real option quotes."
            )
        return qp

    def run_dataframe(
        self,
        df: pd.DataFrame,
        algo_names: Optional[List[str]] = None,
        execution_modes: Optional[List[str]] = None,
        sl_tp_presets: Optional[List[str]] = None,
        timeframes: Optional[List[str]] = None,
        dte_modes: Optional[List[str]] = None,
        strike_offsets: Optional[List[str]] = None,
        report_dir: str = "backtest_reports",
        universe: Optional[NiftyUniverse] = None,
        quote_provider: Optional[QuoteProvider] = None,
        angel_client=None,
        quotes_by_ts: Optional[Dict[str, Dict[str, float]]] = None,
        quotes_df: Optional[pd.DataFrame] = None,
        write_trade_files: bool = True,
        precompute_signals: bool = True,
    ) -> pd.DataFrame:
        os.makedirs(report_dir, exist_ok=True)
        tfs = [parse_timeframe(t)[0] for t in (timeframes or ["1m"])]

        qp = quote_provider or QuoteProvider(angel_client=angel_client, allow_ltp_fallback=False)
        if quote_provider is not None:
            qp.allow_ltp_fallback = False
        if quotes_df is not None and not quotes_df.empty:
            for _, row in quotes_df.iterrows():
                sym = str(row["symbol"]).strip().upper()
                if sym not in qp.historical_series:
                    sub = quotes_df[quotes_df["symbol"].str.upper() == sym]
                    qp.load_option_candles(sym, "", sub)

        ts_quotes = quotes_by_ts if quotes_by_ts is not None else self.build_quotes_by_timestamp(quotes_df)

        bt_cfg = dict(self.config)
        bt_acct = dict(bt_cfg.get("account", {}))
        bt_acct["share_algo_capital_pool"] = False
        bt_cfg["account"] = bt_acct

        engines = StrategyFactory.generate_matrix(
            config=bt_cfg,
            algo_names=algo_names,
            execution_modes=execution_modes,
            sl_tp_presets=sl_tp_presets,
            timeframes=tfs,
            dte_modes=dte_modes,
            strike_offsets=strike_offsets,
            universe=universe,
            quote_provider=qp,
            angel_client=angel_client,
            isolated_ledgers=write_trade_files,
            ledger_root=os.path.join(report_dir, "trades"),
            reset_ledgers=write_trade_files,
            restore_state=False,
            sync_every_bar=False,
            use_broker_margin=False,
        )
        if not write_trade_files:
            null_ledger = _NullLedger()
            for eng in engines.values():
                eng.ledger = null_ledger

        tf_dfs: Dict[str, pd.DataFrame] = {tf: resample_ohlc_dataframe(df, tf) for tf in tfs}
        engines_by_tf: Dict[str, List] = {}
        for eng in engines.values():
            engines_by_tf.setdefault(eng.timeframe, []).append(eng)

        src_ts = pd.to_datetime(df["timestamp"]).sort_values()

        for tf, tf_df in tf_dfs.items():
            tf_engines = engines_by_tf.get(tf, [])
            if not tf_engines or tf_df.empty:
                continue

            _, b_secs, _ = parse_timeframe(tf)
            close_ts_map: Dict[str, str] = {}
            if b_secs > 60 and not src_ts.empty:
                max_ts = (
                    pd.Series(src_ts.values, index=src_ts.values)
                    .resample(f"{b_secs}s", label="left", closed="left")
                    .max()
                    .dropna()
                )
                for b_start, b_end in max_ts.items():
                    k_start = str(b_start)[:19].replace("T", " ")
                    k_end = str(b_end)[:19].replace("T", " ")
                    close_ts_map[k_start] = k_end

            candles: List[dict] = []
            bar_quotes_list: List[Optional[Dict[str, float]]] = []
            for _, row in tf_df.iterrows():
                raw_ts = str(row["timestamp"])[:19].replace("T", " ")
                ts_str = close_ts_map.get(raw_ts, raw_ts)
                candles.append(
                    {
                        "timestamp": ts_str,
                        "open": float(row["open"]),
                        "high": float(row["high"]),
                        "low": float(row["low"]),
                        "close": float(row["close"]),
                        "volume": float(row.get("volume", 0.0) or 0.0),
                    }
                )
                bar_quotes_list.append(ts_quotes.get(ts_str) or ts_quotes.get(ts_str[:16]))

            if precompute_signals:
                sig_cache: Dict[str, tuple] = {}
                for eng in tf_engines:
                    aname = eng.algorithm.name
                    if aname not in sig_cache:
                        # Find matching registry key by class or fresh instance
                        cls = type(eng.algorithm)
                        fresh = cls()
                        biases: List[str] = []
                        atrs: List[float] = []
                        for c in candles:
                            fresh.on_data(c)
                            biases.append(fresh.generate_bias())
                            atrs.append(fresh.current_atr_pct())
                        sig_cache[aname] = (biases, atrs)
                    biases, atrs = sig_cache[aname]
                    eng.algorithm = _PrecomputedSignalAlgo(aname, biases, atrs)

            for candle, bar_quotes in zip(candles, bar_quotes_list):
                for eng in tf_engines:
                    eng.on_candle(candle, quotes=bar_quotes)

        last_ts = str(df.iloc[-1]["timestamp"])[:19].replace("T", " ") if not df.empty else None
        rows = []
        for key, eng in engines.items():
            eng.square_off_all(reason="BACKTEST_FINAL_SQUAREOFF", timestamp=last_ts)
            s = eng.get_summary()
            rows.append(
                {
                    "strategy_key": key,
                    "algo": s["algo"],
                    "execution_mode": s["execution_mode"],
                    "sl_tp_preset": s["sl_tp_preset"],
                    "timeframe": s.get("timeframe", "1m"),
                    "dte_mode": s.get("dte_mode", "INCLUDE_0DTE"),
                    "strike_offset": s.get("strike_offset", "ATM"),
                    "starting_balance": s["starting_balance"],
                    "final_balance": s["account_value"],
                    "realized_pnl": s["realized_pnl"],
                    "total_charges": s["total_charges"],
                    "return_pct": s["return_pct"],
                    "closed_trades": s["closed_trades_count"],
                    "win_rate_pct": s["win_rate_pct"],
                    "rejected_no_quote": len(eng.rejected_trades),
                }
            )

        summary_df = pd.DataFrame(rows)
        if not summary_df.empty:
            summary_df = summary_df.sort_values(by="realized_pnl", ascending=False).reset_index(drop=True)
            summary_df.to_csv(os.path.join(report_dir, "summary.csv"), index=False)
        return summary_df

    def run_from_angel_api(
        self,
        angel_client,
        universe: NiftyUniverse,
        from_date: str,
        to_date: str,
        timeframes: Optional[List[str]] = None,
        algo_names: Optional[List[str]] = None,
        execution_modes: Optional[List[str]] = None,
        sl_tp_presets: Optional[List[str]] = None,
        dte_modes: Optional[List[str]] = None,
        strike_offsets: Optional[List[str]] = None,
        report_dir: str = "backtest_reports",
    ) -> pd.DataFrame:
        tfs = [parse_timeframe(t)[0] for t in (timeframes or ["1m"])]
        _, _, base_angel_interval = parse_timeframe(tfs[0])
        # Fetch finest Angel interval available (min 1m) so coarser timeframes can resample cleanly
        finest_interval = "ONE_MINUTE" if len(tfs) > 1 else base_angel_interval
        spot_df = angel_client.fetch_historical_data(
            NIFTY_SPOT_TOKEN, finest_interval, from_date, to_date, exchange="NSE"
        )
        if spot_df.empty:
            return pd.DataFrame()
        qp = self.fetch_angel_option_candles(
            angel_client=angel_client,
            universe=universe,
            spot_df=spot_df,
            from_date=from_date,
            to_date=to_date,
            interval=finest_interval,
        )
        return self.run_dataframe(
            df=spot_df,
            algo_names=algo_names,
            execution_modes=execution_modes,
            sl_tp_presets=sl_tp_presets,
            timeframes=tfs,
            dte_modes=dte_modes,
            strike_offsets=strike_offsets,
            report_dir=report_dir,
            universe=universe,
            quote_provider=qp,
            angel_client=angel_client,
        )
