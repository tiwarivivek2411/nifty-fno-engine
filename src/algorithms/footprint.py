from src.orderflow import compute_candle_orderflow
from .base import BaseAlgorithm


class FootprintImbalanceAlgo(BaseAlgorithm):
    """
    Footprint Chart Stacked Bid/Ask Imbalance & POC trigger.
    Uses live NIFTY Futures SNAP_QUOTE price-level (bid_vol x ask_vol) clusters
    when available (`fp_imb_bull` / `fp_imb_bear` >= 2 stacked levels + `fp_delta`
    + close vs `fp_poc`), falling back to intrabar pressure + volume surge on OHLCV.
    """

    def __init__(self, ema_period: int = 10, min_stacked: int = 2):
        super().__init__()
        self.ema_period = ema_period
        self.min_stacked = min_stacked
        self.name = f"Footprint_Imbalance_{ema_period}_{min_stacked}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.ema_period + 3:
            return "HOLD"

        of = compute_candle_orderflow(self.data_buffer)
        close = self.data_buffer["close"].astype(float)
        ema = close.ewm(span=self.ema_period, adjust=False).mean()

        has_fp = (of["fp_imb_bull"] > 0).any() or (of["fp_imb_bear"] > 0).any()
        if has_fp:
            bull_stack = int(of["fp_imb_bull"].iloc[-1])
            bear_stack = int(of["fp_imb_bear"].iloc[-1])
            fp_delta = float(of["fp_delta"].iloc[-1])
            fp_poc = float(of["fp_poc"].iloc[-1])
            last_close = float(close.iloc[-1])

            if (
                bull_stack >= self.min_stacked
                and fp_delta > 0
                and (fp_poc <= 0 or last_close >= fp_poc)
                and last_close >= float(ema.iloc[-1])
            ):
                return "BULLISH"
            if (
                bear_stack >= self.min_stacked
                and fp_delta < 0
                and (fp_poc <= 0 or last_close <= fp_poc)
                and last_close <= float(ema.iloc[-1])
            ):
                return "BEARISH"
            return "HOLD"

        # OHLCV fallback: strong directional body + CLV > 0.6 + volume above rolling mean
        vol_avg = float(of["eff_vol"].rolling(self.ema_period).mean().iloc[-1] or 0.0)
        last_vol = float(of["eff_vol"].iloc[-1])
        clv = float(of["clv"].iloc[-1])
        body_ratio = float(of["body_ratio"].iloc[-1])
        last_close = float(close.iloc[-1])

        if vol_avg > 0 and last_vol >= vol_avg:
            if clv >= 0.55 and body_ratio >= 0.5 and last_close >= float(ema.iloc[-1]):
                return "BULLISH"
            if clv <= -0.55 and body_ratio <= -0.5 and last_close <= float(ema.iloc[-1]):
                return "BEARISH"
        return "HOLD"
