from src.orderflow import compute_candle_orderflow
from .base import BaseAlgorithm


class OrderbookImbalanceAlgo(BaseAlgorithm):
    """
    Orderbook bid/ask imbalance & wick-absorption trigger.
    Uses live CE/PE quote book imbalance when available, or rolling CLV + wick
    absorption on OHLC bars to detect buyers/sellers absorbing pressure.
    """

    def __init__(self, lookback: int = 5, threshold: float = 0.25):
        super().__init__()
        self.lookback = lookback
        self.threshold = threshold
        self.name = f"Orderbook_Imbalance_{lookback}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.lookback + 3:
            return "HOLD"

        of = compute_candle_orderflow(self.data_buffer)
        imb_avg = float(of["imbalance"].rolling(self.lookback).mean().iloc[-1])
        last_imb = float(of["imbalance"].iloc[-1])
        lower_wick = float(of["lower_wick_ratio"].iloc[-1])
        upper_wick = float(of["upper_wick_ratio"].iloc[-1])

        if (imb_avg > self.threshold and last_imb > 0) or (
            lower_wick >= 0.45 and last_imb > 0.15
        ):
            return "BULLISH"
        if (imb_avg < -self.threshold and last_imb < 0) or (
            upper_wick >= 0.45 and last_imb < -0.15
        ):
            return "BEARISH"
        return "HOLD"
