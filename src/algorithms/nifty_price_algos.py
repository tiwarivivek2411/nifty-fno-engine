"""NIFTY spot price-level and pullback-based option trigger algorithms."""

from .base import BaseAlgorithm


class NiftyLevelBreakoutAlgo(BaseAlgorithm):
    """
    Buys CE/PE when NIFTY spot breaks above/below a rolling N-bar high/low
    AND crosses a 50-point psychological strike level with close confirmation.
    """

    def __init__(self, lookback: int = 12, strike_step: float = 50.0):
        super().__init__()
        self.lookback = lookback
        self.strike_step = strike_step
        self.name = f"Nifty_Level_Breakout_{lookback}"

    def generate_bias(self) -> str:
        n = len(self._closes)
        if n < self.lookback + 2:
            return "HOLD"

        closes = list(self._closes)
        highs = list(self._highs)
        lows = list(self._lows)
        curr_c = closes[-1]
        prev_c = closes[-2]

        prior_high = max(highs[-self.lookback - 1 : -1])
        prior_low = min(lows[-self.lookback - 1 : -1])

        # Nearest 50-pt NIFTY strike level crossed
        level_up = (int(prev_c // self.strike_step) + 1) * self.strike_step
        level_dn = int(prev_c // self.strike_step) * self.strike_step

        if curr_c > prior_high and prev_c <= level_up < curr_c:
            return "BULLISH"
        if curr_c < prior_low and prev_c >= level_dn > curr_c:
            return "BEARISH"
        return "HOLD"


class NiftySpotPullbackAlgo(BaseAlgorithm):
    """
    Trend-following NIFTY spot pullback trigger:
    Uses fast EMA(9) vs slow EMA(21) trend alignment and enters when spot
    resumes in the trend direction after touching/dipping near EMA(9).
    """

    def __init__(self, fast: int = 9, slow: int = 21):
        super().__init__()
        self.fast = fast
        self.slow = slow
        self.name = f"Nifty_Spot_Pullback_{fast}_{slow}"

    def generate_bias(self) -> str:
        n = len(self._closes)
        if n < self.slow + 3:
            return "HOLD"

        closes = list(self._closes)
        alpha_f = 2.0 / (self.fast + 1.0)
        alpha_s = 2.0 / (self.slow + 1.0)
        ef = closes[0]
        es = closes[0]
        prev_ef = ef
        for c in closes[1:-1]:
            ef = alpha_f * c + (1.0 - alpha_f) * ef
            es = alpha_s * c + (1.0 - alpha_s) * es
        prev_ef = ef
        curr_c = closes[-1]
        prev_c = closes[-2]
        curr_ef = alpha_f * curr_c + (1.0 - alpha_f) * ef
        curr_es = alpha_s * curr_c + (1.0 - alpha_s) * es

        if curr_ef > curr_es and prev_c <= prev_ef and curr_c > curr_ef:
            return "BULLISH"
        if curr_ef < curr_es and prev_c >= prev_ef and curr_c < curr_ef:
            return "BEARISH"
        return "HOLD"
