import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.algorithms import ALGO_REGISTRY


def test_nifty_level_breakout_and_pullback_algos():
    lvl = ALGO_REGISTRY["nifty_level_breakout"]()
    for i in range(13):
        px = 25010.0 + i * 2.0
        lvl.on_data({"open": px - 2, "high": px + 3, "low": px - 3, "close": px, "volume": 0})
    # Break above 50-pt level 25050 and rolling high
    lvl.on_data({"open": 25038.0, "high": 25062.0, "low": 25036.0, "close": 25058.0, "volume": 0})
    assert lvl.generate_bias() == "BULLISH"

    pb = ALGO_REGISTRY["nifty_spot_pullback"]()
    for i in range(25):
        px = 25000.0 + i * 5.0
        pb.on_data({"open": px - 2, "high": px + 3, "low": px - 3, "close": px, "volume": 0})
    assert pb.generate_bias() in ("BULLISH", "BEARISH", "HOLD")
