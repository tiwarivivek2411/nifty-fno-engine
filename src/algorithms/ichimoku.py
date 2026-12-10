import pandas as pd
from .base import BaseAlgorithm


class IchimokuAlgo(BaseAlgorithm):
    """
    Ichimoku Tenkan-sen / Kijun-sen Crossover:
    BULLISH when Tenkan (9) crosses above Kijun (26).
    BEARISH when Tenkan (9) crosses below Kijun (26).
    """

    def __init__(self, tenkan_period: int = 9, kijun_period: int = 26):
        super().__init__()
        self.tenkan_period = tenkan_period
        self.kijun_period = kijun_period
        self.name = f"Ichimoku_{tenkan_period}_{kijun_period}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.kijun_period + 2:
            return "HOLD"

        high = self.data_buffer["high"]
        low = self.data_buffer["low"]

        tenkan = (
            high.rolling(window=self.tenkan_period).max()
            + low.rolling(window=self.tenkan_period).min()
        ) / 2.0
        kijun = (
            high.rolling(window=self.kijun_period).max()
            + low.rolling(window=self.kijun_period).min()
        ) / 2.0

        prev_t, curr_t = tenkan.iloc[-2], tenkan.iloc[-1]
        prev_k, curr_k = kijun.iloc[-2], kijun.iloc[-1]
        if pd.isna(prev_t) or pd.isna(curr_t) or pd.isna(prev_k) or pd.isna(curr_k):
            return "HOLD"

        if prev_t <= prev_k and curr_t > curr_k:
            return "BULLISH"
        if prev_t >= prev_k and curr_t < curr_k:
            return "BEARISH"
        return "HOLD"
