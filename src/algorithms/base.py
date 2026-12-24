from abc import ABC, abstractmethod
from collections import deque
from typing import Optional, Union
import numpy as np
import pandas as pd

_OF_COLS = (
    "delta",
    "buy_qty",
    "sell_qty",
    "imbalance",
    "oi_delta",
    "fp_delta",
    "fp_poc",
    "fp_imb_bull",
    "fp_imb_bear",
)


class BaseAlgorithm(ABC):
    """
    Directional price-action algorithm operating on NIFTY Spot/Future OHLC candles.
    Outputs 'BULLISH', 'BEARISH', or 'HOLD'.
    """

    name: str = "base"

    def __init__(self, max_buffer: int = 300):
        self.max_buffer = max_buffer
        self._rows: deque = deque(maxlen=max_buffer)
        self._opens: deque = deque(maxlen=max_buffer)
        self._highs: deque = deque(maxlen=max_buffer)
        self._lows: deque = deque(maxlen=max_buffer)
        self._closes: deque = deque(maxlen=max_buffer)
        self._volumes: deque = deque(maxlen=max_buffer)
        self._df_cache: Optional[pd.DataFrame] = None
        self._df_dirty: bool = False

    @property
    def data_buffer(self) -> pd.DataFrame:
        if self._df_cache is None or self._df_dirty:
            self._df_cache = pd.DataFrame(list(self._rows)) if self._rows else pd.DataFrame()
            self._df_dirty = False
        return self._df_cache

    @data_buffer.setter
    def data_buffer(self, value: pd.DataFrame) -> None:
        self._rows.clear()
        self._opens.clear()
        self._highs.clear()
        self._lows.clear()
        self._closes.clear()
        self._volumes.clear()
        if value is not None and not value.empty:
            trimmed = value.iloc[-self.max_buffer :]
            for rec in trimmed.to_dict("records"):
                self._append_row_fast(rec)
            self._df_cache = trimmed.reset_index(drop=True)
        else:
            self._df_cache = pd.DataFrame()
        self._df_dirty = False

    def reset(self) -> None:
        self._rows.clear()
        self._opens.clear()
        self._highs.clear()
        self._lows.clear()
        self._closes.clear()
        self._volumes.clear()
        self._df_cache = pd.DataFrame()
        self._df_dirty = False

    def _append_row_fast(self, row: dict) -> None:
        self._rows.append(row)
        self._opens.append(float(row["open"]) if "open" in row else 0.0)
        self._highs.append(float(row["high"]) if "high" in row else 0.0)
        self._lows.append(float(row["low"]) if "low" in row else 0.0)
        self._closes.append(float(row["close"]) if "close" in row else 0.0)
        self._volumes.append(float(row.get("volume", 0.0) or 0.0))

    def on_data(self, candle_data: Union[dict, pd.Series]) -> None:
        row = dict(candle_data) if not isinstance(candle_data, dict) else dict(candle_data)
        for col in ("open", "high", "low", "close"):
            if col in row:
                row[col] = float(row[col])
        row["volume"] = float(row.get("volume", 0.0) or 0.0)
        for of_col in _OF_COLS:
            if of_col in row and row[of_col] is not None:
                row[of_col] = float(row[of_col])

        self._append_row_fast(row)
        self._df_dirty = True

    def current_atr_pct(self, period: int = 14) -> float:
        n = len(self._closes)
        if n < period + 1:
            return 0.0
        high = np.fromiter(self._highs, dtype=np.float64, count=n)
        low = np.fromiter(self._lows, dtype=np.float64, count=n)
        close = np.fromiter(self._closes, dtype=np.float64, count=n)
        prev_close = close[:-1]
        tr = np.empty(n, dtype=np.float64)
        tr[0] = high[0] - low[0]
        tr[1:] = np.maximum(
            high[1:] - low[1:],
            np.maximum(np.abs(high[1:] - prev_close), np.abs(low[1:] - prev_close)),
        )
        alpha = 2.0 / (period + 1.0)
        atr = tr[0]
        for val in tr[1:]:
            atr = alpha * val + (1.0 - alpha) * atr
        last_close = float(close[-1])
        return float(atr / last_close) if last_close > 0 else 0.0

    @abstractmethod
    def generate_bias(self) -> str:
        """Returns 'BULLISH', 'BEARISH', or 'HOLD'."""
        raise NotImplementedError
