from typing import Dict, Optional, Tuple

from .models import ExecutionMode, Position, SLTPMode, SLTPState


def build_sl_tp_state(
    preset_name: str,
    config: dict,
    entry_atr_pct: float = 0.0,
) -> SLTPState:
    risk_cfg = config.get("risk_management", {})
    presets = risk_cfg.get("sl_tp_presets", {})
    if preset_name not in presets:
        raise ValueError(
            f"Unknown SL/TP preset {preset_name!r}. Available: {sorted(presets.keys())}"
        )

    p = presets[preset_name]
    mode = SLTPMode(p["mode"])
    multiplier = int(p.get("multiplier", 15))
    sl_pct = float(p.get("sl_pct", 0.30))
    tp_pct = float(p.get("tp_pct", 0.60))

    if mode == SLTPMode.ATR_DYNAMIC and entry_atr_pct > 0:
        # Scale spot ATR% by F&O multiplier (10x-20x) and clamp to safe option bounds
        atr_sl_mult = float(p.get("atr_sl_mult", 1.5))
        atr_tp_mult = float(p.get("atr_tp_mult", 3.0))
        scaled_atr = entry_atr_pct * multiplier
        sl_pct = max(0.10, min(0.50, round(scaled_atr * atr_sl_mult, 4)))
        tp_pct = max(0.20, min(1.00, round(scaled_atr * atr_tp_mult, 4)))

    return SLTPState(
        preset_name=preset_name,
        mode=mode,
        multiplier=multiplier,
        sl_pct=sl_pct,
        tp_pct=tp_pct,
        trail_pct=float(p.get("trail_pct", 0.15)),
        breakeven_trigger_pct=float(p.get("breakeven_trigger_pct", 0.20)),
        steps=[list(s) for s in p.get("steps", [])],
        atr_sl_mult=float(p.get("atr_sl_mult", 1.5)),
        atr_tp_mult=float(p.get("atr_tp_mult", 3.0)),
        entry_atr_pct=entry_atr_pct,
        peak_pnl_pct=0.0,
        active_sl_pct=-sl_pct if mode != SLTPMode.NONE_SIGNAL_ONLY else -999.0,
        breakeven_armed=False,
        initialized=False,
    )


class SLTPEvaluator:
    """
    Evaluates all 6 SL/TP modes across PLAIN_OPTION_BUY, HEDGED_OPTION_BUY, and HEDGED_OPTION_SELL.
    Uses 10x-20x scaling relative to the 2% equity intraday baseline (20%-40% SL, 40%-80% TP).
    """

    @staticmethod
    def _bases(position: Position) -> Tuple[float, float]:
        """Returns (risk_basis_inr, reward_basis_inr)."""
        risk_basis = max(position.margin_used, position.capital_allocated, 1.0)
        if position.execution_mode == ExecutionMode.HEDGED_OPTION_SELL:
            # For credit spreads, max profit is net credit received; TP must be reachable below max_profit
            max_prof = position.max_profit_estimate if position.max_profit_estimate > 0 else risk_basis
            reward_basis = min(risk_basis, max_prof)
        else:
            reward_basis = risk_basis
        return risk_basis, max(reward_basis, 1.0)

    @classmethod
    def evaluate(cls, position: Position, current_pnl_inr: Optional[float] = None) -> Tuple[bool, Optional[str], Dict[str, float]]:
        """
        Checks whether SL or TP is triggered for `position` given current MTM P&L.
        Updates `position.sl_state` trailing/step levels in-place.
        Returns (should_exit, reason, debug_levels).
        """
        st = position.sl_state
        pnl = position.current_mtm_pnl() if current_pnl_inr is None else float(current_pnl_inr)
        risk_basis, reward_basis = cls._bases(position)

        if st.mode == SLTPMode.NONE_SIGNAL_ONLY:
            return False, None, {"pnl": pnl, "sl_inr": float("-inf"), "tp_inr": float("inf")}

        if not st.initialized:
            st.active_sl_pct = -abs(st.sl_pct)
            st.peak_pnl_pct = 0.0
            st.initialized = True

        # Track normalized peak against reward_basis (for trailing) and risk_basis (for initial SL)
        curr_reward_pct = pnl / reward_basis
        if curr_reward_pct > st.peak_pnl_pct:
            st.peak_pnl_pct = curr_reward_pct

        # Compute initial SL floor in INR and current active SL in INR
        initial_sl_inr = -abs(st.sl_pct) * risk_basis
        active_sl_inr = (
            st.active_sl_pct * reward_basis if st.active_sl_pct >= 0 else st.active_sl_pct * risk_basis
        )
        # Ensure active SL never becomes looser than initial SL
        active_sl_inr = max(active_sl_inr, initial_sl_inr)

        # Compute TP target in INR
        tp_inr = abs(st.tp_pct) * reward_basis if st.tp_pct > 0 else float("inf")
        if position.execution_mode == ExecutionMode.HEDGED_OPTION_SELL and position.max_profit_estimate > 0:
            tp_inr = min(tp_inr, 0.90 * position.max_profit_estimate)
        elif (
            position.execution_mode == ExecutionMode.HEDGED_OPTION_BUY
            and 0 < position.max_profit_estimate < float("inf")
        ):
            tp_inr = min(tp_inr, 0.95 * position.max_profit_estimate)

        # Update dynamic SL modes
        if st.mode == SLTPMode.TRAILING_SL:
            if st.peak_pnl_pct > 0:
                candidate_sl_inr = (st.peak_pnl_pct - st.trail_pct) * reward_basis
                if candidate_sl_inr > active_sl_inr:
                    active_sl_inr = candidate_sl_inr
                    st.active_sl_pct = (
                        active_sl_inr / reward_basis if active_sl_inr >= 0 else active_sl_inr / risk_basis
                    )

        elif st.mode == SLTPMode.BREAKEVEN_TRAIL:
            if curr_reward_pct >= st.breakeven_trigger_pct:
                st.breakeven_armed = True
                if active_sl_inr < 0.0:
                    active_sl_inr = 0.0
                    st.active_sl_pct = 0.0
            if st.breakeven_armed:
                candidate_sl_inr = (st.peak_pnl_pct - st.trail_pct) * reward_basis
                if candidate_sl_inr > active_sl_inr:
                    active_sl_inr = candidate_sl_inr
                    st.active_sl_pct = active_sl_inr / reward_basis

        elif st.mode == SLTPMode.STEP_TRAIL:
            for trigger_pct, lock_pct in sorted(st.steps, key=lambda x: x[0]):
                if st.peak_pnl_pct >= trigger_pct:
                    locked_inr = lock_pct * reward_basis
                    if locked_inr > active_sl_inr:
                        active_sl_inr = locked_inr
                        st.active_sl_pct = lock_pct

        levels = {
            "pnl": round(pnl, 2),
            "active_sl_inr": round(active_sl_inr, 2),
            "tp_inr": round(tp_inr, 2) if tp_inr != float("inf") else None,
            "peak_pnl_pct": round(st.peak_pnl_pct * 100, 2),
        }

        # Check TP first if reached, else SL
        if pnl >= tp_inr:
            return True, f"TP_HIT ({st.preset_name})", levels

        if pnl <= active_sl_inr:
            if st.mode == SLTPMode.TRAILING_SL and active_sl_inr > initial_sl_inr:
                return True, f"TRAILING_SL_HIT ({st.preset_name})", levels
            if st.mode == SLTPMode.BREAKEVEN_TRAIL and st.breakeven_armed:
                return True, f"BREAKEVEN_TRAIL_SL_HIT ({st.preset_name})", levels
            if st.mode == SLTPMode.STEP_TRAIL and active_sl_inr > initial_sl_inr:
                return True, f"STEP_TRAIL_SL_HIT ({st.preset_name})", levels
            return True, f"SL_HIT ({st.preset_name})", levels

        return False, None, levels
