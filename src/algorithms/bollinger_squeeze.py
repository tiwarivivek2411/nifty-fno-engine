from .base import BaseAlgorithm


class BollingerSqueezeAlgo(BaseAlgorithm):
    def __init__(self, period: int = 20, std_dev: float = 2.0, squeeze_threshold: float = 0.05):
        super().__init__()
        self.period = period
        self.std_dev = std_dev
        self.squeeze_threshold = squeeze_threshold
        self.name = f"BollingerSqz_{period}_{std_dev}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.period + 2:
            return "HOLD"

        close = self.data_buffer["close"]
        sma = close.rolling(window=self.period).mean()
        std = close.rolling(window=self.period).std()
        upper = sma + self.std_dev * std
        lower = sma - self.std_dev * std
        bandwidth = (upper - lower) / sma.replace(0, float("nan"))

        was_squeeze = float(bandwidth.iloc[-2]) < self.squeeze_threshold
        if was_squeeze and close.iloc[-1] > upper.iloc[-1]:
            return "BULLISH"
        if was_squeeze and close.iloc[-1] < lower.iloc[-1]:
            return "BEARISH"
        return "HOLD"
