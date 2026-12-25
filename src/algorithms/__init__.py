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
from .adx_trend import ADXTrendAlgo
from .atr_breakout import ATRBreakoutAlgo
from .cci import CCIMomentumAlgo
from .golden_cross import GoldenCrossAlgo
from .mean_reversion import MeanReversionAlgo
from .momentum import MomentumAlgo
from .parabolic_sar import ParabolicSARAlgo
from .price_action import PriceActionAlgo
from .ichimoku import IchimokuAlgo
from .williams_r import WilliamsRAlgo
from .cvd_divergence import CVDDivergenceAlgo
from .orderbook_imbalance import OrderbookImbalanceAlgo
from .delta_surge import DeltaSurgeAlgo
from .oi_flow import OIFlowAlgo, OIFlowCLVAlgo
from .nifty_price_algos import NiftyLevelBreakoutAlgo, NiftySpotPullbackAlgo
from .footprint import FootprintImbalanceAlgo
from .footprint_variants import (
    CVDSlopeAlgo,
    FlowExhaustionAlgo,
    FootprintAbsorptionAlgo,
    FootprintPOCRejectionAlgo,
)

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
    "adx_trend": ADXTrendAlgo,
    "atr_breakout": ATRBreakoutAlgo,
    "cci": CCIMomentumAlgo,
    "golden_cross": GoldenCrossAlgo,
    "mean_reversion": MeanReversionAlgo,
    "momentum": MomentumAlgo,
    "parabolic_sar": ParabolicSARAlgo,
    "price_action": PriceActionAlgo,
    "ichimoku": IchimokuAlgo,
    "williams_r": WilliamsRAlgo,
    "cvd_divergence": CVDDivergenceAlgo,
    "orderbook_imbalance": OrderbookImbalanceAlgo,
    "delta_surge": DeltaSurgeAlgo,
    "oi_flow": OIFlowAlgo,
    "oi_flow_clv": OIFlowCLVAlgo,
    "nifty_level_breakout": NiftyLevelBreakoutAlgo,
    "nifty_spot_pullback": NiftySpotPullbackAlgo,
    "footprint": FootprintImbalanceAlgo,
    "footprint_poc_rejection": FootprintPOCRejectionAlgo,
    "footprint_absorption": FootprintAbsorptionAlgo,
    "cvd_slope": CVDSlopeAlgo,
    "flow_exhaustion": FlowExhaustionAlgo,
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
    "ADXTrendAlgo",
    "ATRBreakoutAlgo",
    "CCIMomentumAlgo",
    "GoldenCrossAlgo",
    "MeanReversionAlgo",
    "MomentumAlgo",
    "ParabolicSARAlgo",
    "PriceActionAlgo",
    "IchimokuAlgo",
    "WilliamsRAlgo",
    "CVDDivergenceAlgo",
    "OrderbookImbalanceAlgo",
    "DeltaSurgeAlgo",
    "OIFlowAlgo",
    "OIFlowCLVAlgo",
    "NiftyLevelBreakoutAlgo",
    "NiftySpotPullbackAlgo",
    "FootprintImbalanceAlgo",
    "FootprintPOCRejectionAlgo",
    "FootprintAbsorptionAlgo",
    "CVDSlopeAlgo",
    "FlowExhaustionAlgo",
]
