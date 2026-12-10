import numpy as np
import pandas as pd
from .base import BaseAlgorithm


class SupertrendAlgo(BaseAlgorithm):
    def __init__(self, period: int = 10, multiplier: float = 3.0):
        super().__init__()
        self.period = period
        self.multiplier = multiplier
        self.name = f"Supertrend_{period}_{multiplier}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.period + 2:
            return "HOLD"

        df = self.data_buffer
        high = df["high"]
        low = df["low"]
        close = df["close"]

        tr = pd.concat(
            [high - low, (high - close.shift()).abs(), (low - close.shift()).abs()],
            axis=1,
        ).max(axis=1)
        atr = tr.ewm(span=self.period, adjust=False).mean()
        hl2 = (high + low) / 2.0
        bu = (hl2 + self.multiplier * atr).values
        bl = (hl2 - self.multiplier * atr).values
        c = close.values

        st = np.zeros(len(df))
        trend = np.ones(len(df))
        st[0] = bu[0]

        for i in range(1, len(df)):
            fu = bu[i] if (bu[i] < st[i - 1] or c[i - 1] > st[i - 1]) else st[i - 1]
            fl = bl[i] if (bl[i] > st[i - 1] or c[i - 1] < st[i - 1]) else st[i - 1]
            if trend[i - 1] == 1:
                if c[i] <= fl:
                    trend[i] = -1
                    st[i] = fu
                else:
                    trend[i] = 1
                    st[i] = fl
            else:
                if c[i] >= fu:
                    trend[i] = 1
                    st[i] = fl
                else:
                    trend[i] = -1
                    st[i] = fu

        if trend[-1] == 1 and trend[-2] == -1:
            return "BULLISH"
        if trend[-1] == -1 and trend[-2] == 1:
            return "BEARISH"
        return "HOLD"
