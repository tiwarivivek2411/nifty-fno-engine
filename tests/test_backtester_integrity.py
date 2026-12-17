from datetime import datetime
import json

import pandas as pd
import pytest

from src.backtester import NiftyFNOBacktester
from src.execution_modes import ExecutionPlanBuilder, MissingOptionQuoteError, QuoteProvider
from src.models import ExecutionMode, OptionContract
from src.nifty_universe import NiftyUniverse
from src.option_pricing import estimate_hedged_buy_capital


def _load_cfg():
    with open("config/default_config.json", "r") as f:
        return json.load(f)


class _DummyAngelClient:
    def __init__(self):
        self.session_data = {"jwtToken": "dummy"}
        self.ltp_calls = 0
        self.margin_calls = 0

    def get_ltp(self, exchange, symbol, token):
        self.ltp_calls += 1
        return 999.0

    def get_basket_margin(self, positions):
        self.margin_calls += 1
        return 25000.0

    def fetch_historical_data(self, *args, **kwargs):
        return pd.DataFrame()


def test_quote_provider_backtest_mode_never_calls_get_ltp_or_poisons_live_quotes():
    client = _DummyAngelClient()
    qp = QuoteProvider(angel_client=client, allow_ltp_fallback=False)
    contract = OptionContract(
        symbol="NIFTY15DEC2625500CE",
        token="10001",
        strike=25500.0,
        option_type="CE",
        expiry="15DEC2026",
        lot_size=65,
    )
    # With no historical candle and allow_ltp_fallback=False, must NOT call get_ltp or populate live_quotes
    px = qp.get_option_price(contract, spot_price=25500.0, current_dt=datetime(2026, 12, 1, 10, 5))
    assert px is None
    assert client.ltp_calls == 0
    assert "NIFTY15DEC2625500CE" not in qp.live_quotes


def test_quote_provider_same_day_forward_fill_bounded():
    qp = QuoteProvider(allow_ltp_fallback=False)
    df = pd.DataFrame(
        [
            {"timestamp": "2026-12-01 10:00:00", "close": 120.5},
            {"timestamp": "2026-12-02 09:15:00", "close": 140.0},
        ]
    )
    qp.load_option_candles("NIFTY15DEC2625500CE", "10001", df)
    contract = OptionContract(
        symbol="NIFTY15DEC2625500CE",
        token="10001",
        strike=25500.0,
        option_type="CE",
        expiry="15DEC2026",
        lot_size=65,
    )
    # Exact match
    assert qp.get_option_price(contract, current_dt=datetime(2026, 12, 1, 10, 0)) == 120.5
    # 5 min later on same day -> forward-fills cleanly
    assert qp.get_option_price(contract, current_dt=datetime(2026, 12, 1, 10, 5)) == 120.5
    # 20 min later -> exceeds 15-min bound -> None
    assert qp.get_option_price(contract, current_dt=datetime(2026, 12, 1, 10, 20)) is None
    # Before first candle on Dec 2 -> must NOT forward-fill from Dec 1
    assert qp.get_option_price(contract, current_dt=datetime(2026, 12, 2, 9, 14)) is None


def test_hedged_buy_rejects_inverted_spread_and_enforces_margin_floor():
    cap = estimate_hedged_buy_capital(
        long_strike=25500.0,
        short_strike=25700.0,
        long_price=100.0,
        short_price=99.5,
        qty=65,
    )
    # 200 * 65 * 0.05 = 650, 100 * 65 * 0.25 = 1625 -> must not collapse to Rs 34
    assert cap["capital_required"] >= 1625.0

    cfg = _load_cfg()
    u = NiftyUniverse(lot_size=65, strike_step=50, expiry_weekday=1)
    qp = QuoteProvider(allow_ltp_fallback=False)
    qp.update_quote("NIFTY15DEC2625500CE", 90.0)
    qp.update_quote("NIFTY15DEC2625700CE", 95.0)  # inverted!
    builder = ExecutionPlanBuilder(universe=u, quote_provider=qp, config=cfg, use_broker_margin=False)
    with pytest.raises(MissingOptionQuoteError, match="Inverted/illiquid debit spread"):
        builder.build_trade_spec(
            bias="BULLISH",
            execution_mode=ExecutionMode.HEDGED_OPTION_BUY,
            spot_price=25500.0,
            current_dt=datetime(2026, 12, 10, 10, 0),
        )


def test_backtester_disables_broker_margin_network_calls(tmp_path):
    cfg = _load_cfg()
    client = _DummyAngelClient()
    u = NiftyUniverse(lot_size=65, strike_step=50, expiry_weekday=1)
    qp = QuoteProvider(angel_client=client, allow_ltp_fallback=False)

    rows = []
    q_rows = []
    base = datetime(2026, 12, 1, 9, 15)
    for i in range(30):
        ts = (base + pd.Timedelta(minutes=5 * i)).strftime("%Y-%m-%d %H:%M:%S")
        px = 25500.0 + i * 5.0
        rows.append({"timestamp": ts, "open": px - 2, "high": px + 5, "low": px - 5, "close": px, "volume": 1000})
        for s in range(25200, 26000, 50):
            sym_c = f"NIFTY03DEC26{s}CE"
            sym_p = f"NIFTY03DEC26{s}PE"
            q_rows.append({"timestamp": ts, "symbol": sym_c, "close": max(5.0, 25600 - s + 100.0)})
            q_rows.append({"timestamp": ts, "symbol": sym_p, "close": max(5.0, s - 25400 + 100.0)})

    bt = NiftyFNOBacktester(cfg)
    summary = bt.run_dataframe(
        df=pd.DataFrame(rows),
        algo_names=["supertrend"],
        execution_modes=["HEDGED_OPTION_SELL", "HEDGED_OPTION_BUY"],
        sl_tp_presets=["FIXED_15X"],
        timeframes=["5m"],
        report_dir=str(tmp_path / "bt"),
        universe=u,
        quote_provider=qp,
        angel_client=client,
        quotes_df=pd.DataFrame(q_rows),
    )
    assert len(summary) == 2
    assert client.margin_calls == 0
    assert client.ltp_calls == 0
