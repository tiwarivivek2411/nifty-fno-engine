from src.orderflow import compute_candle_orderflow
from .base import BaseAlgorithm


class CVDDivergenceAlgo(BaseAlgorithm):
    """
    Cumulative Volume Delta (CVD) breakout & momentum trigger.
    Goes BULLISH when CVD breaks above its fast/slow EMA with positive delta flow,
    and BEARISH when CVD breaks below its EMA with negative delta flow.
    """

    def __init__(self, fast_period: int = 5, slow_period: int = 14):
        super().__init__()
        self.fast_period = fast_period
        self.slow_period = slow_period
        self.name = f"CVD_Divergence_{fast_period}_{slow_period}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.slow_period + 3:
            return "HOLD"

        of = compute_candle_orderflow(self.data_buffer)
        cvd = of["cvd"]
        bar_delta = of["bar_delta"]
        close = self.data_buffer["close"].astype(float)

        cvd_fast = cvd.ewm(span=self.fast_period, adjust=False).mean()
        cvd_slow = cvd.ewm(span=self.slow_period, adjust=False).mean()
        price_ema = close.ewm(span=self.slow_period, adjust=False).mean()

        if (
            cvd_fast.iloc[-1] > cvd_slow.iloc[-1]
            and bar_delta.iloc[-1] > 0
            and close.iloc[-1] >= price_ema.iloc[-1]
        ):
            return "BULLISH"
        if (
            cvd_fast.iloc[-1] < cvd_slow.iloc[-1]
            and bar_delta.iloc[-1] < 0
            and close.iloc[-1] <= price_ema.iloc[-1]
        ):
            return "BEARISH"
        return "HOLD"
