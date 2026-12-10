from .base import BaseAlgorithm
from .supertrend import SupertrendAlgo
from .ema_crossover import EMACrossoverAlgo
from .keltner import KeltnerBreakoutAlgo
from .rsi_momentum import RSIMomentumAlgo
from .stochastic import StochasticAlgo
from .bollinger_squeeze import BollingerSqueezeAlgo
from .macd_trend import MACDTrendAlgo
from .vwap_intraday import VWAPTrendAlgo
from .donchian import DonchianBreakoutAlgo
from .orb import ORBAlgo

ALGO_REGISTRY = {
    "supertrend": SupertrendAlgo,
    "ema_crossover": EMACrossoverAlgo,
    "keltner": KeltnerBreakoutAlgo,
    "rsi_momentum": RSIMomentumAlgo,
    "stochastic": StochasticAlgo,
    "bollinger_squeeze": BollingerSqueezeAlgo,
    "macd_trend": MACDTrendAlgo,
    "vwap_intraday": VWAPTrendAlgo,
    "donchian": DonchianBreakoutAlgo,
    "orb": ORBAlgo,
}

__all__ = [
    "BaseAlgorithm",
    "ALGO_REGISTRY",
    "SupertrendAlgo",
    "EMACrossoverAlgo",
    "KeltnerBreakoutAlgo",
    "RSIMomentumAlgo",
    "StochasticAlgo",
    "BollingerSqueezeAlgo",
    "MACDTrendAlgo",
    "VWAPTrendAlgo",
    "DonchianBreakoutAlgo",
    "ORBAlgo",
]
