"""Additional Footprint and Orderflow algorithm variants for exhaustive testing."""

from src.orderflow import compute_candle_orderflow
from .base import BaseAlgorithm


class FootprintPOCRejectionAlgo(BaseAlgorithm):
    """
    Footprint Point-of-Control (POC) Rejection / Reclaim.
    Goes BULLISH when price reclaims above bar POC (or midpoint) with positive delta;
    BEARISH when price rejects below bar POC with negative delta.
    """

    def __init__(self, ema_period: int = 12):
        super().__init__()
        self.ema_period = ema_period
        self.name = f"Footprint_POC_Rejection_{ema_period}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.ema_period + 3:
            return "HOLD"

        of = compute_candle_orderflow(self.data_buffer)
        close = self.data_buffer["close"].astype(float)
        low = self.data_buffer["low"].astype(float)
        high = self.data_buffer["high"].astype(float)
        ema = close.ewm(span=self.ema_period, adjust=False).mean()

        last_c = float(close.iloc[-1])
        prev_c = float(close.iloc[-2])
        poc = float(of["fp_poc"].iloc[-1])
        if poc <= 0:
            poc = float((high.iloc[-1] + low.iloc[-1]) / 2.0)

        delta_val = float(of["fp_delta"].iloc[-1]) or float(of["bar_delta"].iloc[-1])
        if last_c > poc and prev_c <= poc and delta_val > 0 and last_c >= float(ema.iloc[-1]):
            return "BULLISH"
        if last_c < poc and prev_c >= poc and delta_val < 0 and last_c <= float(ema.iloc[-1]):
            return "BEARISH"
        return "HOLD"


class FootprintAbsorptionAlgo(BaseAlgorithm):
    """
    Footprint Trapped-Trader / Absorption Trigger.
    Detects heavy lower-wick absorption closing bullish (trapped sellers -> BULLISH)
    and upper-wick absorption closing bearish (trapped buyers -> BEARISH).
    """

    def __init__(self, lookback: int = 10):
        super().__init__()
        self.lookback = lookback
        self.name = f"Footprint_Absorption_{lookback}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.lookback + 3:
            return "HOLD"

        of = compute_candle_orderflow(self.data_buffer)
        vol_avg = float(of["eff_vol"].rolling(self.lookback).mean().iloc[-1] or 0.0)
        last_vol = float(of["eff_vol"].iloc[-1])
        lw = float(of["lower_wick_ratio"].iloc[-1])
        uw = float(of["upper_wick_ratio"].iloc[-1])
        clv = float(of["clv"].iloc[-1])
        c = float(self.data_buffer["close"].iloc[-1])
        o = float(self.data_buffer["open"].iloc[-1])

        if vol_avg > 0 and last_vol >= vol_avg:
            if lw >= 0.20 and clv >= 0.45 and c > o:
                return "BULLISH"
            if uw >= 0.20 and clv <= -0.45 and c < o:
                return "BEARISH"
        return "HOLD"


class CVDSlopeAlgo(BaseAlgorithm):
    """
    Cumulative Volume Delta (CVD) Rate-of-Change + Price EMA alignment.
    """

    def __init__(self, period: int = 8):
        super().__init__()
        self.period = period
        self.name = f"CVD_Slope_{period}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.period + 3:
            return "HOLD"

        of = compute_candle_orderflow(self.data_buffer)
        cvd = of["cvd"]
        cvd_slope = float(cvd.iloc[-1] - cvd.iloc[-self.period])
        cvd_prev_slope = float(cvd.iloc[-2] - cvd.iloc[-self.period - 1])
        close = self.data_buffer["close"].astype(float)
        ema = close.ewm(span=self.period, adjust=False).mean()

        if cvd_slope > 0 and cvd_slope > cvd_prev_slope and float(close.iloc[-1]) > float(ema.iloc[-1]):
            return "BULLISH"
        if cvd_slope < 0 and cvd_slope < cvd_prev_slope and float(close.iloc[-1]) < float(ema.iloc[-1]):
            return "BEARISH"
        return "HOLD"


class FlowExhaustionAlgo(BaseAlgorithm):
    """
    Orderflow Exhaustion Reversal.
    Triggers when a delta climax bar (> 1.8x rolling std) fails to follow through
    and reverses direction on the very next bar.
    """

    def __init__(self, lookback: int = 15):
        super().__init__()
        self.lookback = lookback
        self.name = f"Flow_Exhaustion_{lookback}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.lookback + 3:
            return "HOLD"

        of = compute_candle_orderflow(self.data_buffer)
        delta = of["bar_delta"]
        win = delta.iloc[-self.lookback - 3 : -3]
        std = float(win.std() or 0.0)
        scale = max(std, float(win.abs().mean() or 0.0))
        if scale <= 0:
            return "HOLD"

        prev_min = float(delta.iloc[-3:-1].min())
        prev_max = float(delta.iloc[-3:-1].max())
        last_delta = float(delta.iloc[-1])
        c = float(self.data_buffer["close"].iloc[-1])
        o = float(self.data_buffer["open"].iloc[-1])

        if prev_min < -1.1 * scale and last_delta > 0 and c > o:
            return "BULLISH"
        if prev_max > 1.1 * scale and last_delta < 0 and c < o:
            return "BEARISH"
        return "HOLD"
