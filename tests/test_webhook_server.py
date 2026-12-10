import json

from src.paper_ledger import PaperTradeLedger
from src.strategy_factory import StrategyFactory
from src.webhook_server import create_webhook_app


def _load_cfg():
    with open("config/default_config.json", "r") as f:
        return json.load(f)


def test_webhook_server_nifty_only_auth_and_paper_trade_flow(tmp_path):
    cfg = _load_cfg()
    ledger = PaperTradeLedger(
        starting_balance=1_000_000.0,
        csv_path=str(tmp_path / "wh.csv"),
        jsonl_path=str(tmp_path / "wh.jsonl"),
        state_path=str(tmp_path / "wh_state.json"),
    )
    eng = StrategyFactory.build_engine(
        algo_name="supertrend",
        execution_mode="PLAIN_OPTION_BUY",
        sl_tp_preset="FIXED_10X",
        config=cfg,
        ledger=ledger,
        auto_square_off=False,
    )
    app = create_webhook_app(
        engines={"main": eng},
        webhook_secret="my_secret_123",
        interval="FIVE_MINUTE",
    )
    client = app.test_client()

    # 1. Health check
    r = client.get("/health")
    assert r.status_code == 200
    assert r.get_json()["universe"] == "NIFTY_FNO_ONLY"

    # 2. Unauthorized webhook blocked
    r = client.post("/webhook/tick", json={"symbol": "NIFTY", "ltp": 24000})
    assert r.status_code == 401

    # 3. Non-NIFTY symbols rejected even with valid secret
    hdrs = {"X-Webhook-Secret": "my_secret_123"}
    for bad in [
        {"symbol": "BANKNIFTY27MAR2550000CE", "exchange": "NFO", "ltp": 200},
        {"symbol": "FINNIFTY27MAR2521000PE", "exchange": "NFO", "ltp": 120},
        {"symbol": "SBIN-EQ", "token": "3045", "exchange": "NSE", "ltp": 800},
    ]:
        r_bad = client.post("/webhook/tick", json=bad, headers=hdrs)
        assert r_bad.status_code == 400

    # 4. Send BULLISH webhook signal for NIFTY -> opens paper trade <= 5% of 10L
    r_sig = client.post(
        "/webhook/signal",
        json={
            "symbol": "NIFTY",
            "bias": "BULLISH",
            "spot_price": 24000.0,
            "expiry": "27MAR2025",
            "option_quotes": {"NIFTY27MAR202524000CE": 150.0, "NIFTY27MAR2524000CE": 150.0},
            "timestamp": "2025-03-24 10:05:00",
        },
        headers=hdrs,
    )
    assert r_sig.status_code == 200
    assert r_sig.get_json()["engines"]["main"]["opened"] is not None
    assert len(eng.open_positions) == 1
    opt_sym = eng.open_positions[0].legs[0].contract.symbol

    # 5. Send favorable option quote tick (+50% > +40% TP) -> confirms TP exit & profit in CSV!
    r_tick = client.post(
        "/webhook/tick",
        json={
            "symbol": opt_sym,
            "exchange": "NFO",
            "ltp": 225.0,
            "spot_price": 24120.0,
            "timestamp": "2025-03-24 10:25:00",
        },
        headers=hdrs,
    )
    assert r_tick.status_code == 200
    assert len(eng.open_positions) == 0

    r_pnl = client.get("/pnl")
    pnl_data = r_pnl.get_json()["main"]
    assert pnl_data["realized_pnl"] > 0
    assert pnl_data["account_value"] > 1_000_000.0

    r_trades = client.get("/paper-trades")
    assert len(r_trades.get_json()["main"]) == 2  # ENTRY + EXIT
