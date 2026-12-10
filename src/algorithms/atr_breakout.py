import pandas as pd
from .base import BaseAlgorithm


class ATRBreakoutAlgo(BaseAlgorithm):
    """
    ATR Volatility Expansion Breakout:
    Detects strong directional bar expansion relative to ATR and breaks of previous bar high/low.
    """

    def __init__(self, atr_period: int = 14, multiplier: float = 0.9):
        super().__init__()
        self.atr_period = atr_period
        self.multiplier = multiplier
        self.name = f"ATRBreakout_{atr_period}_{multiplier}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.atr_period + 2:
            return "HOLD"

        df = self.data_buffer
        high = df["high"]
        low = df["low"]
        close = df["close"]

        tr = pd.concat(
            [high - low, (high - close.shift()).abs(), (low - close.shift()).abs()],
            axis=1,
        ).max(axis=1)
        atr = tr.ewm(span=self.atr_period, adjust=False).mean()
        curr_atr = float(atr.iloc[-1])
        if curr_atr <= 0 or pd.isna(curr_atr):
            return "HOLD"

        curr_close = float(close.iloc[-1])
        prev_close = float(close.iloc[-2])
        curr_open = float(df["open"].iloc[-1])
        prev_high = float(high.iloc[-2])
        prev_low = float(low.iloc[-2])

        move = max(abs(curr_close - curr_open), abs(curr_close - prev_close))
        is_expansion = move > (self.multiplier * curr_atr)

        if is_expansion and curr_close > prev_high:
            return "BULLISH"
        if is_expansion and curr_close < prev_low:
            return "BEARISH"
        return "HOLD"
