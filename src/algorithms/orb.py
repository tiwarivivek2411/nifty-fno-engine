from .base import BaseAlgorithm


class ORBAlgo(BaseAlgorithm):
    """
    Opening Range Breakout (ORB) for NIFTY Intraday F&O:
    Uses the first `opening_candles` candles of the session to establish range High/Low,
    then triggers BULLISH on breakout above ORB High or BEARISH below ORB Low.
    """

    def __init__(self, opening_candles: int = 3):
        super().__init__()
        self.opening_candles = opening_candles
        self.name = f"ORB_{opening_candles}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < self.opening_candles + 2:
            return "HOLD"

        df = self.data_buffer.copy()
        if "timestamp" in df.columns:
            df["date"] = df["timestamp"].astype(str).str[:10]
            today = df["date"].iloc[-1]
            session_df = df[df["date"] == today]
        else:
            session_df = df

        if len(session_df) <= self.opening_candles:
            return "HOLD"

        opening = session_df.iloc[: self.opening_candles]
        orb_high = float(opening["high"].max())
        orb_low = float(opening["low"].min())

        curr_close = float(session_df["close"].iloc[-1])
        prev_close = float(session_df["close"].iloc[-2])

        if prev_close <= orb_high and curr_close > orb_high:
            return "BULLISH"
        if prev_close >= orb_low and curr_close < orb_low:
            return "BEARISH"
        return "HOLD"
