from datetime import datetime
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.execution_modes import QuoteProvider
from src.expired_options_loader import load_expired_options_csv
from src.nifty_universe import NiftyUniverse


def test_load_expired_options_csv_into_universe_and_quote_provider(tmp_path):
    csv_file = tmp_path / "expired_nifty.csv"
    csv_file.write_text(
        "timestamp,expiry,strike,option_type,close\n"
        "2026-10-01 09:15:00,2026-10-01,25000,CE,112.50\n"
        "2026-10-01 09:16:00,2026-10-01,25000,CE,118.25\n"
        "2026-10-01 09:15:00,2026-10-01,25000,PE,95.00\n",
        encoding="utf-8",
    )

    u = NiftyUniverse(lot_size=75, strike_step=50, expiry_weekday=3)
    qp = QuoteProvider(allow_ltp_fallback=False)
    count = load_expired_options_csv(str(csv_file), u, qp, lot_size=75)
    assert count == 6

    ce = u.contracts["NIFTY01OCT2625000CE"]
    assert ce.strike == 25000.0 and ce.option_type == "CE"
    assert qp.get_option_price(ce, current_dt=datetime(2026, 10, 1, 9, 16)) == 118.25
