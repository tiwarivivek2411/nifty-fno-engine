from abc import ABC, abstractmethod
from typing import Union
import pandas as pd


class BaseAlgorithm(ABC):
    """
    Directional price-action algorithm operating on NIFTY Spot/Future OHLC candles.
    Outputs 'BULLISH', 'BEARISH', or 'HOLD'.
    """

    name: str = "base"

    def __init__(self, max_buffer: int = 300):
        self.max_buffer = max_buffer
        self.data_buffer = pd.DataFrame()

    def reset(self) -> None:
        self.data_buffer = pd.DataFrame()

    def on_data(self, candle_data: Union[dict, pd.Series]) -> None:
        row = dict(candle_data) if not isinstance(candle_data, dict) else dict(candle_data)
        for col in ("open", "high", "low", "close"):
            if col in row:
                row[col] = float(row[col])
        row["volume"] = float(row.get("volume", 0.0) or 0.0)
        for of_col in (
            "delta",
            "buy_qty",
            "sell_qty",
            "imbalance",
            "oi_delta",
            "fp_delta",
            "fp_poc",
            "fp_imb_bull",
            "fp_imb_bear",
        ):
            if of_col in row and row[of_col] is not None:
                row[of_col] = float(row[of_col])

        new_row = pd.DataFrame([row])
        if self.data_buffer.empty:
            self.data_buffer = new_row
        else:
            self.data_buffer = pd.concat([self.data_buffer, new_row], ignore_index=True)

        if len(self.data_buffer) > self.max_buffer:
            self.data_buffer = self.data_buffer.iloc[-self.max_buffer :].reset_index(drop=True)

    def current_atr_pct(self, period: int = 14) -> float:
        if len(self.data_buffer) < period + 1:
            return 0.0
        df = self.data_buffer
        high = df["high"]
        low = df["low"]
        close = df["close"]
        tr = pd.concat(
            [high - low, (high - close.shift()).abs(), (low - close.shift()).abs()],
            axis=1,
        ).max(axis=1)
        atr = tr.ewm(span=period, adjust=False).mean().iloc[-1]
        last_close = float(close.iloc[-1])
        return float(atr / last_close) if last_close > 0 else 0.0

    @abstractmethod
    def generate_bias(self) -> str:
        """Returns 'BULLISH', 'BEARISH', or 'HOLD'."""
        raise NotImplementedError
