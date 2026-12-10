import numpy as np
import pandas as pd
from .base import BaseAlgorithm


class WilliamsRAlgo(BaseAlgorithm):
    """
    Williams %R Momentum Reversal:
    BULLISH when %R crosses above -80 (exiting oversold).
    BEARISH when %R crosses below -20 (exiting overbought).
    """

    def __init__(self, period: int = 14, oversold: float = -80.0, overbought: float = -20.0):
        super().__init__()
        self.period = period
        self.oversold = oversold
        self.overbought = overbought
        self.name = f"WilliamsR_{period}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.period + 2:
            return "HOLD"

        df = self.data_buffer
        hh = df["high"].rolling(window=self.period).max()
        ll = df["low"].rolling(window=self.period).min()
        denom = (hh - ll).replace(0.0, np.nan)
        wr = -100.0 * (hh - df["close"]) / denom

        curr = wr.iloc[-1]
        prev = wr.iloc[-2]
        if pd.isna(curr) or pd.isna(prev):
            return "HOLD"

        if prev <= self.oversold and curr > self.oversold:
            return "BULLISH"
        if prev >= self.overbought and curr < self.overbought:
            return "BEARISH"
        return "HOLD"
