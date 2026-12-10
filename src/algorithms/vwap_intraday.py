from .base import BaseAlgorithm


class VWAPTrendAlgo(BaseAlgorithm):
    def __init__(self):
        super().__init__()
        self.name = "VWAP_Intraday"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < 5:
            return "HOLD"

        df = self.data_buffer.copy()
        if "timestamp" in df.columns:
            df["date"] = df["timestamp"].astype(str).str[:10]
        else:
            df["date"] = "session"

        typical = (df["high"] + df["low"] + df["close"]) / 3.0
        vol = df["volume"].where(df["volume"] > 0, 1.0)
        df["pv"] = typical * vol
        df["cum_pv"] = df.groupby("date")["pv"].cumsum()
        df["cum_vol"] = vol.groupby(df["date"]).cumsum()
        df["vwap"] = df["cum_pv"] / df["cum_vol"].replace(0, 1.0)

        curr = df.iloc[-1]
        prev = df.iloc[-2]
        if prev["close"] <= prev["vwap"] and curr["close"] > curr["vwap"]:
            return "BULLISH"
        if prev["close"] >= prev["vwap"] and curr["close"] < curr["vwap"]:
            return "BEARISH"
        return "HOLD"
