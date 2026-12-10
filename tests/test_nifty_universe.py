from datetime import datetime

from src.nifty_universe import (
    NIFTY_SPOT_TOKEN,
    NiftyUniverse,
    is_valid_nifty_fno_symbol,
    validate_nifty_payload,
)


def test_strict_nifty_only_symbol_validation():
    assert is_valid_nifty_fno_symbol("NIFTY27MAR2524000CE", exchange="NFO")
    assert is_valid_nifty_fno_symbol("NIFTY27MAR2524000PE", exchange="NFO")
    assert is_valid_nifty_fno_symbol("NIFTY27MAR25FUT", exchange="NFO")
    assert is_valid_nifty_fno_symbol("NIFTY", exchange="NSE")
    assert is_valid_nifty_fno_symbol("NIFTY 50", exchange="NSE")

    # Reject non-NIFTY indices & equities
    assert not is_valid_nifty_fno_symbol("BANKNIFTY27MAR2548000CE", exchange="NFO")
    assert not is_valid_nifty_fno_symbol("FINNIFTY27MAR2521000CE", exchange="NFO")
    assert not is_valid_nifty_fno_symbol("MIDCPNIFTY27MAR2511000PE", exchange="NFO")
    assert not is_valid_nifty_fno_symbol("NIFTYNXT5027MAR2560000CE", exchange="NFO")
    assert not is_valid_nifty_fno_symbol("SBIN-EQ", exchange="NSE")
    assert not is_valid_nifty_fno_symbol("RELIANCE27MAR25FUT", exchange="NFO")
    assert not is_valid_nifty_fno_symbol("NIFTY27MAR2524000CE", exchange="BSE")


def test_validate_nifty_payload():
    ok, _ = validate_nifty_payload({"symbol": "NIFTY", "token": NIFTY_SPOT_TOKEN, "exchange": "NSE"})
    assert ok

    ok_opt, _ = validate_nifty_payload({"symbol": "NIFTY27MAR2524500CE", "exchange": "NFO"})
    assert ok_opt

    ok_bad, reason = validate_nifty_payload({"symbol": "BANKNIFTY27MAR2550000CE", "exchange": "NFO"})
    assert not ok_bad
    assert "Only NIFTY" in reason

    ok_bad_eq, _ = validate_nifty_payload({"symbol": "SBIN-EQ", "token": "3045", "exchange": "NSE"})
    assert not ok_bad_eq


def test_scrip_master_loading_and_strike_resolution():
    universe = NiftyUniverse(lot_size=75, strike_step=50)
    records = [
        {
            "token": "111",
            "symbol": "NIFTY27MAR2524000CE",
            "name": "NIFTY",
            "expiry": "27MAR2025",
            "strike": "2400000.000000",
            "lotsize": "75",
            "instrumenttype": "OPTIDX",
            "exch_seg": "NFO",
        },
        {
            "token": "112",
            "symbol": "NIFTY27MAR2524200CE",
            "name": "NIFTY",
            "expiry": "27MAR2025",
            "strike": "2420000.000000",
            "lotsize": "75",
            "instrumenttype": "OPTIDX",
            "exch_seg": "NFO",
        },
        {
            "token": "999",
            "symbol": "BANKNIFTY27MAR2550000CE",
            "name": "BANKNIFTY",
            "expiry": "27MAR2025",
            "strike": "5000000.000000",
            "lotsize": "15",
            "instrumenttype": "OPTIDX",
            "exch_seg": "NFO",
        },
    ]
    count = universe.load_from_records(records)
    assert count == 2
    assert "BANKNIFTY27MAR2550000CE" not in universe.contracts

    atm = universe.resolve_option_contract(24010.0, "CE", strike_offset="ATM", ref_date=datetime(2025, 3, 20))
    assert atm.symbol == "NIFTY27MAR2524000CE"
    assert atm.strike == 24000.0
    assert atm.token == "111"

    otm4 = universe.resolve_option_contract(24010.0, "CE", strike_offset="OTM4", ref_date=datetime(2025, 3, 20))
    assert otm4.symbol == "NIFTY27MAR2524200CE"
    assert otm4.strike == 24200.0

    # Passing 4-digit expiry string against scrip master or synthetic fallback still yields valid 2-digit symbol
    matched = universe.resolve_option_contract(24010.0, "CE", strike_offset="ATM", expiry="27MAR25")
    assert matched.token == "111"

    syn_universe = NiftyUniverse(lot_size=75, strike_step=50)
    syn = syn_universe.resolve_option_contract(24010.0, "PE", strike_offset="OTM2", expiry="27MAR2025")
    assert syn.symbol == "NIFTY27MAR2523900PE"
    assert syn.expiry == "27MAR2025"
    assert is_valid_nifty_fno_symbol(syn.symbol, exchange="NFO")
