from .base import BaseAlgorithm


class VWAPTrendAlgo(BaseAlgorithm):
    def __init__(self):
        super().__init__()
        self.name = "VWAP_Intraday"

    def generate_bias(self) -> str:
        n = len(self._rows)
        if n < 5:
            return "HOLD"

        # Fast O(N) pure-Python session VWAP without DataFrame copy/groupby overhead
        cum_pv = 0.0
        cum_vol = 0.0
        curr_date = None
        prev_vwap = 0.0
        curr_vwap = 0.0

        for idx, r in enumerate(self._rows):
            ts = r.get("timestamp")
            d = str(ts)[:10] if ts is not None else "session"
            if d != curr_date:
                curr_date = d
                cum_pv = 0.0
                cum_vol = 0.0
            typical = (float(r["high"]) + float(r["low"]) + float(r["close"])) / 3.0
            vol = float(r.get("volume", 0.0) or 0.0)
            if vol <= 0.0:
                vol = 1.0
            cum_pv += typical * vol
            cum_vol += vol
            vwap = cum_pv / (cum_vol if cum_vol != 0.0 else 1.0)
            if idx == n - 2:
                prev_vwap = vwap
            elif idx == n - 1:
                curr_vwap = vwap

        prev_close = self._closes[-2]
        curr_close = self._closes[-1]
        if prev_close <= prev_vwap and curr_close > curr_vwap:
            return "BULLISH"
        if prev_close >= prev_vwap and curr_close < curr_vwap:
            return "BEARISH"
        return "HOLD"
