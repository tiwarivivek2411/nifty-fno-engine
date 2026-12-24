"""Orderflow telemetry tracker and bar-level orderflow feature helpers."""

import threading
from typing import Dict, Optional

import numpy as np
import pandas as pd


class OrderflowTracker:
    """
    Aggregates real-time NFO option & futures orderflow telemetry from Angel One
    SmartWebSocketV2 QUOTE/SNAP_QUOTE packets into a directional NIFTY spot bias.

    - CE aggressive buying / positive book imbalance contributes bullish (+1) flow.
    - PE aggressive buying / positive book imbalance contributes bearish (-1) flow.
    - CE OI buildup caps upside (-1); PE OI buildup supports downside (+1).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tokens: Dict[str, dict] = {}
        self._channels: Dict[str, Dict[str, float]] = {
            "default": {"delta": 0.0, "buy_qty": 0.0, "sell_qty": 0.0, "oi_delta": 0.0}
        }

    def register_channel(self, channel: str) -> None:
        """Register an independent bar-reset channel (e.g. '1m', '3m', '5m', '15m')."""
        with self._lock:
            self._channels.setdefault(
                channel, {"delta": 0.0, "buy_qty": 0.0, "sell_qty": 0.0, "oi_delta": 0.0}
            )

    def on_tick(
        self,
        token: str,
        option_type: Optional[str],
        ltp: float,
        last_traded_qty: float = 0.0,
        cum_volume: float = 0.0,
        buy_qty: float = 0.0,
        sell_qty: float = 0.0,
        open_interest: float = 0.0,
    ) -> None:
        """Update per-token state and accumulate directional orderflow for the active bar."""
        if ltp <= 0:
            return
        # CE flow maps positively (+1) to spot direction; PE flow maps negatively (-1).
        opt = (option_type or "").upper()
        sign = 1.0 if opt == "CE" else (-1.0 if opt == "PE" else 1.0)

        with self._lock:
            prev = self._tokens.get(token)
            if prev is None:
                self._tokens[token] = {
                    "ltp": ltp,
                    "cum_vol": cum_volume,
                    "oi": open_interest,
                    "buy_qty": buy_qty,
                    "sell_qty": sell_qty,
                    "sign": sign,
                }
                return

            prev_ltp = prev["ltp"]
            vol_step = max(0.0, cum_volume - prev["cum_vol"]) if cum_volume >= prev["cum_vol"] else 0.0
            qty = last_traded_qty if last_traded_qty > 0 else vol_step

            # Tick rule: price uptick => buyer-initiated, downtick => seller-initiated
            tick_dir = 1.0 if ltp > prev_ltp else (-1.0 if ltp < prev_ltp else 0.0)
            if tick_dir == 0.0 and (buy_qty + sell_qty) > 0:
                tick_dir = 1.0 if buy_qty >= sell_qty else -1.0

            delta_step = sign * tick_dir * qty
            if sign > 0:
                b_qty = max(0.0, buy_qty)
                s_qty = max(0.0, sell_qty)
            else:
                b_qty = max(0.0, sell_qty)
                s_qty = max(0.0, buy_qty)

            oi_step = 0.0
            if open_interest > 0 and prev["oi"] > 0:
                raw_oi_step = open_interest - prev["oi"]
                # Rising PE OI = put writing (bullish); rising CE OI = call writing (bearish)
                oi_sign = -1.0 if opt == "CE" else (1.0 if opt == "PE" else 1.0)
                oi_step = oi_sign * raw_oi_step

            for ch in self._channels.values():
                ch["delta"] += delta_step
                ch["buy_qty"] += b_qty
                ch["sell_qty"] += s_qty
                ch["oi_delta"] += oi_step

            prev["ltp"] = ltp
            if cum_volume > 0:
                prev["cum_vol"] = cum_volume
            if open_interest > 0:
                prev["oi"] = open_interest
            prev["buy_qty"] = buy_qty
            prev["sell_qty"] = sell_qty

    def snapshot_and_reset(self, channel: str = "default") -> Dict[str, float]:
        """Return accumulated orderflow metrics for `channel` and reset that channel's counters."""
        with self._lock:
            ch = self._channels.setdefault(
                channel, {"delta": 0.0, "buy_qty": 0.0, "sell_qty": 0.0, "oi_delta": 0.0}
            )
            total_book = ch["buy_qty"] + ch["sell_qty"]
            imbalance = (
                (ch["buy_qty"] - ch["sell_qty"]) / total_book
                if total_book > 0
                else 0.0
            )
            snap = {
                "delta": float(ch["delta"]),
                "buy_qty": float(ch["buy_qty"]),
                "sell_qty": float(ch["sell_qty"]),
                "imbalance": float(imbalance),
                "oi_delta": float(ch["oi_delta"]),
            }
            ch["delta"] = 0.0
            ch["buy_qty"] = 0.0
            ch["sell_qty"] = 0.0
            ch["oi_delta"] = 0.0
            return snap


def compute_candle_orderflow(df: pd.DataFrame) -> pd.DataFrame:
    """
    Compute vectorized bar-level orderflow metrics from a candle buffer.

    Uses live `delta`, `buy_qty`, `sell_qty`, `imbalance`, `oi_delta` when present
    and non-zero; otherwise falls back cleanly to intrabar CLV-weighted delta
    and wick absorption so orderflow algorithms work in both live and OHLC backtests.
    """
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    open_ = df["open"].astype(float)
    close = df["close"].astype(float)
    vol = df["volume"].astype(float) if "volume" in df.columns else pd.Series(0.0, index=df.index)

    rng = (high - low).replace(0.0, np.nan)
    clv = (((close - low) - (high - close)) / rng).fillna(0.0).clip(-1.0, 1.0)
    eff_vol = vol.where(vol > 0.0, (high - low).clip(lower=0.01))

    raw_delta = (
        df["delta"].astype(float)
        if "delta" in df.columns
        else pd.Series(0.0, index=df.index)
    )
    has_live_delta = (raw_delta.abs() > 0).any()
    bar_delta = raw_delta if has_live_delta else (clv * eff_vol)

    raw_imb = (
        df["imbalance"].astype(float)
        if "imbalance" in df.columns
        else pd.Series(0.0, index=df.index)
    )
    has_live_imb = (raw_imb.abs() > 0).any()
    imbalance = raw_imb if has_live_imb else clv

    oi_delta = (
        df["oi_delta"].astype(float)
        if "oi_delta" in df.columns
        else pd.Series(0.0, index=df.index)
    )

    body = close - open_
    upper_wick = high - pd.concat([open_, close], axis=1).max(axis=1)
    lower_wick = pd.concat([open_, close], axis=1).min(axis=1) - low
    range_safe = (high - low).clip(lower=1e-6)

    return pd.DataFrame(
        {
            "bar_delta": bar_delta,
            "cvd": bar_delta.cumsum(),
            "imbalance": imbalance,
            "oi_delta": oi_delta,
            "clv": clv,
            "eff_vol": eff_vol,
            "body_ratio": body / range_safe,
            "upper_wick_ratio": upper_wick / range_safe,
            "lower_wick_ratio": lower_wick / range_safe,
        },
        index=df.index,
    )
