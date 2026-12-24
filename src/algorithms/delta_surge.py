from src.orderflow import compute_candle_orderflow
from .base import BaseAlgorithm


class DeltaSurgeAlgo(BaseAlgorithm):
    """
    Aggressive Delta Surge trigger.
    Fires when the latest bar's signed orderflow delta exceeds `z_mult * std(delta)`
    with matching directional candle close.
    """

    def __init__(self, lookback: int = 20, z_mult: float = 1.5):
        super().__init__()
        self.lookback = lookback
        self.z_mult = z_mult
        self.name = f"Delta_Surge_{lookback}_{z_mult}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.lookback + 2:
            return "HOLD"

        of = compute_candle_orderflow(self.data_buffer)
        delta = of["bar_delta"]
        delta_std = float(delta.iloc[-self.lookback - 1 : -1].std() or 0.0)
        last_delta = float(delta.iloc[-1])
        close = float(self.data_buffer["close"].iloc[-1])
        open_ = float(self.data_buffer["open"].iloc[-1])

        if delta_std <= 0:
            return "HOLD"

        if last_delta > self.z_mult * delta_std and close > open_:
            return "BULLISH"
        if last_delta < -self.z_mult * delta_std and close < open_:
            return "BEARISH"
        return "HOLD"
