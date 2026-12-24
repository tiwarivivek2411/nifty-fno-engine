import math
from datetime import datetime
from typing import Dict, Optional


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def years_to_expiry(expiry_str: Optional[str], current_dt: Optional[datetime] = None) -> float:
    """Computes annualized time to expiry with a 30-minute minimum floor."""
    min_years = 30.0 / (365.0 * 24.0 * 60.0)
    if not expiry_str:
        return 4.0 / 365.0

    ref = current_dt or datetime.now()
    exp_dt = None
    for fmt in ("%d%b%Y", "%d%b%y", "%Y-%m-%d"):
        try:
            exp_dt = datetime.strptime(expiry_str.strip().upper(), fmt).replace(hour=15, minute=30)
            break
        except ValueError:
            continue

    if exp_dt is None:
        return 4.0 / 365.0

    diff_seconds = (exp_dt - ref).total_seconds()
    return max(min_years, diff_seconds / (365.0 * 24.0 * 3600.0))


def black_scholes_price(
    spot: float,
    strike: float,
    time_years: float,
    option_type: str,
    iv: float = 0.14,
    rate: float = 0.065,
) -> float:
    """Pure-Python Black-Scholes European option price (NIFTY options are European)."""
    if spot <= 0 or strike <= 0:
        return 0.05
    t = max(time_years, 1e-5)
    sigma = max(iv, 0.01)
    sqrt_t = math.sqrt(t)

    d1 = (math.log(spot / strike) + (rate + 0.5 * sigma * sigma) * t) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t

    opt = option_type.upper()
    if opt == "CE":
        price = spot * _norm_cdf(d1) - strike * math.exp(-rate * t) * _norm_cdf(d2)
    elif opt == "PE":
        price = strike * math.exp(-rate * t) * _norm_cdf(-d2) - spot * _norm_cdf(-d1)
    else:
        price = spot - strike

    return round(max(0.05, price), 2)


def black_scholes_greeks(
    spot: float,
    strike: float,
    time_years: float,
    option_type: str,
    iv: float = 0.14,
    rate: float = 0.065,
) -> Dict[str, float]:
    t = max(time_years, 1e-5)
    sigma = max(iv, 0.01)
    sqrt_t = math.sqrt(t)
    d1 = (math.log(spot / strike) + (rate + 0.5 * sigma * sigma) * t) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t

    opt = option_type.upper()
    pdf_d1 = _norm_pdf(d1)
    gamma = pdf_d1 / (spot * sigma * sqrt_t)
    vega = spot * pdf_d1 * sqrt_t / 100.0

    if opt == "CE":
        delta = _norm_cdf(d1)
        theta = (-(spot * pdf_d1 * sigma) / (2 * sqrt_t) - rate * strike * math.exp(-rate * t) * _norm_cdf(d2)) / 365.0
    else:
        delta = _norm_cdf(d1) - 1.0
        theta = (-(spot * pdf_d1 * sigma) / (2 * sqrt_t) + rate * strike * math.exp(-rate * t) * _norm_cdf(-d2)) / 365.0

    return {
        "price": black_scholes_price(spot, strike, t, opt, iv=sigma, rate=rate),
        "delta": round(delta, 4),
        "gamma": round(gamma, 6),
        "theta": round(theta, 4),
        "vega": round(vega, 4),
    }


def estimate_naked_sell_margin(
    spot: float,
    strike: float,
    option_type: str,
    qty: int,
    option_price: float = 0.0,
) -> float:
    """
    Approximates NSE SPAN + Exposure margin (~13%-15% of contract notional) for a naked short NIFTY option.
    At NIFTY 24,000 and lot_size 75, notional = 18,00,000 -> ~2.1L-2.5L naked (or ~1.35L-1.8L for far OTM).
    """
    notional = spot * qty
    otm_distance = 0.0
    if option_type.upper() == "CE":
        otm_distance = max(0.0, strike - spot)
    else:
        otm_distance = max(0.0, spot - strike)

    otm_discount = min(0.35, (otm_distance / max(spot, 1.0)) * 5.0)
    span_plus_exposure = notional * (0.14 * (1.0 - otm_discount))
    return round(max(span_plus_exposure, option_price * qty * 2.0), 2)


def estimate_hedged_sell_margin(
    short_strike: float,
    long_strike: float,
    short_price: float,
    long_price: float,
    qty: int,
    min_margin_per_lot: float = 50000.0,
) -> Dict[str, float]:
    """
    In India (NSE/SEBI), buying a protective OTM option BEFORE selling an option
    caps max loss to the strike spread width and enforces a realistic Rs 50,000/lot floor.
    """
    spread_width = abs(short_strike - long_strike)
    net_credit_per_unit = max(0.0, short_price - long_price)
    max_loss = max(0.0, spread_width - net_credit_per_unit) * qty
    long_hedge_cost = long_price * qty
    # Residual NSE ELM/slippage buffer (~5% of spread notional) + Rs 50,000/lot floor
    residual_buffer = spread_width * qty * 0.05
    hedged_margin = round(max(max_loss + residual_buffer, long_hedge_cost + residual_buffer, float(min_margin_per_lot)), 2)
    max_profit = round(net_credit_per_unit * qty, 2)
    return {
        "hedged_margin": hedged_margin,
        "max_loss": round(max_loss, 2),
        "max_profit": max_profit,
        "long_hedge_cost": round(long_hedge_cost, 2),
        "net_credit": round(net_credit_per_unit * qty, 2),
    }


def estimate_hedged_buy_capital(
    long_strike: float,
    short_strike: float,
    long_price: float,
    short_price: float,
    qty: int,
    min_margin_per_lot: float = 40000.0,
) -> Dict[str, float]:
    """
    Debit Spread (Bull Call Spread / Bear Put Spread):
    Long leg is bought FIRST, short OTM leg is sold SECOND.
    Capital required enforces a realistic India NSE broker margin floor
    (default Rs 40,000/lot) so compounding scales naturally at capital / 40k.
    """
    spread_width = abs(short_strike - long_strike)
    net_debit_per_unit = max(0.05, long_price - short_price)
    net_debit = net_debit_per_unit * qty
    residual_buffer = net_debit * 0.05
    # Realistic NSE broker margin floor (~Rs 40,000 per lot)
    min_spread_margin = max(spread_width * qty * 0.05, long_price * qty * 0.25, float(min_margin_per_lot))
    total_capital = round(max(net_debit + residual_buffer, min_spread_margin), 2)
    max_profit = round(max(0.0, spread_width - net_debit_per_unit) * qty, 2)
    return {
        "capital_required": total_capital,
        "net_debit": round(net_debit, 2),
        "max_loss": round(net_debit, 2),
        "max_profit": max_profit,
    }
