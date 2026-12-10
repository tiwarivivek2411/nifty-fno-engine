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


def test_webhook_accepts_hedge_leg_ticks_and_spot_aliases_and_concurrency(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    cfg = _load_cfg()
    ledger = PaperTradeLedger(
        starting_balance=1_000_000.0,
        csv_path=str(tmp_path / "wh_hedge.csv"),
        jsonl_path=str(tmp_path / "wh_hedge.jsonl"),
        state_path=str(tmp_path / "wh_hedge_state.json"),
    )
    eng = StrategyFactory.build_engine(
        algo_name="supertrend",
        execution_mode="HEDGED_OPTION_SELL",
        sl_tp_preset="FIXED_15X",
        config=cfg,
        ledger=ledger,
        auto_square_off=False,
    )
    app = create_webhook_app(engines={"hs": eng}, interval="FIVE_MINUTE")
    client = app.test_client()

    # Open HEDGED_OPTION_SELL via spot alias NSE:NIFTY tick + signal
    r_spot = client.post("/webhook/tick", json={"symbol": "NSE:NIFTY", "ltp": 24000.0, "timestamp": "2025-03-24 10:00:00"})
    assert r_spot.status_code == 200
    assert r_spot.get_json()["engines"]["hs"]["spot"] == 24000.0

    r_sig = client.post(
        "/webhook/signal",
        json={
            "symbol": "NIFTY",
            "bias": "BULLISH",
            "spot_price": 24000.0,
            "option_quotes": {"NIFTY27MAR2523800PE": 60.0, "NIFTY27MAR2524000PE": 140.0},
            "timestamp": "2025-03-24 10:05:00",
        },
    )
    assert r_sig.status_code == 200
    assert len(eng.open_positions) == 1
    legs = eng.open_positions[0].legs
    hedge_sym = legs[0].contract.symbol
    main_sym = legs[1].contract.symbol

    # Both HEDGE leg and MAIN leg symbols must be valid & accepted by /webhook/tick!
    r_hedge = client.post("/webhook/tick", json={"symbol": hedge_sym, "exchange": "NFO", "ltp": 50.0})
    assert r_hedge.status_code == 200
    r_main = client.post("/webhook/tick", json={"symbol": main_sym, "exchange": "NFO", "ltp": 110.0})
    assert r_main.status_code == 200

    # Concurrent ticks should not raise or corrupt ledger
    def send_tick(i):
        c = app.test_client()
        return c.post(
            "/webhook/tick",
            json={"symbol": "NIFTY", "ltp": 24000.0 + i, "timestamp": "2025-03-24 10:06:00"},
        ).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = list(pool.map(send_tick, range(12)))
    assert all(s == 200 for s in statuses)

    # Leaderboard endpoint returns ranked engines
    r_lb = client.get("/leaderboard")
    assert r_lb.status_code == 200
    lb = r_lb.get_json()["leaderboard"]
    assert len(lb) == 1
    assert lb[0]["rank"] == 1
    assert lb[0]["strategy_key"] == "hs"


def test_webhook_multi_timeframe_tick_aggregation(tmp_path):
    cfg = _load_cfg()
    engines = StrategyFactory.generate_matrix(
        config=cfg,
        algo_names=["supertrend"],
        execution_modes=["PLAIN_OPTION_BUY"],
        sl_tp_presets=["FIXED_15X"],
        timeframes=["30s", "1m", "5m"],
        ledger_root=str(tmp_path / "mtf"),
        reset_ledgers=True,
    )
    app = create_webhook_app(engines=engines, interval="30s,1m,5m")
    client = app.test_client()

    r_h = client.get("/health").get_json()
    assert set(r_h["timeframes"]) == {"30s", "1m", "5m"}

    # Tick at 09:15:10 -> opens initial buckets
    r1 = client.post(
        "/webhook/tick",
        json={"symbol": "NIFTY", "ltp": 24000.0, "timestamp": "2025-03-24 09:15:10"},
    ).get_json()
    assert r1["completed_candles"] == {}

    # Tick at 09:15:35 -> closes 30s bucket only!
    r2 = client.post(
        "/webhook/tick",
        json={"symbol": "NIFTY", "ltp": 24010.0, "timestamp": "2025-03-24 09:15:35"},
    ).get_json()
    assert "30s" in r2["completed_candles"]
    assert "1m" not in r2["completed_candles"]

    # Tick at 09:16:05 -> closes 30s AND 1m, while 5m stays open
    r3 = client.post(
        "/webhook/tick",
        json={"symbol": "NIFTY", "ltp": 24020.0, "timestamp": "2025-03-24 09:16:05"},
    ).get_json()
    assert "30s" in r3["completed_candles"]
    assert "1m" in r3["completed_candles"]
    assert "5m" not in r3["completed_candles"]
