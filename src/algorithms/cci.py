import numpy as np
import pandas as pd
from .base import BaseAlgorithm


class CCIMomentumAlgo(BaseAlgorithm):
    """
    Commodity Channel Index (CCI) Momentum Breakout:
    BULLISH when CCI crosses above +threshold (default +100).
    BEARISH when CCI crosses below -threshold (default -100).
    """

    def __init__(self, period: int = 20, threshold: float = 100.0):
        super().__init__()
        self.period = period
        self.threshold = threshold
        self.name = f"CCI_{period}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.period + 2:
            return "HOLD"

        df = self.data_buffer
        tp = (df["high"] + df["low"] + df["close"]) / 3.0
        sma_tp = tp.rolling(window=self.period).mean()
        mad = tp.rolling(window=self.period).apply(
            lambda x: np.mean(np.abs(x - np.mean(x))), raw=True
        )
        denom = (0.015 * mad).replace(0.0, np.nan)
        cci = (tp - sma_tp) / denom

        curr = cci.iloc[-1]
        prev = cci.iloc[-2]
        if pd.isna(curr) or pd.isna(prev):
            return "HOLD"

        if prev <= self.threshold and curr > self.threshold:
            return "BULLISH"
        if prev >= -self.threshold and curr < -self.threshold:
            return "BEARISH"
        return "HOLD"
