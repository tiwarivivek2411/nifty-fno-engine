import json
from src.models import ExecutionMode
from src.option_pricing import (
    black_scholes_price,
    estimate_hedged_sell_margin,
    estimate_naked_sell_margin,
)
from src.risk_manager import RiskManager


def _load_cfg():
    with open("config/default_config.json", "r") as f:
        return json.load(f)


def test_capital_allocation_caps():
    cfg = _load_cfg()
    rm = RiskManager(cfg)
    assert rm.starting_balance == 1_000_000.0  # 10 Lakh

    # Plain option buy: max 5% of 10 Lakh = 50,000
    plain_cap = rm.max_allocation_for_mode(ExecutionMode.PLAIN_OPTION_BUY, 1_000_000.0, 1_000_000.0)
    assert plain_cap == 50_000.0

    # Hedged buy & sell: max 10% of 10 Lakh = 1,00,000
    hb_cap = rm.max_allocation_for_mode(ExecutionMode.HEDGED_OPTION_BUY, 1_000_000.0, 1_000_000.0)
    hs_cap = rm.max_allocation_for_mode(ExecutionMode.HEDGED_OPTION_SELL, 1_000_000.0, 1_000_000.0)
    assert hb_cap == 100_000.0
    assert hs_cap == 100_000.0

    # Lot calculation respects 5% cap on plain buy (150 * 75 = 11,250/lot -> 4 lots = 45,000 <= 50,000)
    plain_lots = rm.calculate_lots(11_250.0, ExecutionMode.PLAIN_OPTION_BUY, 1_000_000.0, 1_000_000.0)
    assert plain_lots["lots"] == 4
    assert plain_lots["allocated"] == 45_000.0

    # If 1 lot exceeds 5% cap (e.g. deep ITM 750 * 75 = 56,250 > 50,000), reject (0 lots)
    too_expensive = rm.calculate_lots(56_250.0, ExecutionMode.PLAIN_OPTION_BUY, 1_000_000.0, 1_000_000.0)
    assert too_expensive["lots"] == 0

    # Hedged trade at 24,000 margin/lot fits 4 lots within 1,00,000 (96,000 <= 100,000)
    hedged_lots = rm.calculate_lots(24_000.0, ExecutionMode.HEDGED_OPTION_SELL, 1_000_000.0, 1_000_000.0)
    assert hedged_lots["lots"] == 4
    assert hedged_lots["allocated"] == 96_000.0

    # Available margin constraint caps allocation when cash is tied up
    tight = rm.calculate_lots(24_000.0, ExecutionMode.HEDGED_OPTION_SELL, 1_000_000.0, 30_000.0)
    assert tight["lots"] == 1
    assert tight["allocated"] == 24_000.0


def test_buy_before_sell_reduces_india_option_writing_margin():
    spot = 24000.0
    lot = 75
    t = 5.0 / 365.0
    short_px = black_scholes_price(spot, 24000.0, t, "PE")
    hedge_px = black_scholes_price(spot, 23800.0, t, "PE")

    naked_margin = estimate_naked_sell_margin(spot, 24000.0, "PE", lot, short_px)
    spread = estimate_hedged_sell_margin(24000.0, 23800.0, short_px, hedge_px, lot)

    # Naked option selling in India > 1L/lot (would fail 10% cap of 1L!)
    assert naked_margin > 100_000.0
    # Hedged sell (buying 23800 PE before selling 24000 PE) cuts margin dramatically below 1L/lot!
    assert spread["hedged_margin"] < naked_margin * 0.30
    assert spread["hedged_margin"] <= 50_000.0
