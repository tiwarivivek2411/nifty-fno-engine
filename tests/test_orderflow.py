from datetime import datetime

from src.algorithms import (
    CVDDivergenceAlgo,
    DeltaSurgeAlgo,
    OIFlowAlgo,
    OrderbookImbalanceAlgo,
)
from src.data_feed import NiftyTickToCandleAggregator
from src.orderflow import OrderflowTracker


def test_orderflow_tracker_multi_channel_directional_bias():
    tracker = OrderflowTracker()
    tracker.register_channel("1m")
    tracker.register_channel("5m")

    # Initial baseline ticks
    tracker.on_tick("101", "CE", ltp=100.0, cum_volume=1000, buy_qty=500, sell_qty=300, open_interest=10000)
    tracker.on_tick("102", "PE", ltp=100.0, cum_volume=1000, buy_qty=300, sell_qty=500, open_interest=10000)

    # Bullish move: CE price & volume uptick + PE OI buildup (put writing)
    tracker.on_tick("101", "CE", ltp=105.0, last_traded_qty=150, cum_volume=1150, buy_qty=900, sell_qty=200, open_interest=9800)
    tracker.on_tick("102", "PE", ltp=96.0, last_traded_qty=120, cum_volume=1120, buy_qty=200, sell_qty=800, open_interest=10500)

    snap_1m = tracker.snapshot_and_reset("1m")
    assert snap_1m["delta"] > 0
    assert snap_1m["imbalance"] > 0
    assert snap_1m["oi_delta"] > 0

    # 1m reset shouldn't wipe 5m channel
    snap_5m = tracker.snapshot_and_reset("5m")
    assert snap_5m["delta"] == snap_1m["delta"]
    assert tracker.snapshot_and_reset("1m")["delta"] == 0.0


def test_candle_aggregator_attaches_orderflow_snapshot():
    tracker = OrderflowTracker()
    tracker.register_channel("1m")
    tracker.on_tick("101", "CE", ltp=100.0, cum_volume=500, buy_qty=400, sell_qty=200)
    tracker.on_tick("101", "CE", ltp=104.0, last_traded_qty=75, cum_volume=575, buy_qty=800, sell_qty=200)

    completed = []
    agg = NiftyTickToCandleAggregator(
        interval="1m",
        on_candle=completed.append,
        orderflow_provider=lambda: tracker.snapshot_and_reset("1m"),
    )
    agg.process_tick(25000.0, ts=datetime(2026, 12, 24, 10, 0, 10))
    agg.process_tick(25015.0, ts=datetime(2026, 12, 24, 10, 1, 0))

    assert len(completed) == 1
    assert completed[0]["delta"] > 0
    assert completed[0]["imbalance"] > 0


def _feed_series(algo, count: int, bullish: bool = True):
    price = 25000.0
    for i in range(count):
        step = 12.0 if bullish else -12.0
        # Give realistic variance before a final strong surge on the last bar
        delta = (200.0 + (i % 5) * 30.0) if bullish else -(200.0 + (i % 5) * 30.0)
        if i == count - 1:
            delta *= 6.0
        imb = 0.65 if bullish else -0.65
        oi_d = 500.0 if bullish else -500.0
        o = price
        c = price + step
        h = max(o, c) + 4.0
        l = min(o, c) - 4.0
        algo.on_data(
            {
                "timestamp": f"2026-12-24 10:{i:02d}:00",
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": 1000.0,
                "delta": delta,
                "imbalance": imb,
                "oi_delta": oi_d,
            }
        )
        price = c


def test_orderflow_algorithms_directional_signals():
    for cls in (CVDDivergenceAlgo, OrderbookImbalanceAlgo, DeltaSurgeAlgo, OIFlowAlgo):
        bull = cls()
        _feed_series(bull, 25, bullish=True)
        assert bull.generate_bias() == "BULLISH", f"{cls.__name__} expected BULLISH"

        bear = cls()
        _feed_series(bear, 25, bullish=False)
        assert bear.generate_bias() == "BEARISH", f"{cls.__name__} expected BEARISH"


def test_orderflow_1lakh_mode_config_and_cli_helpers():
    from main import _split_csv_arg, load_config, parse_capital_arg
    from src.models import ExecutionMode
    from src.risk_manager import RiskManager
    from src.strategy_factory import StrategyFactory

    cfg = load_config("config/orderflow_1lakh.json")
    assert cfg["account"]["starting_balance"] == 100000.0
    assert cfg["account"]["ledger_root"] == "data/paper_trades/matrix_orderflow_1L"
    assert "FIXED_15X" in cfg["risk_management"]["sl_tp_presets"]

    assert parse_capital_arg("1lakh") == 100000.0
    assert parse_capital_arg("1L") == 100000.0
    assert parse_capital_arg("100000") == 100000.0

    algos = _split_csv_arg("orderflow", StrategyFactory.list_algorithms())
    assert algos == ["cvd_divergence", "delta_surge", "oi_flow", "orderbook_imbalance"]

    rm = RiskManager(cfg)
    # 1 lot (65 qty * Rs 150 = Rs 9,750) fits within 25% plain_buy budget (Rs 25,000) on 1L capital
    sizing = rm.calculate_lots(9750.0, ExecutionMode.PLAIN_OPTION_BUY, 100000.0, 100000.0)
    assert sizing["lots"] >= 1


def test_orderflow_and_1lakh_leaderboard_routes():
    from main import load_config
    from src.strategy_factory import StrategyFactory
    from src.webhook_server import create_webhook_app

    cfg_10l = load_config("config/default_config.json")
    cfg_1l = load_config("config/orderflow_1lakh.json")
    eng_std = StrategyFactory.build_engine(
        "supertrend", "PLAIN_OPTION_BUY", "FIXED_15X", cfg_10l, restore_state=False
    )
    eng_of = StrategyFactory.build_engine(
        "cvd_divergence", "PLAIN_OPTION_BUY", "FIXED_15X", cfg_1l, restore_state=False
    )
    engines = {
        "supertrend__PLAIN_OPTION_BUY__FIXED_15X": eng_std,
        "cvd_divergence__PLAIN_OPTION_BUY__FIXED_15X": eng_of,
    }
    app = create_webhook_app(engines)
    client = app.test_client()

    r_of = client.get("/leaderboard?algo=orderflow").get_json()["leaderboard"]
    assert len(r_of) == 1
    assert r_of[0]["strategy_key"].startswith("cvd_divergence")

    r_1l = client.get("/leaderboard?capital=100000").get_json()["leaderboard"]
    assert len(r_1l) == 1
    assert r_1l[0]["starting_balance"] == 100000.0

    assert client.get("/leaderboard/orderflow").status_code == 200
    assert client.get("/leaderboard/1lakh").status_code == 200


def test_algo_capital_pool_caps_total_open_margin():
    from src.models import ExecutionMode
    from src.risk_manager import AlgoCapitalPool, RiskManager

    pool = AlgoCapitalPool(1_000_000.0)
    rm = RiskManager({"account": {"starting_balance": 1_000_000.0, "hedged_trade_max_pct": 0.60}})

    # Trade 1 locks 6L -> fits inside 10L pool
    s1 = rm.calculate_lots(600_000.0, ExecutionMode.HEDGED_OPTION_SELL, 1_000_000.0, pool.available_for("cvd_divergence"))
    assert s1["lots"] == 1
    pool.reserve("cvd_divergence", "POS-1", 600_000.0)
    assert pool.available_for("cvd_divergence") == 400_000.0

    # Trade 2 requiring 6L across same algo cannot open because only 4L remains
    s2 = rm.calculate_lots(600_000.0, ExecutionMode.HEDGED_OPTION_SELL, 1_000_000.0, pool.available_for("cvd_divergence"))
    assert s2["lots"] == 0

    # Once POS-1 closes, 6L is released and a new 6L trade can open
    pool.release("cvd_divergence", "POS-1")
    s3 = rm.calculate_lots(600_000.0, ExecutionMode.HEDGED_OPTION_SELL, 1_000_000.0, pool.available_for("cvd_divergence"))
    assert s3["lots"] == 1


def test_per_algo_1lakh_pool_in_orderflow_1lakh_config():
    from main import load_config
    from src.strategy_factory import StrategyFactory

    cfg = load_config("config/orderflow_1lakh.json")
    assert cfg["account"]["global_capital_pool"] is False
    engines = StrategyFactory.generate_matrix(
        config=cfg,
        algo_names=["cvd_divergence", "vwap_intraday"],
        execution_modes=["PLAIN_OPTION_BUY"],
        sl_tp_presets=["FIXED_15X"],
        timeframes=["5m", "15m"],
        restore_state=False,
    )
    e_cvd_5m = engines["cvd_divergence__PLAIN_OPTION_BUY__FIXED_15X__5m"]
    e_cvd_15m = engines["cvd_divergence__PLAIN_OPTION_BUY__FIXED_15X__15m"]
    e_vwap_5m = engines["vwap_intraday__PLAIN_OPTION_BUY__FIXED_15X__5m"]
    assert e_cvd_5m.capital_pool is e_vwap_5m.capital_pool
    assert e_cvd_5m.algo_key == "cvd_divergence"
    assert e_cvd_15m.algo_key == "cvd_divergence"
    assert e_vwap_5m.algo_key == "vwap_intraday"
    e_cvd_5m.capital_pool.reserve("cvd_divergence", "P1", 85_000.0)
    assert e_cvd_15m.capital_pool.available_for("cvd_divergence") == 15_000.0
    assert e_vwap_5m.capital_pool.available_for("vwap_intraday") == 100_000.0
