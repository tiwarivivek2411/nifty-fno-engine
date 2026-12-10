import pandas as pd
from .base import BaseAlgorithm


class GoldenCrossAlgo(BaseAlgorithm):
    """
    SMA Golden Cross / Death Cross:
    BULLISH when short SMA crosses above long SMA.
    BEARISH when short SMA crosses below long SMA.
    """

    def __init__(self, short_window: int = 20, long_window: int = 50):
        super().__init__()
        self.short_window = short_window
        self.long_window = long_window
        self.name = f"GoldenCross_{short_window}_{long_window}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.long_window + 2:
            return "HOLD"

        close = self.data_buffer["close"]
        sma_short = close.rolling(window=self.short_window).mean()
        sma_long = close.rolling(window=self.long_window).mean()

        prev_s, curr_s = sma_short.iloc[-2], sma_short.iloc[-1]
        prev_l, curr_l = sma_long.iloc[-2], sma_long.iloc[-1]
        if pd.isna(prev_s) or pd.isna(prev_l) or pd.isna(curr_s) or pd.isna(curr_l):
            return "HOLD"

        if prev_s <= prev_l and curr_s > curr_l:
            return "BULLISH"
        if prev_s >= prev_l and curr_s < curr_l:
            return "BEARISH"
        return "HOLD"
