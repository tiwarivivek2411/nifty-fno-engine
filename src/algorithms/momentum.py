import numpy as np
import pandas as pd
from .base import BaseAlgorithm


class MomentumAlgo(BaseAlgorithm):
    """
    RSI + MACD Confluence Momentum Algorithm:
    BULLISH when RSI > rsi_bull (55) and MACD crosses above signal line.
    BEARISH when RSI < rsi_bear (45) and MACD crosses below signal line.
    """

    def __init__(
        self,
        rsi_period: int = 14,
        rsi_bull: float = 55.0,
        rsi_bear: float = 45.0,
        macd_fast: int = 12,
        macd_slow: int = 26,
        macd_signal: int = 9,
    ):
        super().__init__()
        self.rsi_period = rsi_period
        self.rsi_bull = rsi_bull
        self.rsi_bear = rsi_bear
        self.macd_fast = macd_fast
        self.macd_slow = macd_slow
        self.macd_signal = macd_signal
        self.name = f"Momentum_RSI{rsi_period}_MACD"

    def generate_bias(self) -> str:
        min_bars = max(self.rsi_period, self.macd_slow + self.macd_signal) + 2
        if len(self.data_buffer) < min_bars:
            return "HOLD"

        close = self.data_buffer["close"]
        delta = close.diff()
        gain = delta.clip(lower=0.0).rolling(window=self.rsi_period).mean()
        loss = (-delta.clip(upper=0.0)).rolling(window=self.rsi_period).mean()

        curr_gain = gain.iloc[-1]
        curr_loss = loss.iloc[-1]
        prev_gain = gain.iloc[-2]
        prev_loss = loss.iloc[-2]
        if pd.isna(curr_gain) or pd.isna(curr_loss) or (curr_gain == 0.0 and curr_loss == 0.0):
            return "HOLD"
        rsi = 100.0 if curr_loss == 0.0 else 100.0 - (100.0 / (1.0 + (curr_gain / curr_loss)))
        if pd.isna(prev_gain) or pd.isna(prev_loss) or (prev_gain == 0.0 and prev_loss == 0.0):
            prev_rsi = rsi
        else:
            prev_rsi = 100.0 if prev_loss == 0.0 else 100.0 - (100.0 / (1.0 + (prev_gain / prev_loss)))

        exp1 = close.ewm(span=self.macd_fast, adjust=False).mean()
        exp2 = close.ewm(span=self.macd_slow, adjust=False).mean()
        macd = exp1 - exp2
        sig = macd.ewm(span=self.macd_signal, adjust=False).mean()

        cross_up = macd.iloc[-2] <= sig.iloc[-2] and macd.iloc[-1] > sig.iloc[-1]
        cross_down = macd.iloc[-2] >= sig.iloc[-2] and macd.iloc[-1] < sig.iloc[-1]
        rsi_cross_up = prev_rsi <= self.rsi_bull and rsi > self.rsi_bull
        rsi_cross_down = prev_rsi >= self.rsi_bear and rsi < self.rsi_bear

        if (rsi > self.rsi_bull and cross_up) or (macd.iloc[-1] > sig.iloc[-1] and rsi_cross_up):
            return "BULLISH"
        if (rsi < self.rsi_bear and cross_down) or (macd.iloc[-1] < sig.iloc[-1] and rsi_cross_down):
            return "BEARISH"
        return "HOLD"
