from .base import BaseAlgorithm


class PriceActionAlgo(BaseAlgorithm):
    """
    Candlestick Price Action (Engulfing + Inside Bar Breakout):
    - Bullish Engulfing: prev red candle engulfed by curr green candle -> BULLISH
    - Bearish Engulfing: prev green candle engulfed by curr red candle -> BEARISH
    - Inside Bar Breakout: prev bar was inside bar[-3], curr breaks above/below mother bar -> BULLISH/BEARISH
    """

    def __init__(self, pattern: str = "BOTH"):
        super().__init__()
        self.pattern = pattern
        self.name = f"PriceAction_{pattern}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < 4:
            return "HOLD"

        curr = self.data_buffer.iloc[-1]
        prev = self.data_buffer.iloc[-2]
        mother = self.data_buffer.iloc[-3]

        curr_o, curr_c = float(curr["open"]), float(curr["close"])
        prev_o, prev_c = float(prev["open"]), float(prev["close"])
        curr_h, curr_l = float(curr["high"]), float(curr["low"])
        prev_h, prev_l = float(prev["high"]), float(prev["low"])
        mother_h, mother_l = float(mother["high"]), float(mother["low"])

        if self.pattern in ("ENGULFING", "BOTH"):
            prev_red = prev_c < prev_o
            prev_green = prev_c > prev_o
            curr_green = curr_c > curr_o
            curr_red = curr_c < curr_o

            if prev_red and curr_green and curr_c > prev_o and curr_o <= prev_c:
                return "BULLISH"
            if prev_green and curr_red and curr_c < prev_o and curr_o >= prev_c:
                return "BEARISH"

        if self.pattern in ("INSIDE_BAR", "BOTH"):
            prev_was_inside = (prev_h < mother_h) and (prev_l > mother_l)
            if prev_was_inside:
                if curr_c > mother_h:
                    return "BULLISH"
                if curr_c < mother_l:
                    return "BEARISH"

        return "HOLD"
