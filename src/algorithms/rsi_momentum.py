from .base import BaseAlgorithm


class RSIMomentumAlgo(BaseAlgorithm):
    def __init__(self, period: int = 14, overbought: float = 70.0, oversold: float = 30.0):
        super().__init__()
        self.period = period
        self.overbought = overbought
        self.oversold = oversold
        self.name = f"RSI_{period}_{int(overbought)}_{int(oversold)}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.period + 2:
            return "HOLD"

        delta = self.data_buffer["close"].diff()
        gain = delta.where(delta > 0, 0.0).rolling(window=self.period).mean()
        loss = (-delta.where(delta < 0, 0.0)).rolling(window=self.period).mean()

        last_loss = float(loss.iloc[-1])
        prev_loss = float(loss.iloc[-2])
        last_gain = float(gain.iloc[-1])
        prev_gain = float(gain.iloc[-2])

        def calc_rsi(g, l):
            if l == 0 and g == 0:
                return 50.0
            if l == 0:
                return 100.0
            rs = g / l
            return 100.0 - (100.0 / (1.0 + rs))

        curr_rsi = calc_rsi(last_gain, last_loss)
        prev_rsi = calc_rsi(prev_gain, prev_loss)

        if prev_rsi < self.oversold and curr_rsi >= self.oversold:
            return "BULLISH"
        if prev_rsi > self.overbought and curr_rsi <= self.overbought:
            return "BEARISH"
        return "HOLD"
