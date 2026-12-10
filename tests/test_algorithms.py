from datetime import datetime, timedelta
import math

from src.algorithms import ALGO_REGISTRY


def _make_candles(prices, base_vol=1000.0):
    start = datetime(2025, 3, 24, 9, 15)
    candles = []
    for i, p in enumerate(prices):
        ts = (start + timedelta(minutes=5 * i)).strftime("%Y-%m-%d %H:%M:%S")
        prev_p = prices[i - 1] if i > 0 else p - 2.0
        op = prev_p
        hi = max(op, p) + 5.0
        lo = min(op, p) - 5.0
        candles.append(
            {
                "timestamp": ts,
                "open": op,
                "high": hi,
                "low": lo,
                "close": p,
                "volume": base_vol,
            }
        )
    return candles


def test_all_20_algorithms_registered_and_safe_on_edge_cases():
    assert len(ALGO_REGISTRY) == 20

    # 1. Insufficient data -> must return HOLD without error
    for name, cls in ALGO_REGISTRY.items():
        algo = cls()
        assert algo.generate_bias() == "HOLD"
        algo.on_data({"timestamp": "2025-03-24 09:15:00", "open": 24000, "high": 24005, "low": 23995, "close": 24000, "volume": 0})
        assert algo.generate_bias() == "HOLD"

    # 2. Completely flat price & zero volume -> must not divide by zero
    flat_candles = _make_candles([24000.0] * 60, base_vol=0.0)
    for name, cls in ALGO_REGISTRY.items():
        algo = cls()
        for c in flat_candles:
            algo.on_data(c)
            sig = algo.generate_bias()
            assert sig in ("BULLISH", "BEARISH", "HOLD")


def test_algorithms_emit_directional_signals_on_wave():
    # Create a downtrend followed by a sharp uptrend & vice versa so every indicator crosses
    prices = []
    for i in range(40):
        prices.append(24200.0 - i * 8.0)
    for i in range(40):
        prices.append(23880.0 + i * 12.0)
    # Sharp impulse candle for ATR breakout + engulfing
    prices.append(prices[-1] + 45.0)
    for i in range(40):
        prices.append(24393.0 - i * 12.0)

    candles = _make_candles(prices)
    for name, cls in ALGO_REGISTRY.items():
        algo = cls()
        signals = set()
        for c in candles:
            algo.on_data(c)
            signals.add(algo.generate_bias())
        assert "BULLISH" in signals or "BEARISH" in signals, f"{name} never fired any signal"
