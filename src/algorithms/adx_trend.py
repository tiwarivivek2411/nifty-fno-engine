import numpy as np
import pandas as pd
from .base import BaseAlgorithm


class ADXTrendAlgo(BaseAlgorithm):
    """
    ADX + Directional Movement (+DI / -DI) trend-strength algorithm.
    Emits BULLISH when ADX > threshold and +DI crosses above -DI (or strong +DI > -DI),
    BEARISH when ADX > threshold and -DI crosses above +DI (or strong -DI > +DI).
    """

    def __init__(self, period: int = 14, adx_threshold: float = 20.0):
        super().__init__()
        self.period = period
        self.adx_threshold = adx_threshold
        self.name = f"ADX_{period}_{int(adx_threshold)}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.period * 2 + 2:
            return "HOLD"

        df = self.data_buffer
        high = df["high"]
        low = df["low"]
        close = df["close"]

        tr = pd.concat(
            [high - low, (high - close.shift()).abs(), (low - close.shift()).abs()],
            axis=1,
        ).max(axis=1)

        up_move = high - high.shift(1)
        down_move = low.shift(1) - low

        plus_dm = pd.Series(
            np.where((up_move > down_move) & (up_move > 0), up_move, 0.0),
            index=df.index,
        )
        minus_dm = pd.Series(
            np.where((down_move > up_move) & (down_move > 0), down_move, 0.0),
            index=df.index,
        )

        alpha = 1.0 / self.period
        atr = tr.ewm(alpha=alpha, adjust=False).mean().replace(0.0, np.nan)
        plus_di = 100.0 * (plus_dm.ewm(alpha=alpha, adjust=False).mean() / atr)
        minus_di = 100.0 * (minus_dm.ewm(alpha=alpha, adjust=False).mean() / atr)

        di_sum = (plus_di + minus_di).replace(0.0, np.nan)
        dx = 100.0 * (plus_di - minus_di).abs() / di_sum
        adx = dx.ewm(alpha=alpha, adjust=False).mean()

        curr_adx = adx.iloc[-1]
        curr_p, prev_p = plus_di.iloc[-1], plus_di.iloc[-2]
        curr_m, prev_m = minus_di.iloc[-1], minus_di.iloc[-2]

        if pd.isna(curr_adx) or pd.isna(curr_p) or pd.isna(curr_m):
            return "HOLD"

        if curr_adx > self.adx_threshold:
            if prev_p <= prev_m and curr_p > curr_m:
                return "BULLISH"
            if prev_m <= prev_p and curr_m > curr_p:
                return "BEARISH"
            # Also fire if ADX just crossed above threshold with clear DI lead
            prev_adx = adx.iloc[-2]
            if not pd.isna(prev_adx) and prev_adx <= self.adx_threshold:
                if curr_p > curr_m:
                    return "BULLISH"
                if curr_m > curr_p:
                    return "BEARISH"
        return "HOLD"
