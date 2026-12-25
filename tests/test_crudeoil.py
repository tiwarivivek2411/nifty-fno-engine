import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.algorithms import ALGO_REGISTRY
from src.crudeoil_universe import CrudeOilUniverse


def test_crudeoil_universe_and_oi_flow_clv():
    records = [
        {"exch_seg": "MCX", "name": "CRUDEOIL", "instrumenttype": "FUTCOM", "symbol": "CRUDEOIL19JAN27FUT", "token": "1001", "expiry": "19JAN2027", "lotsize": "100", "strike": "0"},
        {"exch_seg": "MCX", "name": "CRUDEOIL", "instrumenttype": "OPTFUT", "symbol": "CRUDEOIL15JAN276000CE", "token": "2001", "expiry": "15JAN2027", "lotsize": "100", "strike": "600000.00"},
        {"exch_seg": "MCX", "name": "CRUDEOIL", "instrumenttype": "OPTFUT", "symbol": "CRUDEOIL15JAN276050CE", "token": "2002", "expiry": "15JAN2027", "lotsize": "100", "strike": "605000.00"},
        {"exch_seg": "MCX", "name": "CRUDEOIL", "instrumenttype": "OPTFUT", "symbol": "CRUDEOIL15JAN275950PE", "token": "2003", "expiry": "15JAN2027", "lotsize": "100", "strike": "595000.00"},
    ]
    u = CrudeOilUniverse()
    assert u.load_from_records(records) == 3
    fut = u.get_nearest_futures_contract()
    assert fut is not None and fut.symbol == "CRUDEOIL19JAN27FUT"
    ce_otm = u.resolve_option_contract(6000.0, "CE", strike_offset="OTM")
    assert ce_otm.symbol == "CRUDEOIL15JAN276050CE" and ce_otm.strike == 6050.0

    # Verify oi_flow_clv ignores live oi_delta and uses CLV branch
    algo = ALGO_REGISTRY["oi_flow_clv"]()
    for i in range(12):
        algo.on_data({"open": 24000 + i, "high": 24012 + i, "low": 23999 + i, "close": 24011 + i, "volume": 1000, "oi_delta": -5000})
    assert algo.generate_bias() == "BULLISH"
