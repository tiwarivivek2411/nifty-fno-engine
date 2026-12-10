import argparse
import json
import os
import time
from typing import Dict

import pandas as pd
from dotenv import load_dotenv

from src.angel_client import AngelFNOClient
from src.backtester import NiftyFNOBacktester
from src.data_feed import (
    AngelNiftyWebSocketFeed,
    NiftyTickToCandleAggregator,
    WebhookDispatcher,
)
from src.models import ExecutionMode
from src.nifty_universe import NIFTY_SPOT_TOKEN, NiftyUniverse
from src.option_pricing import (
    black_scholes_price,
    estimate_hedged_sell_margin,
    estimate_naked_sell_margin,
)
from src.strategy_factory import StrategyFactory
from src.webhook_server import create_webhook_app


def load_config(path: str = "config/default_config.json") -> dict:
    with open(path, "r") as f:
        return json.load(f)


def build_angel_client_from_env(totp: str = None) -> AngelFNOClient:
    load_dotenv()
    api_key = os.getenv("ANGEL_API_KEY", "")
    client_code = os.getenv("ANGEL_CLIENT_CODE", "")
    password = os.getenv("ANGEL_PASSWORD", "")
    totp_secret = os.getenv("ANGEL_TOTP_SECRET", "")
    client = AngelFNOClient(
        api_key=api_key,
        client_code=client_code,
        password=password,
        totp_secret=totp_secret,
    )
    client.login_with_totp(totp_code=totp)
    return client


def build_engines_from_args(args, config: dict, angel_client=None, universe=None) -> Dict:
    algos = StrategyFactory.list_algorithms() if args.algo == "all" else [args.algo]
    modes = (
        StrategyFactory.list_execution_modes()
        if args.exec_mode == "all"
        else [args.exec_mode]
    )
    presets = (
        StrategyFactory.list_sl_tp_presets(config)
        if args.sl_tp == "all"
        else [args.sl_tp]
    )

    if len(algos) == 1 and len(modes) == 1 and len(presets) == 1:
        eng = StrategyFactory.build_engine(
            algo_name=algos[0],
            execution_mode=modes[0],
            sl_tp_preset=presets[0],
            config=config,
            universe=universe,
            angel_client=angel_client,
            strike_offset=args.strike_offset,
        )
        return {f"{algos[0]}__{modes[0]}__{presets[0]}": eng}

    return StrategyFactory.generate_matrix(
        config=config,
        algo_names=algos,
        execution_modes=modes,
        sl_tp_presets=presets,
        universe=universe,
        angel_client=angel_client,
        isolated_ledgers=True,
        strike_offset=args.strike_offset,
    )


def run_margin_demo(spot: float = 24000.0, config: dict = None) -> None:
    lot = int((config or {}).get("nifty", {}).get("lot_size", 75))
    t = 5.0 / 365.0
    short_strike = float(round(spot / 50) * 50)
    hedge_strike = short_strike - 200.0  # Bull Put Spread hedge 200 pts OTM
    short_px = black_scholes_price(spot, short_strike, t, "PE")
    hedge_px = black_scholes_price(spot, hedge_strike, t, "PE")
    naked = estimate_naked_sell_margin(spot, short_strike, "PE", lot, short_px)
    hedged = estimate_hedged_sell_margin(short_strike, hedge_strike, short_px, hedge_px, lot)
    print(f"NIFTY Spot={spot}, Lot={lot}")
    print(f"Leg 1 (BUY FIRST):  {hedge_strike} PE @ Rs {hedge_px}")
    print(f"Leg 2 (SELL SECOND): {short_strike} PE @ Rs {short_px}")
    print(f"Naked Sell Margin/Lot:  Rs {naked:,.2f}")
    print(f"Hedged Sell Margin/Lot: Rs {hedged['hedged_margin']:,.2f} (Saved Rs {naked - hedged['hedged_margin']:,.2f})")


def main():
    parser = argparse.ArgumentParser(description="NIFTY F&O Paper Trading & Webhook Engine")
    parser.add_argument(
        "--mode",
        choices=["webhook", "live", "backtest", "list-algos", "margin-demo"],
        default="webhook",
    )
    parser.add_argument("--config", default="config/default_config.json")
    parser.add_argument("--algo", default="supertrend", help="Algorithm name or 'all'")
    parser.add_argument(
        "--exec-mode",
        default="PLAIN_OPTION_BUY",
        help="PLAIN_OPTION_BUY | HEDGED_OPTION_BUY | HEDGED_OPTION_SELL | all",
    )
    parser.add_argument("--sl-tp", default="FIXED_15X", help="SL/TP preset or 'all'")
    parser.add_argument("--strike-offset", default="ATM")
    parser.add_argument("--totp", default=None, help="6-digit Angel One TOTP")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--csv", default=None, help="CSV path for offline NIFTY backtest")
    parser.add_argument("--from-date", default="2024-01-01 09:15")
    parser.add_argument("--to-date", default="2024-01-15 15:30")
    parser.add_argument("--interval", default="FIVE_MINUTE")
    args = parser.parse_args()

    config = load_config(args.config)

    if args.mode == "list-algos":
        print("Algorithms (10):", StrategyFactory.list_algorithms())
        print("Execution Modes (3):", StrategyFactory.list_execution_modes())
        print("SL/TP Presets (10x-20x):", StrategyFactory.list_sl_tp_presets(config))
        return

    if args.mode == "margin-demo":
        run_margin_demo(config=config)
        return

    if args.mode == "webhook":
        load_dotenv()
        engines = build_engines_from_args(args, config)
        app = create_webhook_app(
            engines=engines,
            webhook_secret=os.getenv("WEBHOOK_SECRET", ""),
            interval=args.interval,
        )
        host = args.host or config.get("webhook", {}).get("host", "127.0.0.1")
        port = args.port or int(config.get("webhook", {}).get("port", 5055))
        print(f"Starting NIFTY F&O Webhook Paper Server on http://{host}:{port}")
        print(f"Active Engines ({len(engines)}): {list(engines.keys())}")
        app.run(host=host, port=port)
        return

    if args.mode == "backtest":
        bt = NiftyFNOBacktester(config)
        if args.csv:
            df = pd.read_csv(args.csv)
        else:
            client = build_angel_client_from_env(totp=args.totp)
            df = client.fetch_historical_data(
                NIFTY_SPOT_TOKEN, args.interval, args.from_date, args.to_date, exchange="NSE"
            )
        algos = StrategyFactory.list_algorithms() if args.algo == "all" else [args.algo]
        modes = StrategyFactory.list_execution_modes() if args.exec_mode == "all" else [args.exec_mode]
        presets = StrategyFactory.list_sl_tp_presets(config) if args.sl_tp == "all" else [args.sl_tp]
        summary = bt.run_dataframe(df, algo_names=algos, execution_modes=modes, sl_tp_presets=presets)
        print(summary.head(20).to_string(index=False))
        return

    if args.mode == "live":
        load_dotenv()
        client = build_angel_client_from_env(totp=args.totp)
        universe = NiftyUniverse(
            lot_size=int(config["nifty"]["lot_size"]),
            strike_step=int(config["nifty"]["strike_step"]),
            expiry_weekday=int(config["nifty"]["expiry_weekday"]),
        )
        universe.load_scrip_master(download=True)
        engines = build_engines_from_args(args, config, angel_client=client, universe=universe)

        feed_holder = {"feed": None}

        def on_completed_candle(candle: dict):
            tokens_to_watch = []
            for eng in engines.values():
                eng.on_candle(candle)
                for pos in eng.open_positions:
                    for leg in pos.legs:
                        tokens_to_watch.append(leg.contract.token)
            if feed_holder["feed"] and tokens_to_watch:
                feed_holder["feed"].subscribe_fno_tokens(tokens_to_watch)

        agg = NiftyTickToCandleAggregator(interval=args.interval, on_candle=on_completed_candle)

        def on_spot_tick(ltp: float, raw: dict):
            for eng in engines.values():
                eng.on_tick(ltp)
            agg.process_tick(ltp)

        def on_fno_tick(symbol: str, ltp: float, raw: dict):
            for eng in engines.values():
                eng.quote_provider.update_quote(symbol, ltp)
                if eng.last_spot > 0:
                    eng.on_tick(eng.last_spot)

        dispatcher_url = os.getenv("WEBHOOK_DISPATCH_URL", "").strip()
        dispatcher = (
            WebhookDispatcher(dispatcher_url, secret=os.getenv("WEBHOOK_SECRET", ""))
            if dispatcher_url
            else None
        )
        feed = AngelNiftyWebSocketFeed(
            angel_client=client,
            universe=universe,
            on_spot_tick=on_spot_tick,
            on_fno_tick=on_fno_tick,
            webhook_dispatcher=dispatcher,
        )
        feed_holder["feed"] = feed
        if not feed.start():
            print("Failed to start Angel WebSocket feed.")
            return
        print("Live NIFTY F&O Paper Trading running. Press Ctrl+C to square-off & exit.")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            feed.stop()
            for eng in engines.values():
                eng.square_off_all("SHUTDOWN_SQUAREOFF")


if __name__ == "__main__":
    main()
