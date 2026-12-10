from .base import BaseAlgorithm


class StochasticAlgo(BaseAlgorithm):
    def __init__(self, k_period: int = 14, d_period: int = 3, aggressive: bool = False):
        super().__init__()
        self.k_period = k_period
        self.d_period = d_period
        self.aggressive = aggressive
        self.name = f"Stoch_{k_period}_{d_period}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.k_period + self.d_period + 2:
            return "HOLD"

        df = self.data_buffer
        low_min = df["low"].rolling(window=self.k_period).min()
        high_max = df["high"].rolling(window=self.k_period).max()
        denom = (high_max - low_min).replace(0, float("nan"))
        k = (100.0 * ((df["close"] - low_min) / denom)).fillna(50.0)
        d = k.rolling(window=self.d_period).mean()

        if k.iloc[-2] <= d.iloc[-2] and k.iloc[-1] > d.iloc[-1]:
            if self.aggressive or k.iloc[-1] < 80.0:
                return "BULLISH"
        if k.iloc[-2] >= d.iloc[-2] and k.iloc[-1] < d.iloc[-1]:
            if self.aggressive or k.iloc[-1] > 20.0:
                return "BEARISH"
        return "HOLD"
