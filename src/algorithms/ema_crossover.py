from .base import BaseAlgorithm


class EMACrossoverAlgo(BaseAlgorithm):
    def __init__(self, fast_period: int = 9, slow_period: int = 21):
        super().__init__()
        self.fast_period = fast_period
        self.slow_period = slow_period
        self.name = f"EMACross_{fast_period}_{slow_period}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.slow_period + 2:
            return "HOLD"
        close = self.data_buffer["close"]
        fast = close.ewm(span=self.fast_period, adjust=False).mean()
        slow = close.ewm(span=self.slow_period, adjust=False).mean()

        if fast.iloc[-2] <= slow.iloc[-2] and fast.iloc[-1] > slow.iloc[-1]:
            return "BULLISH"
        if fast.iloc[-2] >= slow.iloc[-2] and fast.iloc[-1] < slow.iloc[-1]:
            return "BEARISH"
        return "HOLD"
