import pandas as pd
from .base import BaseAlgorithm


class KeltnerBreakoutAlgo(BaseAlgorithm):
    def __init__(self, ema_period: int = 10, atr_period: int = 10, multiplier: float = 2.0):
        super().__init__()
        self.ema_period = ema_period
        self.atr_period = atr_period
        self.multiplier = multiplier
        self.name = f"Keltner_{ema_period}_{atr_period}_{multiplier}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < max(self.ema_period, self.atr_period) + 2:
            return "HOLD"

        df = self.data_buffer
        ema = df["close"].ewm(span=self.ema_period, adjust=False).mean()
        high, low, close = df["high"], df["low"], df["close"]
        tr = pd.concat(
            [high - low, (high - close.shift()).abs(), (low - close.shift()).abs()],
            axis=1,
        ).max(axis=1)
        atr = tr.ewm(span=self.atr_period, adjust=False).mean()

        upper = ema + self.multiplier * atr
        lower = ema - self.multiplier * atr

        if close.iloc[-2] <= upper.iloc[-2] and close.iloc[-1] > upper.iloc[-1]:
            return "BULLISH"
        if close.iloc[-2] >= lower.iloc[-2] and close.iloc[-1] < lower.iloc[-1]:
            return "BEARISH"
        return "HOLD"
