from .base import BaseAlgorithm


class MACDTrendAlgo(BaseAlgorithm):
    def __init__(self, fast: int = 12, slow: int = 26, signal: int = 9):
        super().__init__()
        self.fast = fast
        self.slow = slow
        self.signal = signal
        self.name = f"MACD_{fast}_{slow}_{signal}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.slow + self.signal + 2:
            return "HOLD"

        close = self.data_buffer["close"]
        ema_fast = close.ewm(span=self.fast, adjust=False).mean()
        ema_slow = close.ewm(span=self.slow, adjust=False).mean()
        macd = ema_fast - ema_slow
        sig_line = macd.ewm(span=self.signal, adjust=False).mean()

        if macd.iloc[-2] <= sig_line.iloc[-2] and macd.iloc[-1] > sig_line.iloc[-1]:
            return "BULLISH"
        if macd.iloc[-2] >= sig_line.iloc[-2] and macd.iloc[-1] < sig_line.iloc[-1]:
            return "BEARISH"
        return "HOLD"
