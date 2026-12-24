from src.orderflow import compute_candle_orderflow
from .base import BaseAlgorithm


class OIFlowAlgo(BaseAlgorithm):
    """
    Open Interest + Orderflow Regime trigger.
    Combines net option/future OI flow (`oi_delta`) with price & delta momentum;
    falls back to smoothed volume-weighted flow impulse when OI data is absent.
    """

    def __init__(self, period: int = 8):
        super().__init__()
        self.period = period
        self.name = f"OI_Flow_{period}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.period + 3:
            return "HOLD"

        of = compute_candle_orderflow(self.data_buffer)
        oi_flow = of["oi_delta"].rolling(self.period).sum().iloc[-1]
        delta_flow = of["bar_delta"].ewm(span=self.period, adjust=False).mean().iloc[-1]
        close = self.data_buffer["close"].astype(float)
        ema = close.ewm(span=self.period, adjust=False).mean().iloc[-1]

        has_oi = (of["oi_delta"].abs() > 0).any()
        if has_oi:
            if oi_flow > 0 and delta_flow > 0 and close.iloc[-1] > ema:
                return "BULLISH"
            if oi_flow < 0 and delta_flow < 0 and close.iloc[-1] < ema:
                return "BEARISH"
            return "HOLD"

        if delta_flow > 0 and close.iloc[-1] > ema and of["imbalance"].iloc[-1] > 0.15:
            return "BULLISH"
        if delta_flow < 0 and close.iloc[-1] < ema and of["imbalance"].iloc[-1] < -0.15:
            return "BEARISH"
        return "HOLD"
