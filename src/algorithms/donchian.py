from .base import BaseAlgorithm


class DonchianBreakoutAlgo(BaseAlgorithm):
    def __init__(self, period: int = 20):
        super().__init__()
        self.period = period
        self.name = f"Donchian_{period}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.period + 2:
            return "HOLD"

        df = self.data_buffer
        upper = df["high"].shift(1).rolling(window=self.period).max()
        lower = df["low"].shift(1).rolling(window=self.period).min()

        curr_close = float(df["close"].iloc[-1])
        prev_close = float(df["close"].iloc[-2])

        if curr_close > float(upper.iloc[-1]) and prev_close <= float(upper.iloc[-2]):
            return "BULLISH"
        if curr_close < float(lower.iloc[-1]) and prev_close >= float(lower.iloc[-2]):
            return "BEARISH"
        return "HOLD"
