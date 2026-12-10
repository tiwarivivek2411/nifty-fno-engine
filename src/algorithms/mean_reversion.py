import numpy as np
import pandas as pd
from .base import BaseAlgorithm


class MeanReversionAlgo(BaseAlgorithm):
    """
    Fast RSI Mean Reversion:
    BULLISH when fast RSI(5) dips into oversold (< 30) and turns up or is oversold.
    BEARISH when fast RSI(5) spikes into overbought (> 70).
    """

    def __init__(self, rsi_period: int = 5, rsi_lower: float = 30.0, rsi_upper: float = 70.0):
        super().__init__()
        self.rsi_period = rsi_period
        self.rsi_lower = rsi_lower
        self.rsi_upper = rsi_upper
        self.name = f"MeanRev_RSI{rsi_period}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.rsi_period + 2:
            return "HOLD"

        close = self.data_buffer["close"]
        delta = close.diff()
        gain = delta.clip(lower=0.0).rolling(window=self.rsi_period).mean()
        loss = (-delta.clip(upper=0.0)).rolling(window=self.rsi_period).mean()

        curr_gain = gain.iloc[-1]
        curr_loss = loss.iloc[-1]
        if pd.isna(curr_gain) or pd.isna(curr_loss):
            return "HOLD"
        if curr_loss == 0.0 and curr_gain == 0.0:
            return "HOLD"

        rs = curr_gain / (curr_loss if curr_loss > 0 else np.nan)
        rsi = 100.0 if curr_loss == 0.0 else 100.0 - (100.0 / (1.0 + rs))

        if rsi < self.rsi_lower:
            return "BULLISH"
        if rsi > self.rsi_upper:
            return "BEARISH"
        return "HOLD"
