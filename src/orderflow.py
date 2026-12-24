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

    def __init__(self, footprint_step: float = 5.0) -> None:
        self.footprint_step = max(0.5, float(footprint_step))
        self._lock = threading.Lock()
        self._tokens: Dict[str, dict] = {}
        self._channels: Dict[str, Dict[str, float]] = {
            "default": {"delta": 0.0, "buy_qty": 0.0, "sell_qty": 0.0, "oi_delta": 0.0}
        }
        # Per-channel price-level footprint clusters: {channel: {price_bucket: [bid_vol, ask_vol]}}
        self._fp_clusters: Dict[str, Dict[float, list]] = {"default": {}}

    def register_channel(self, channel: str) -> None:
        """Register an independent bar-reset channel (e.g. '1m', '3m', '5m', '15m')."""
        with self._lock:
            self._channels.setdefault(
                channel, {"delta": 0.0, "buy_qty": 0.0, "sell_qty": 0.0, "oi_delta": 0.0}
            )
            self._fp_clusters.setdefault(channel, {})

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
        best_bid: float = 0.0,
        best_ask: float = 0.0,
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

            # Quote rule when bid/ask prices are available (SNAP_QUOTE), else Tick rule
            if best_bid > 0 and best_ask > 0:
                if ltp >= best_ask:
                    tick_dir = 1.0
                elif ltp <= best_bid:
                    tick_dir = -1.0
                else:
                    tick_dir = 1.0 if ltp > prev_ltp else (-1.0 if ltp < prev_ltp else 0.0)
            else:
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

            for ch_name, ch in self._channels.items():
                ch["delta"] += delta_step
                ch["buy_qty"] += b_qty
                ch["sell_qty"] += s_qty
                ch["oi_delta"] += oi_step
                if opt == "FUT" and qty > 0 and tick_dir != 0.0:
                    bucket = round(ltp / self.footprint_step) * self.footprint_step
                    fp = self._fp_clusters.setdefault(ch_name, {})
                    cell = fp.setdefault(bucket, [0.0, 0.0])
                    if tick_dir > 0:
                        cell[1] += qty  # ask_vol (buyer-initiated)
                    else:
                        cell[0] += qty  # bid_vol (seller-initiated)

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
            fp = self._fp_clusters.get(channel, {})
            fp_delta = 0.0
            fp_poc = 0.0
            fp_poc_vol = -1.0
            fp_imb_bull = 0
            fp_imb_bear = 0
            for price_lvl, (b_v, a_v) in fp.items():
                fp_delta += a_v - b_v
                tot = a_v + b_v
                if tot > fp_poc_vol:
                    fp_poc_vol = tot
                    fp_poc = float(price_lvl)
                if a_v > 0 and a_v >= 2.5 * max(1.0, b_v):
                    fp_imb_bull += 1
                if b_v > 0 and b_v >= 2.5 * max(1.0, a_v):
                    fp_imb_bear += 1

            snap = {
                "delta": float(ch["delta"]),
                "buy_qty": float(ch["buy_qty"]),
                "sell_qty": float(ch["sell_qty"]),
                "imbalance": float(imbalance),
                "oi_delta": float(ch["oi_delta"]),
                "fp_delta": float(fp_delta),
                "fp_poc": float(fp_poc),
                "fp_imb_bull": int(fp_imb_bull),
                "fp_imb_bear": int(fp_imb_bear),
            }
            ch["delta"] = 0.0
            ch["buy_qty"] = 0.0
            ch["sell_qty"] = 0.0
            ch["oi_delta"] = 0.0
            self._fp_clusters[channel] = {}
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

    fp_delta = (
        df["fp_delta"].astype(float)
        if "fp_delta" in df.columns
        else pd.Series(0.0, index=df.index)
    )
    fp_poc = (
        df["fp_poc"].astype(float)
        if "fp_poc" in df.columns
        else pd.Series(0.0, index=df.index)
    )
    fp_imb_bull = (
        df["fp_imb_bull"].astype(float)
        if "fp_imb_bull" in df.columns
        else pd.Series(0.0, index=df.index)
    )
    fp_imb_bear = (
        df["fp_imb_bear"].astype(float)
        if "fp_imb_bear" in df.columns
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
            "fp_delta": fp_delta,
            "fp_poc": fp_poc,
            "fp_imb_bull": fp_imb_bull,
            "fp_imb_bear": fp_imb_bear,
            "clv": clv,
            "eff_vol": eff_vol,
            "body_ratio": body / range_safe,
            "upper_wick_ratio": upper_wick / range_safe,
            "lower_wick_ratio": lower_wick / range_safe,
        },
        index=df.index,
    )
