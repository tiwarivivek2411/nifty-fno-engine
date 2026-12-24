import argparse
import json
import os
import threading
import time
from datetime import date, datetime, time as dt_time, timedelta
from typing import Dict, Optional

import pandas as pd
from dotenv import load_dotenv

from src.angel_client import AngelFNOClient
from src.battery_monitor import BatteryMonitor
from src.backtester import NiftyFNOBacktester
from src.data_feed import (
    AngelNiftyWebSocketFeed,
    NiftyTickToCandleAggregator,
    WebhookDispatcher,
    parse_timeframe,
    parse_timeframe_list,
    resample_ohlc_dataframe,
)
from src.feed_watchdog import FeedWatchdog
from src.market_calendar import is_trading_day
from src.nifty_universe import NIFTY_SPOT_TOKEN, NiftyUniverse
from src.option_pricing import (
    estimate_hedged_sell_margin,
    estimate_naked_sell_margin,
)
from src.daily_summary import format_telegram_digest, generate_daily_algo_summary
from src.orderflow import OrderflowTracker
from src.orderflow_alerts import ORDERFLOW_ALGO_KEYS, OrderflowTelegramNotifier
from src.strategy_factory import StrategyFactory
from src.totp_notifier import TotpNotificationConfig, TotpNotifier, wait_for_remote_totp
from src.webhook_server import create_webhook_app


def _deep_merge(base: dict, override: dict) -> dict:
    merged = dict(base)
    for k, v in override.items():
        if k == "extends":
            continue
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def load_config(path: str = "config/default_config.json") -> dict:
    with open(path, "r") as f:
        data = json.load(f)
    extends = data.get("extends")
    if extends:
        parent_path = os.path.join(os.path.dirname(path), extends)
        parent = load_config(parent_path)
        return _deep_merge(parent, data)
    return data


def parse_capital_arg(val: Optional[str]) -> Optional[float]:
    raw = str(val or "").strip().lower().replace(",", "").replace("_", "")
    if not raw:
        return None
    if raw.endswith("lakh") or raw.endswith("lakhs"):
        num = raw.replace("lakhs", "").replace("lakh", "").strip()
        return float(num) * 100_000.0
    if raw.endswith("l"):
        return float(raw[:-1].strip()) * 100_000.0
    return float(raw)


def load_angel_credentials(cred_config_path: Optional[str] = None) -> Dict[str, str]:
    """
    Loads Angel SmartAPI credentials from `.env` (supporting both `ANGEL_*` and the
    equity repo's `SMART_API_KEY` / `CLIENT_CODE` / `CLIENT_PASSWORD` / `TOTP_SECRET`)
    with optional fallback to `config.json` `credentials`.
    """
    load_dotenv()
    cfg_creds: dict = {}
    for candidate in ([cred_config_path] if cred_config_path else ["config.json", "config/credentials.json"]):
        if candidate and os.path.exists(candidate):
            try:
                with open(candidate, "r") as f:
                    cfg_creds = json.load(f).get("credentials", {}) or {}
                break
            except Exception:
                pass

    api_key = (
        os.getenv("ANGEL_API_KEY")
        or os.getenv("SMART_API_KEY")
        or cfg_creds.get("api_key")
        or ""
    ).strip()
    client_code = (
        os.getenv("ANGEL_CLIENT_CODE")
        or os.getenv("CLIENT_CODE")
        or cfg_creds.get("client_code")
        or ""
    ).strip()
    password = (
        os.getenv("ANGEL_PASSWORD")
        or os.getenv("CLIENT_PASSWORD")
        or cfg_creds.get("password")
        or cfg_creds.get("mpin")
        or ""
    ).strip()
    totp_secret = (
        os.getenv("ANGEL_TOTP_SECRET")
        or os.getenv("TOTP_SECRET")
        or cfg_creds.get("totp_secret")
        or ""
    ).strip()
    return {
        "api_key": api_key,
        "client_code": client_code,
        "password": password,
        "totp_secret": totp_secret,
    }


def build_unauthenticated_angel_client_from_env(
    cred_config_path: Optional[str] = None,
    tokens_path: str = "tokens.json",
) -> AngelFNOClient:
    creds = load_angel_credentials(cred_config_path=cred_config_path)
    return AngelFNOClient(
        api_key=creds["api_key"],
        client_code=creds["client_code"],
        password=creds["password"],
        totp_secret=creds["totp_secret"],
        tokens_path=tokens_path,
    )


def build_angel_client_from_env(
    totp: Optional[str] = None,
    login_method: str = "totp",
    force_login: bool = False,
    prompt_totp: bool = False,
    cred_config_path: Optional[str] = None,
) -> AngelFNOClient:
    client = build_unauthenticated_angel_client_from_env(cred_config_path=cred_config_path)
    client.login(
        method=login_method,
        totp_code=totp,
        use_cached_tokens=not force_login,
        force_totp_prompt=prompt_totp,
    )
    return client


def _split_csv_arg(val: str, all_items: list) -> list:
    raw = str(val or "").strip()
    if not raw or raw.lower() == "all":
        return list(all_items)
    out = []
    for part in raw.split(","):
        p = part.strip()
        if not p:
            continue
        if p.lower() == "orderflow":
            for k in sorted(ORDERFLOW_ALGO_KEYS):
                if k in all_items and k not in out:
                    out.append(k)
        elif p not in out:
            out.append(p)
    return out


def build_engines_from_args(args, config: dict, angel_client=None, universe=None) -> Dict:
    default_algos = config.get("account", {}).get("default_algos")
    if str(args.algo or "").strip().lower() == "top_and_orderflow" and default_algos:
        algos = [a for a in default_algos if a in StrategyFactory.list_algorithms()]
    else:
        algos = _split_csv_arg(args.algo, StrategyFactory.list_algorithms())
    modes = _split_csv_arg(args.exec_mode, StrategyFactory.list_execution_modes())
    presets = _split_csv_arg(args.sl_tp, StrategyFactory.list_sl_tp_presets(config))
    raw_interval = args.interval or config.get("webhook", {}).get("interval", "ONE_MINUTE")
    timeframes = parse_timeframe_list(raw_interval)
    dte_modes = StrategyFactory.parse_dte_mode_list(getattr(args, "dte_mode", "INCLUDE_0DTE"))
    strike_offsets = StrategyFactory.parse_strike_offset_list(getattr(args, "strike_offset", "ATM"))

    if (
        len(algos) == 1
        and len(modes) == 1
        and len(presets) == 1
        and len(timeframes) == 1
        and len(dte_modes) == 1
        and len(strike_offsets) == 1
    ):
        eng = StrategyFactory.build_engine(
            algo_name=algos[0],
            execution_mode=modes[0],
            sl_tp_preset=presets[0],
            config=config,
            universe=universe,
            angel_client=angel_client,
            strike_offset=strike_offsets[0],
            restore_state=True,
            timeframe=timeframes[0],
            dte_mode=dte_modes[0],
        )
        key = f"{algos[0]}__{modes[0]}__{presets[0]}"
        if dte_modes[0] == "NO_0DTE":
            key = f"{key}__NO_0DTE"
        if strike_offsets[0] != "ATM":
            key = f"{key}__{strike_offsets[0]}"
        return {key: eng}

    return StrategyFactory.generate_matrix(
        config=config,
        algo_names=algos,
        execution_modes=modes,
        sl_tp_presets=presets,
        timeframes=timeframes,
        dte_modes=dte_modes,
        strike_offsets=strike_offsets,
        universe=universe,
        angel_client=angel_client,
        isolated_ledgers=True,
        restore_state=True,
    )


def bootstrap_live_from_0915(
    client: AngelFNOClient,
    engines: Dict,
    interval: str = "ONE_MINUTE",
    warmup_days: int = 5,
    replay_today: bool = True,
    now_dt: Optional[datetime] = None,
) -> dict:
    """
    Fetches historical NIFTY Spot candles up to `now_dt` at `ONE_MINUTE` (or requested Angel
    granularity), resamples per engine timeframe (e.g. 1m, 3m, 5m, 15m; 30s warms up on 1m):
    - Prior days (< today 09:15) warm up algorithm indicators without trading past days.
    - Today's candles (>= today 09:15) replay through engines (when `replay_today=True`
      and not already processed in restored state) so live status reflects 09:15 onward.
    """
    ref_now = now_dt or datetime.now()
    today_open = ref_now.replace(hour=9, minute=15, second=0, microsecond=0)
    warmup_start = (today_open - timedelta(days=warmup_days)).strftime("%Y-%m-%d 09:15")
    end_str = ref_now.strftime("%Y-%m-%d %H:%M")

    tfs = sorted({getattr(eng, "timeframe", parse_timeframe_list(interval)[0]) for eng in engines.values()})
    base_angel_interval = "ONE_MINUTE" if len(tfs) > 1 or parse_timeframe(tfs[0])[1] < 60 else parse_timeframe(tfs[0])[2]

    try:
        df = client.fetch_historical_data(
            NIFTY_SPOT_TOKEN,
            base_angel_interval,
            warmup_start,
            end_str,
            exchange="NSE",
            use_cache=False,
        )
    except Exception as exc:
        print(f"Warning: 09:15 bootstrap fetch failed ({exc}); continuing with live feed.")
        return {"warmup_candles": 0, "today_candles": 0, "replayed_candles": 0}
    if df is None or df.empty:
        return {"warmup_candles": 0, "today_candles": 0, "replayed_candles": 0}

    engines_by_tf: Dict[str, list] = {}
    for eng in engines.values():
        engines_by_tf.setdefault(getattr(eng, "timeframe", "1m"), []).append(eng)

    warmup_count = 0
    today_count = 0
    replayed_count = 0

    for tf, tf_engines in engines_by_tf.items():
        tf_df = resample_ohlc_dataframe(df, tf) if parse_timeframe(tf)[1] > 60 else df
        for _, row in tf_df.iterrows():
            ts_val = pd.to_datetime(row["timestamp"]).to_pydatetime().replace(tzinfo=None)
            candle = {
                "timestamp": ts_val.strftime("%Y-%m-%d %H:%M:%S"),
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row.get("volume", 0.0) or 0.0),
            }
            if ts_val < today_open:
                if tf == tfs[0]:
                    warmup_count += 1
                for eng in tf_engines:
                    eng.algorithm.on_data(candle)
            else:
                if tf == tfs[0]:
                    today_count += 1
                for eng in tf_engines:
                    already_seen = bool(eng.last_timestamp and candle["timestamp"] <= eng.last_timestamp)
                    if replay_today and not already_seen:
                        eng.on_candle(candle)
                        replayed_count += 1
                    else:
                        eng.algorithm.on_data(candle)

    return {
        "warmup_candles": warmup_count,
        "today_candles": today_count,
        "replayed_candles": replayed_count,
    }


def run_margin_demo(spot: float = 24000.0, config: dict = None) -> None:
    lot = int((config or {}).get("nifty", {}).get("lot_size", 65))
    short_strike = float(round(spot / 50) * 50)
    hedge_strike = short_strike - 200.0  # Bull Put Spread hedge 200 pts OTM
    # Illustrative real market quotes for spread margin demonstration (no Black-Scholes)
    short_px = 145.0
    hedge_px = 65.0
    naked = estimate_naked_sell_margin(spot, short_strike, "PE", lot, short_px)
    hedged = estimate_hedged_sell_margin(short_strike, hedge_strike, short_px, hedge_px, lot)
    print(f"NIFTY Spot={spot}, Lot={lot}")
    print(f"Leg 1 (BUY FIRST):  {hedge_strike} PE @ Rs {hedge_px}")
    print(f"Leg 2 (SELL SECOND): {short_strike} PE @ Rs {short_px}")
    print(f"Naked Sell Margin/Lot:  Rs {naked:,.2f}")
    print(f"Hedged Sell Margin/Lot: Rs {hedged['hedged_margin']:,.2f} (Saved Rs {naked - hedged['hedged_margin']:,.2f})")


def _start_http_server_thread(app, host: str, port: int, description: str) -> bool:
    import socket
    from werkzeug.serving import make_server

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind((host, port))
        server = make_server(host, port, app, threaded=True)
    except (OSError, SystemExit) as exc:
        print(f"Warning: could not bind {description} on http://{host}:{port} ({exc}).")
        return False
    srv = threading.Thread(target=server.serve_forever, daemon=True)
    srv.start()
    print(f"{description} running on http://{host}:{port}")
    return True


def _is_live_market_window(dt: Optional[datetime] = None) -> bool:
    """True on weekdays during NSE continuous trading hours (09:15-15:35 IST)."""
    now = dt or datetime.now()
    if now.weekday() >= 5:
        return False
    return dt_time(9, 15) <= now.time() < dt_time(15, 35)


def main():
    parser = argparse.ArgumentParser(description="NIFTY F&O Paper Trading & Webhook Engine")
    parser.add_argument(
        "--mode",
        choices=[
            "webhook",
            "live",
            "backtest",
            "list-algos",
            "margin-demo",
            "totp-notify",
            "totp-listen",
            "daily-summary",
        ],
        default="webhook",
    )
    parser.add_argument("--config", default="config/default_config.json")
    parser.add_argument("--capital", default=None, help="Optional starting capital override (e.g. 100000, 1lakh, 1L)")
    parser.add_argument("--cred-config", default=None, help="Optional credentials JSON path (e.g. config.json)")
    parser.add_argument("--algo", default="supertrend", help="Algorithm name or 'all'")
    parser.add_argument(
        "--exec-mode",
        default="PLAIN_OPTION_BUY",
        help="PLAIN_OPTION_BUY | HEDGED_OPTION_BUY | HEDGED_OPTION_SELL | all",
    )
    parser.add_argument("--sl-tp", default="FIXED_15X", help="SL/TP preset or 'all'")
    parser.add_argument(
        "--dte-mode",
        default="INCLUDE_0DTE",
        help="INCLUDE_0DTE (includes 0 DTE) | NO_0DTE (never trades 0 DTE) | all (runs both cohorts)",
    )
    parser.add_argument(
        "--strike-offset",
        default="ATM",
        help="ATM | OTM | ITM | comma-separated (e.g. ATM,OTM,ITM) | all (also supports ITM1/OTM1/...)",
    )
    parser.add_argument("--totp", default=None, help="6-digit Angel One TOTP")
    parser.add_argument(
        "--login-method",
        choices=["totp", "browser"],
        default="totp",
        help="Angel SmartAPI login flow: 'totp' (generateSession) or 'browser' (publisher login)",
    )
    parser.add_argument("--force-login", action="store_true", help="Ignore cached tokens.json and re-authenticate")
    parser.add_argument(
        "--ignore-holidays",
        action="store_true",
        help="Run even on weekends/NSE holidays (default: live/totp modes skip non-trading days)",
    )
    parser.add_argument("--prompt-totp", action="store_true", help="Prompt interactively for 6-digit TOTP")
    parser.add_argument(
        "--wait-for-totp",
        action="store_true",
        help="Wait for remote TOTP from phone (/totp, WhatsApp, or Telegram) instead of blocking terminal input",
    )
    parser.add_argument(
        "--notify-totp",
        action="store_true",
        help="Send morning phone notification (WhatsApp/Telegram/ntfy/Email) requesting today's TOTP",
    )
    parser.add_argument(
        "--no-notify-totp",
        action="store_true",
        help="Suppress outbound phone notification when waiting in totp-listen mode",
    )
    parser.add_argument(
        "--totp-timeout",
        type=int,
        default=None,
        help="Max seconds to wait for remote TOTP (default from config: 3600)",
    )
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--csv", default=None, help="CSV path for offline NIFTY spot backtest")
    parser.add_argument("--quotes-csv", default=None, help="Optional CSV path with real NFO option candles (timestamp,symbol,close)")
    parser.add_argument("--from-date", default="2024-01-01 09:15")
    parser.add_argument("--to-date", default="2024-01-15 15:30")
    parser.add_argument(
        "--interval",
        default=None,
        help="Timeframe(s): 30s, 1m, 3m, 5m, 15m, 30m, 1h, comma-separated (e.g. 30s,1m,3m,5m,15m), or 'all'",
    )
    parser.add_argument("--chain-steps", type=int, default=6, help="ATM +/- N strikes to stream live option quotes")
    parser.add_argument("--no-bootstrap", action="store_true", help="Skip 09:15 historical warmup/replay in live mode")
    parser.add_argument("--no-replay-today", action="store_true", help="Warm up only without replaying today's 09:15 candles")
    parser.add_argument("--no-status-server", action="store_true", help="Disable HTTP status/webhook server in live mode")
    parser.add_argument("--keep-open-on-exit", action="store_true", help="Keep open positions persisted on Ctrl+C exit")
    parser.add_argument("--exit-after-close", action="store_true", help="Exit cleanly after 15:35 market close (for daily launchd restarts)")
    parser.add_argument(
        "--feed-stall-seconds",
        type=float,
        default=120.0,
        help="Restart the Angel WebSocket feed when no ticks arrive for this many seconds during market hours",
    )
    parser.add_argument(
        "--feed-restart-cooldown",
        type=float,
        default=60.0,
        help="Minimum seconds between automatic WebSocket feed restarts",
    )
    parser.add_argument(
        "--battery-alert-percent",
        type=int,
        default=5,
        help="Send a phone alert when laptop battery is at or below this percentage while discharging",
    )
    parser.add_argument(
        "--battery-poll-seconds",
        type=float,
        default=60.0,
        help="How often to check laptop battery level",
    )
    parser.add_argument(
        "--no-battery-monitor",
        action="store_true",
        help="Disable the low-battery phone alert monitor",
    )
    args = parser.parse_args()

    config = load_config(args.config)
    cap_override = parse_capital_arg(getattr(args, "capital", None))
    if cap_override is not None:
        acct = config.setdefault("account", {})
        acct["starting_balance"] = cap_override
        if "ledger_root" not in acct:
            acct["ledger_root"] = f"data/paper_trades/matrix_{int(cap_override)}"
    interval = args.interval or config.get("webhook", {}).get("interval", "ONE_MINUTE")
    timeframes = parse_timeframe_list(interval)
    totp_cfg = config.get("totp_notifications", {})

    if args.mode == "list-algos":
        algos = StrategyFactory.list_algorithms()
        print(f"Algorithms ({len(algos)}):", algos)
        print("Execution Modes (3):", StrategyFactory.list_execution_modes())
        print("DTE Modes (2):", StrategyFactory.list_dte_modes())
        print("Strike Offsets (3):", StrategyFactory.list_strike_offsets(), "(or 'all', plus ITM1/OTM1/...)")
        print("SL/TP Presets (10x-20x):", StrategyFactory.list_sl_tp_presets(config))
        print("Timeframes:", StrategyFactory.list_timeframes(), "(plus 10s, 15s, 30m, 1h, or 'all')")
        return

    if args.mode == "margin-demo":
        run_margin_demo(config=config)
        return

    if args.mode == "daily-summary":
        m_dir = str(config.get("account", {}).get("ledger_root") or "data/paper_trades/matrix")
        summary = generate_daily_algo_summary(matrix_dir=m_dir)
        print(f"Daily Algo Summary saved to {summary['md_path']} and {summary['json_path']}")
        print(format_telegram_digest(summary, top_n=10))
        return

    if args.mode == "totp-notify":
        load_dotenv()
        client = build_unauthenticated_angel_client_from_env(cred_config_path=args.cred_config)
        if not args.force_login and client.load_tokens():
            print("Today's Angel One session is already authenticated in tokens.json.")
            return
        notifier = TotpNotifier(TotpNotificationConfig.from_env())
        channels = notifier.configured_channels()
        if not channels:
            print(
                "No notification channels configured in .env "
                "(set WHATSAPP_CALLMEBOT_*, TELEGRAM_*, NTFY_TOPIC, SMTP_*, or NOTIFY_WEBHOOK_URL)."
            )
            return
        results = notifier.send_morning_prompt(client_code=client.client_code)
        print("Morning TOTP notification dispatch:", json.dumps(results, indent=2))
        return

    if args.mode == "totp-listen":
        if not args.ignore_holidays and not is_trading_day(
            date.today(),
            config.get("nse_holidays", []),
            skip_weekends=bool(config.get("skip_weekends", True)),
        ):
            print(f"Skipping: {date.today().isoformat()} is not an NSE trading day (weekend/holiday).")
            return
        load_dotenv()
        client = build_unauthenticated_angel_client_from_env(cred_config_path=args.cred_config)
        if not args.force_login and client.load_tokens():
            print("Today's Angel One session is already authenticated in tokens.json.")
            return
        notif_cfg = TotpNotificationConfig.from_env()
        notifier = TotpNotifier(notif_cfg)
        totp_event = threading.Event()
        if not args.no_status_server:
            app = create_webhook_app(
                engines={},
                webhook_secret=os.getenv("WEBHOOK_SECRET", ""),
                interval=interval,
                angel_client=client,
                totp_event=totp_event,
                totp_web_secret=notif_cfg.web_secret,
                whatsapp_verify_token=notif_cfg.whatsapp_verify_token,
                whatsapp_allowed_from=notif_cfg.effective_whatsapp_allowed_from(),
                notifier=notifier,
            )
            host = args.host or config.get("webhook", {}).get("host", "127.0.0.1")
            port = args.port or int(totp_cfg.get("listen_port", 5056))
            _start_http_server_thread(app, host, port, "Phone TOTP Receiver (/totp)")

        timeout_s = float(args.totp_timeout or totp_cfg.get("wait_timeout_seconds", 3600))
        poll_s = float(totp_cfg.get("poll_interval_seconds", 2.0))
        should_notify = (not args.no_notify_totp) and (args.notify_totp or True)
        print(f"Waiting up to {int(timeout_s)}s for TOTP via phone (channels={notifier.configured_channels()})...")
        ok = wait_for_remote_totp(
            angel_client=client,
            notifier=notifier,
            totp_event=totp_event,
            timeout_seconds=timeout_s,
            poll_interval=poll_s,
            notify=should_notify,
            ignore_cached_tokens=args.force_login,
        )
        if ok:
            print("Angel One TOTP authenticated and tokens.json cached for today.")
            return
        raise SystemExit("Timed out waiting for Angel One TOTP from phone.")

    if args.mode == "webhook":
        load_dotenv()
        notif_cfg = TotpNotificationConfig.from_env()
        notifier = TotpNotifier(notif_cfg)
        engines = build_engines_from_args(args, config)
        app = create_webhook_app(
            engines=engines,
            webhook_secret=os.getenv("WEBHOOK_SECRET", ""),
            interval=interval,
            angel_client_factory=lambda: build_unauthenticated_angel_client_from_env(
                cred_config_path=args.cred_config
            ),
            totp_web_secret=notif_cfg.web_secret,
            whatsapp_verify_token=notif_cfg.whatsapp_verify_token,
            whatsapp_allowed_from=notif_cfg.effective_whatsapp_allowed_from(),
            notifier=notifier,
        )
        host = args.host or config.get("webhook", {}).get("host", "127.0.0.1")
        port = args.port or int(config.get("webhook", {}).get("port", 5055))
        print(f"Starting NIFTY F&O Webhook Paper Server ({interval}) on http://{host}:{port}")
        print(f"Active Engines ({len(engines)}): {list(engines.keys())}")
        app.run(host=host, port=port)
        return

    if args.mode == "backtest":
        bt = NiftyFNOBacktester(config)
        algos = _split_csv_arg(args.algo, StrategyFactory.list_algorithms())
        modes = _split_csv_arg(args.exec_mode, StrategyFactory.list_execution_modes())
        presets = _split_csv_arg(args.sl_tp, StrategyFactory.list_sl_tp_presets(config))
        dte_modes = StrategyFactory.parse_dte_mode_list(args.dte_mode)
        strike_offsets = StrategyFactory.parse_strike_offset_list(args.strike_offset)
        if args.csv:
            df = pd.read_csv(args.csv)
            q_df = pd.read_csv(args.quotes_csv) if args.quotes_csv else None
            summary = bt.run_dataframe(
                df,
                algo_names=algos,
                execution_modes=modes,
                sl_tp_presets=presets,
                timeframes=timeframes,
                dte_modes=dte_modes,
                strike_offsets=strike_offsets,
                quotes_df=q_df,
            )
        else:
            client = build_angel_client_from_env(
                totp=args.totp,
                login_method=args.login_method,
                force_login=args.force_login,
                prompt_totp=args.prompt_totp,
                cred_config_path=args.cred_config,
            )
            universe = NiftyUniverse(
                lot_size=int(config["nifty"]["lot_size"]),
                strike_step=int(config["nifty"]["strike_step"]),
                expiry_weekday=int(config["nifty"]["expiry_weekday"]),
            )
            universe.load_scrip_master(download=True)
            summary = bt.run_from_angel_api(
                angel_client=client,
                universe=universe,
                from_date=args.from_date,
                to_date=args.to_date,
                timeframes=timeframes,
                algo_names=algos,
                execution_modes=modes,
                sl_tp_presets=presets,
                dte_modes=dte_modes,
                strike_offsets=strike_offsets,
            )
        print(summary.head(20).to_string(index=False))
        return

    if args.mode == "live":
        if not args.ignore_holidays and not is_trading_day(
            date.today(),
            config.get("nse_holidays", []),
            skip_weekends=bool(config.get("skip_weekends", True)),
        ):
            print(f"Skipping: {date.today().isoformat()} is not an NSE trading day (weekend/holiday).")
            return
        load_dotenv()
        notif_cfg = TotpNotificationConfig.from_env()
        notifier = TotpNotifier(notif_cfg)
        battery_monitor = None
        if not args.no_battery_monitor and notifier.configured_channels():
            battery_monitor = BatteryMonitor(
                notifier=notifier,
                threshold=args.battery_alert_percent,
                poll_seconds=args.battery_poll_seconds,
            )
            battery_monitor.start()
        totp_event = threading.Event()
        wait_remote = args.wait_for_totp or (
            os.getenv("TOTP_WAIT_REMOTE", "").strip().lower() in {"1", "true", "yes", "on"}
        )
        notify_remote = args.notify_totp or (
            os.getenv("TOTP_NOTIFY_ON_WAIT", "").strip().lower() in {"1", "true", "yes", "on"}
        )

        client = build_unauthenticated_angel_client_from_env(cred_config_path=args.cred_config)

        # The scheduled weekday run must always request the TOTP on the phone,
        # even when today's session is already cached in tokens.json.
        totp_prompt_sent = False
        if wait_remote and notify_remote and notifier.configured_channels():
            try:
                prompt_results = notifier.send_morning_prompt(client_code=client.client_code)
                totp_prompt_sent = True
                print("Morning TOTP prompt dispatched:", json.dumps(prompt_results))
            except Exception as exc:  # never let the notification crash the engine
                print(f"Warning: could not dispatch morning TOTP prompt: {exc}")

        universe = NiftyUniverse(
            lot_size=int(config["nifty"]["lot_size"]),
            strike_step=int(config["nifty"]["strike_step"]),
            expiry_weekday=int(config["nifty"]["expiry_weekday"]),
        )
        universe.load_scrip_master(download=True)
        engines = build_engines_from_args(args, config, angel_client=client, universe=universe)

        if not args.no_status_server:
            app = create_webhook_app(
                engines=engines,
                webhook_secret=os.getenv("WEBHOOK_SECRET", ""),
                interval=interval,
                angel_client=client,
                totp_event=totp_event,
                totp_web_secret=notif_cfg.web_secret,
                whatsapp_verify_token=notif_cfg.whatsapp_verify_token,
                whatsapp_allowed_from=notif_cfg.effective_whatsapp_allowed_from(),
                notifier=notifier,
            )
            host = args.host or config.get("webhook", {}).get("host", "127.0.0.1")
            port = args.port or int(config.get("webhook", {}).get("port", 5055))
            _start_http_server_thread(
                app,
                host,
                port,
                "Live Status & TOTP API (/leaderboard, /pnl, /totp)",
            )

        already_authed = (not args.force_login) and client.load_tokens()
        if args.totp or args.login_method == "browser" or (not wait_remote) or (
            not args.prompt_totp and not args.wait_for_totp and bool(client.totp_secret)
        ):
            if not already_authed or args.totp or args.force_login:
                client.login(
                    method=args.login_method,
                    totp_code=args.totp,
                    use_cached_tokens=not args.force_login,
                    force_totp_prompt=args.prompt_totp,
                )
        elif not already_authed:
            timeout_s = float(args.totp_timeout or totp_cfg.get("wait_timeout_seconds", 3600))
            poll_s = float(totp_cfg.get("poll_interval_seconds", 2.0))
            print(
                f"Waiting up to {int(timeout_s)}s for remote TOTP from phone "
                f"(channels={notifier.configured_channels()}, web=/totp)..."
            )
            ok = wait_for_remote_totp(
                angel_client=client,
                notifier=notifier,
                totp_event=totp_event,
                timeout_seconds=timeout_s,
                poll_interval=poll_s,
                notify=notify_remote and not totp_prompt_sent,
                ignore_cached_tokens=args.force_login,
            )
            if not ok:
                raise SystemExit("Timed out waiting for Angel One TOTP in --mode live.")

        if not args.no_bootstrap:
            boot = bootstrap_live_from_0915(
                client=client,
                engines=engines,
                interval=interval,
                replay_today=not args.no_replay_today,
            )
            print(
                f"09:15 Bootstrap ({interval}): warmup={boot['warmup_candles']} candles, "
                f"today={boot['today_candles']} candles, replayed={boot['replayed_candles']}"
            )

        feed_holder = {"feed": None, "last_chain_atm": None}
        active_min_dtes = sorted({getattr(eng, "min_dte", 0) for eng in engines.values()}) or [0]

        def _subscribe_chain_around_spot(spot_val: float):
            if not feed_holder["feed"] or spot_val <= 0:
                return
            atm = universe.get_atm_strike(spot_val)
            prev_atm = feed_holder["last_chain_atm"]
            if prev_atm is None or abs(atm - prev_atm) >= universe.strike_step * 2:
                feed_holder["last_chain_atm"] = atm
                chain_tokens = []
                for md in active_min_dtes:
                    chain_tokens.extend(
                        str(c.token)
                        for c in universe.get_option_chain_contracts(
                            spot_val, steps=args.chain_steps, min_dte=md
                        )
                        if not str(c.token).startswith("SYN_")
                    )
                chain_tokens = list(dict.fromkeys(chain_tokens))
                if chain_tokens:
                    feed_holder["feed"].subscribe_fno_tokens(chain_tokens)

        engines_by_tf: Dict[str, list] = {}
        for eng in engines.values():
            engines_by_tf.setdefault(getattr(eng, "timeframe", timeframes[0]), []).append(eng)

        orderflow_tracker = OrderflowTracker()
        orderflow_notifier = OrderflowTelegramNotifier.from_env()
        if orderflow_notifier.enabled:
            print("Orderflow Telegram real-time signal alerts enabled.")
        aggregators = []
        for tf, tf_engines in engines_by_tf.items():
            orderflow_tracker.register_channel(tf)

            def _make_candle_cb(target_engines, tf_name=tf):
                def on_completed_candle(candle: dict):
                    tokens_to_watch = []
                    for eng in target_engines:
                        res = eng.on_candle(candle)
                        if orderflow_notifier.enabled:
                            orderflow_notifier.maybe_notify_from_candle_result(
                                strategy_key=eng.strategy_key,
                                timeframe=tf_name,
                                candle=candle,
                                result=res,
                            )
                        for pos in eng.open_positions:
                            for leg in pos.legs:
                                tokens_to_watch.append(leg.contract.token)
                    if feed_holder["feed"] and tokens_to_watch:
                        feed_holder["feed"].subscribe_fno_tokens(tokens_to_watch)
                    _subscribe_chain_around_spot(float(candle.get("close", 0.0)))
                return on_completed_candle
            aggregators.append(
                NiftyTickToCandleAggregator(
                    interval=tf,
                    on_candle=_make_candle_cb(tf_engines),
                    orderflow_provider=lambda ch=tf: orderflow_tracker.snapshot_and_reset(ch),
                )
            )

        def on_spot_tick(ltp: float, raw: dict):
            _subscribe_chain_around_spot(ltp)
            for eng in engines.values():
                eng.on_tick(ltp)
            for agg in aggregators:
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
        initial_tokens = [
            leg.contract.token
            for eng in engines.values()
            for pos in eng.open_positions
            for leg in pos.legs
        ]
        last_known_spot = max((eng.last_spot for eng in engines.values()), default=0.0)
        if last_known_spot > 0:
            for md in active_min_dtes:
                initial_tokens.extend(
                    str(c.token)
                    for c in universe.get_option_chain_contracts(
                        last_known_spot, steps=args.chain_steps, min_dte=md
                    )
                    if not str(c.token).startswith("SYN_")
                )
        fut_contract = universe.get_nearest_futures_contract()
        if fut_contract and not str(fut_contract.token).startswith("SYN_"):
            initial_tokens.append(str(fut_contract.token))
        feed = AngelNiftyWebSocketFeed(
            angel_client=client,
            universe=universe,
            fno_tokens=list(dict.fromkeys(initial_tokens)),
            on_spot_tick=on_spot_tick,
            on_fno_tick=on_fno_tick,
            webhook_dispatcher=dispatcher,
            orderflow_tracker=orderflow_tracker,
        )
        feed_holder["feed"] = feed
        if not feed.start():
            print("Failed to start Angel WebSocket feed.")
            if battery_monitor:
                battery_monitor.stop()
            return
        watchdog = FeedWatchdog(
            stall_seconds=args.feed_stall_seconds,
            cooldown_seconds=args.feed_restart_cooldown,
        )
        last_feed_restart_at = 0.0
        last_status_print_at = 0.0
        print(f"Live NIFTY F&O Paper Trading ({','.join(timeframes)}) running ({len(engines)} engines). Press Ctrl+C to exit.")
        try:
            while True:
                now = time.time()
                if args.exit_after_close and datetime.now().strftime("%H:%M") >= "15:35":
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] Market closed (>= 15:35); generating daily summary & shutting down.")
                    try:
                        m_dir = str(config.get("account", {}).get("ledger_root") or "data/paper_trades/matrix")
                        daily_sum = generate_daily_algo_summary(matrix_dir=m_dir)
                        print(f"Daily summary saved: {daily_sum['md_path']}")
                        if orderflow_notifier.enabled:
                            orderflow_notifier._post_message(format_telegram_digest(daily_sum))
                    except Exception as exc:
                        print(f"Warning: daily summary generation failed: {exc}")
                    break
                if watchdog.needs_restart(
                    now=now,
                    last_tick_at=feed.last_tick_at,
                    is_running=feed.is_running,
                    market_open=_is_live_market_window(),
                    last_restart_at=last_feed_restart_at,
                ):
                    last_feed_restart_at = now
                    silent_for = now - feed.last_tick_at if feed.last_tick_at else 0.0
                    print(
                        f"[{datetime.now().strftime('%H:%M:%S')}] Feed stalled "
                        f"(running={feed.is_running}, silent={silent_for:.0f}s); restarting WebSocket..."
                    )
                    try:
                        if notifier.configured_channels():
                            notifier.send_alert(
                                title="NIFTY F&O feed stalled - reconnecting",
                                message=(
                                    f"No live ticks for {silent_for:.0f}s on the NIFTY F&O feed. "
                                    "The engine is restarting the WebSocket connection automatically."
                                ),
                            )
                    except Exception:
                        pass
                    ok = feed.restart()
                    print(
                        f"[{datetime.now().strftime('%H:%M:%S')}] Feed restart "
                        f"#{feed.restart_count} {'succeeded' if ok else 'failed'}; "
                        f"waiting for ticks..."
                    )
                if now - last_status_print_at >= 60:
                    last_status_print_at = now
                    top = StrategyFactory.build_leaderboard(engines)[:5]
                    if top:
                        best = top[0]
                        print(
                            f"[{datetime.now().strftime('%H:%M:%S')}] Spot={next(iter(engines.values())).last_spot:.2f} | "
                            f"Top={best['strategy_key']} PnL=Rs {best['total_pnl']:,.2f} ({best['return_pct']}%)"
                        )
                time.sleep(15)
        except KeyboardInterrupt:
            pass
        finally:
            feed.stop()
            if battery_monitor:
                battery_monitor.stop()
            if not args.keep_open_on_exit:
                for eng in engines.values():
                    eng.square_off_all("SHUTDOWN_SQUAREOFF")


if __name__ == "__main__":
    main()
