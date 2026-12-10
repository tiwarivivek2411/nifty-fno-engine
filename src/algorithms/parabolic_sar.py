from .base import BaseAlgorithm


class ParabolicSARAlgo(BaseAlgorithm):
    """
    Parabolic SAR Trend Reversal Algorithm:
    BULLISH when trend flips from downtrend (-1) to uptrend (+1).
    BEARISH when trend flips from uptrend (+1) to downtrend (-1).
    """

    def __init__(self, step: float = 0.02, max_step: float = 0.2):
        super().__init__()
        self.step = step
        self.max_step = max_step
        self.name = f"ParabolicSAR_{step}_{max_step}"

    def generate_bias(self) -> str:
        if len(self.data_buffer) < 5:
            return "HOLD"

        df = self.data_buffer
        high = df["high"].values
        low = df["low"].values
        close = df["close"].values
        op = df["open"].values

        n = len(df)
        trend = [0] * n
        sar = [0.0] * n
        ep = [0.0] * n
        af = [0.0] * n

        trend[0] = 1 if close[0] >= op[0] else -1
        sar[0] = float(low[0]) if trend[0] == 1 else float(high[0])
        ep[0] = float(high[0]) if trend[0] == 1 else float(low[0])
        af[0] = self.step

        for i in range(1, n):
            prev_sar = sar[i - 1]
            prev_trend = trend[i - 1]
            prev_ep = ep[i - 1]
            prev_af = af[i - 1]

            temp_sar = prev_sar + prev_af * (prev_ep - prev_sar)
            curr_trend = prev_trend
            curr_af = prev_af
            curr_ep = prev_ep

            if prev_trend == 1:
                if low[i] < temp_sar:
                    curr_trend = -1
                    sar[i] = prev_ep
                    curr_ep = float(low[i])
                    curr_af = self.step
                else:
                    sar[i] = temp_sar
                    if high[i] > prev_ep:
                        curr_ep = float(high[i])
                        curr_af = min(prev_af + self.step, self.max_step)
            else:
                if high[i] > temp_sar:
                    curr_trend = 1
                    sar[i] = prev_ep
                    curr_ep = float(high[i])
                    curr_af = self.step
                else:
                    sar[i] = temp_sar
                    if low[i] < prev_ep:
                        curr_ep = float(low[i])
                        curr_af = min(prev_af + self.step, self.max_step)

            trend[i] = curr_trend
            ep[i] = curr_ep
            af[i] = curr_af

        if trend[-2] == -1 and trend[-1] == 1:
            return "BULLISH"
        if trend[-2] == 1 and trend[-1] == -1:
            return "BEARISH"
        return "HOLD"
