import json

from src.models import ExecutionMode, OptionContract, OrderLeg, Position
from src.sl_tp_engine import SLTPEvaluator, build_sl_tp_state


def _load_cfg():
    with open("config/default_config.json", "r") as f:
        return json.load(f)


def _dummy_position(preset_name: str, mode: ExecutionMode = ExecutionMode.PLAIN_OPTION_BUY, margin: float = 20_000.0, max_profit: float = float("inf"), atr_pct: float = 0.005):
    cfg = _load_cfg()
    sl_state = build_sl_tp_state(preset_name, cfg, entry_atr_pct=atr_pct)
    c = OptionContract("NIFTY27MAR2524000CE", "111", 24000.0, "CE", "27MAR2025", lot_size=75)
    leg = OrderLeg("MAIN", "BUY", c, qty=75, lots=1, entry_price=200.0)
    return Position(
        position_id="POS-TEST",
        algo_name="test",
        execution_mode=mode,
        sl_tp_preset=preset_name,
        bias="BULLISH",
        legs=[leg],
        entry_time="2025-03-24 10:00:00",
        entry_spot=24000.0,
        capital_allocated=margin,
        margin_used=margin,
        naked_margin_estimate=0.0,
        margin_saved=0.0,
        max_profit_estimate=max_profit,
        max_loss_estimate=margin,
        sl_state=sl_state,
    )


def test_10x_to_20x_scaling_from_equity_baseline():
    cfg = _load_cfg()
    baseline = cfg["risk_management"]["equity_baseline_sl_pct"]
    assert baseline == 0.02

    s10 = build_sl_tp_state("FIXED_10X", cfg)
    s15 = build_sl_tp_state("FIXED_15X", cfg)
    s20 = build_sl_tp_state("FIXED_20X", cfg)

    assert abs(s10.sl_pct - baseline * 10) < 1e-6  # 20%
    assert abs(s15.sl_pct - baseline * 15) < 1e-6  # 30%
    assert abs(s20.sl_pct - baseline * 20) < 1e-6  # 40%


def test_fixed_sl_and_tp():
    pos = _dummy_position("FIXED_10X", margin=20_000.0)  # SL=-4,000, TP=+8,000
    hit, _, _ = SLTPEvaluator.evaluate(pos, current_pnl_inr=-3_500.0)
    assert not hit
    hit, reason, _ = SLTPEvaluator.evaluate(pos, current_pnl_inr=-4_000.0)
    assert hit and "SL_HIT" in reason

    pos2 = _dummy_position("FIXED_10X", margin=20_000.0)
    hit, reason, _ = SLTPEvaluator.evaluate(pos2, current_pnl_inr=8_100.0)
    assert hit and "TP_HIT" in reason


def test_trailing_sl_locks_profit():
    pos = _dummy_position("TRAILING_10X", margin=20_000.0)  # SL=20% (-4k), trail=15% (3k), TP=60% (+12k)
    # Rise to +50% (+10,000) -> trailing SL moves to +35% (+7,000)
    hit, _, _ = SLTPEvaluator.evaluate(pos, current_pnl_inr=10_000.0)
    assert not hit
    # Pull back to +6,500 -> triggers trailing SL with profit locked!
    hit, reason, _ = SLTPEvaluator.evaluate(pos, current_pnl_inr=6_500.0)
    assert hit and "TRAILING_SL_HIT" in reason


def test_breakeven_trail():
    pos = _dummy_position("BREAKEVEN_15X", margin=20_000.0)  # trigger=20% (+4k), trail=15% (3k)
    # Below +20%, SL stays at -30% (-6k)
    hit, _, _ = SLTPEvaluator.evaluate(pos, current_pnl_inr=2_000.0)
    assert not hit
    assert not pos.sl_state.breakeven_armed

    # Hit +25% (+5,000) -> arms breakeven (active SL >= +10% = +2,000)
    hit, _, _ = SLTPEvaluator.evaluate(pos, current_pnl_inr=5_000.0)
    assert not hit
    assert pos.sl_state.breakeven_armed

    # Drop to -100 -> triggers breakeven trail SL!
    hit, reason, _ = SLTPEvaluator.evaluate(pos, current_pnl_inr=-100.0)
    assert hit and "BREAKEVEN_TRAIL_SL_HIT" in reason


def test_step_trail():
    pos = _dummy_position("STEP_TRAIL_20X", margin=20_000.0)
    # Hit +45% (+9,000) -> step [0.40, 0.20] locks SL at +20% (+4,000)
    hit, _, _ = SLTPEvaluator.evaluate(pos, current_pnl_inr=9_000.0)
    assert not hit
    hit, reason, _ = SLTPEvaluator.evaluate(pos, current_pnl_inr=3_900.0)
    assert hit and "STEP_TRAIL_SL_HIT" in reason


def test_atr_dynamic_and_signal_only():
    pos_atr = _dummy_position("ATR_DYNAMIC_15X", margin=20_000.0, atr_pct=0.008)
    assert 0.10 <= pos_atr.sl_state.sl_pct <= 0.50
    assert pos_atr.sl_state.tp_pct > pos_atr.sl_state.sl_pct

    pos_none = _dummy_position("SIGNAL_ONLY", margin=20_000.0)
    hit, _, _ = SLTPEvaluator.evaluate(pos_none, current_pnl_inr=-19_000.0)
    assert not hit


def test_hedged_sell_tp_is_reachable_below_max_credit():
    # Credit spread: margin=20,000, max_profit (net credit) = 4,000
    pos = _dummy_position(
        "FIXED_15X",
        mode=ExecutionMode.HEDGED_OPTION_SELL,
        margin=20_000.0,
        max_profit=4_000.0,
    )
    # 60% of 4,000 credit = 2,400 TP!
    hit, reason, levels = SLTPEvaluator.evaluate(pos, current_pnl_inr=2_500.0)
    assert levels["tp_inr"] <= 3_600.0
    assert hit and "TP_HIT" in reason


def test_hedged_buy_tp_is_reachable_below_max_spread_profit():
    # High-debit spread: margin=10,000, max_profit = 5,000, FIXED_20X tp_pct=0.80 (8,000 > 5,000!)
    pos = _dummy_position(
        "FIXED_20X",
        mode=ExecutionMode.HEDGED_OPTION_BUY,
        margin=10_000.0,
        max_profit=5_000.0,
    )
    hit, reason, levels = SLTPEvaluator.evaluate(pos, current_pnl_inr=4_800.0)
    assert levels["tp_inr"] <= 4_750.0
    assert hit and "TP_HIT" in reason
