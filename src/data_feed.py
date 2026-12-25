import threading
import time
from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple

import pandas as pd
import requests
from SmartApi.smartWebSocketV2 import SmartWebSocketV2

from .nifty_universe import NIFTY_SPOT_TOKEN, NiftyUniverse


TIMEFRAME_SPECS: Dict[str, Tuple[str, int, str]] = {
    "10S": ("10s", 10, "ONE_MINUTE"),
    "TEN_SECOND": ("10s", 10, "ONE_MINUTE"),
    "15S": ("15s", 15, "ONE_MINUTE"),
    "FIFTEEN_SECOND": ("15s", 15, "ONE_MINUTE"),
    "30S": ("30s", 30, "ONE_MINUTE"),
    "THIRTY_SECOND": ("30s", 30, "ONE_MINUTE"),
    "1M": ("1m", 60, "ONE_MINUTE"),
    "1MIN": ("1m", 60, "ONE_MINUTE"),
    "ONE_MINUTE": ("1m", 60, "ONE_MINUTE"),
    "3M": ("3m", 180, "THREE_MINUTE"),
    "3MIN": ("3m", 180, "THREE_MINUTE"),
    "THREE_MINUTE": ("3m", 180, "THREE_MINUTE"),
    "5M": ("5m", 300, "FIVE_MINUTE"),
    "5MIN": ("5m", 300, "FIVE_MINUTE"),
    "FIVE_MINUTE": ("5m", 300, "FIVE_MINUTE"),
    "10M": ("10m", 600, "FIVE_MINUTE"),
    "TEN_MINUTE": ("10m", 600, "FIVE_MINUTE"),
    "15M": ("15m", 900, "FIFTEEN_MINUTE"),
    "15MIN": ("15m", 900, "FIFTEEN_MINUTE"),
    "FIFTEEN_MINUTE": ("15m", 900, "FIFTEEN_MINUTE"),
    "20M": ("20m", 1200, "FIFTEEN_MINUTE"),
    "20MIN": ("20m", 1200, "FIFTEEN_MINUTE"),
    "TWENTY_MINUTE": ("20m", 1200, "FIFTEEN_MINUTE"),
    "30M": ("30m", 1800, "THIRTY_MINUTE"),
    "30MIN": ("30m", 1800, "THIRTY_MINUTE"),
    "THIRTY_MINUTE": ("30m", 1800, "THIRTY_MINUTE"),
    "1H": ("1h", 3600, "ONE_HOUR"),
    "60M": ("1h", 3600, "ONE_HOUR"),
    "ONE_HOUR": ("1h", 3600, "ONE_HOUR"),
}

DEFAULT_MULTI_TIMEFRAMES: List[str] = ["30s", "1m", "3m", "5m", "15m"]

INTERVAL_MINUTES = {
    "ONE_MINUTE": 1,
    "THREE_MINUTE": 3,
    "FIVE_MINUTE": 5,
    "FIFTEEN_MINUTE": 15,
    "THIRTY_MINUTE": 30,
    "ONE_HOUR": 60,
}


def parse_timeframe(interval: str) -> Tuple[str, int, str]:
    """
    Normalizes any timeframe string (e.g. '30s', 'THIRTY_SECOND', '1m', 'ONE_MINUTE', '5m', '15m')
    into `(canonical_label, bucket_seconds, angel_candle_interval)`.
    """
    key = str(interval or "1m").strip().upper()
    if key in TIMEFRAME_SPECS:
        return TIMEFRAME_SPECS[key]
    raise ValueError(
        f"Unsupported timeframe {interval!r}. Supported: 10s, 15s, 30s, 1m, 3m, 5m, 10m, 15m, 30m, 1h"
    )


def parse_timeframe_list(spec: Optional[str]) -> List[str]:
    if not spec or not str(spec).strip():
        return ["1m"]
    raw = str(spec).strip()
    if raw.lower() == "all":
        return list(DEFAULT_MULTI_TIMEFRAMES)
    out: List[str] = []
    for part in raw.split(","):
        p = part.strip()
        if not p:
            continue
        canon, _, _ = parse_timeframe(p)
        if canon not in out:
            out.append(canon)
    return out or ["1m"]


def resample_ohlc_dataframe(df: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """Resamples 1m/5m OHLCV DataFrame into a coarser timeframe (e.g. 3m, 5m, 15m, 30m, 1h)."""
    if df is None or df.empty:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
    canon, bucket_secs, _ = parse_timeframe(timeframe)
    if bucket_secs <= 60:
        out = df.copy()
        out["timestamp"] = pd.to_datetime(out["timestamp"])
        return out.sort_values("timestamp").reset_index(drop=True)

    work = df.copy()
    work["timestamp"] = pd.to_datetime(work["timestamp"])
    work = work.sort_values("timestamp").set_index("timestamp")
    rule = f"{bucket_secs}s"
    agg = (
        work.resample(rule, label="left", closed="left")
        .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
        .dropna(subset=["open", "close"])
        .reset_index()
    )
    return agg


class NiftyTickToCandleAggregator:
    """Aggregates NIFTY spot ticks into fixed-interval OHLC candles (30s, 1m, 3m, 5m, 15m, ...)."""

    def __init__(
        self,
        interval: str = "FIVE_MINUTE",
        on_candle: Optional[Callable[[dict], None]] = None,
        orderflow_provider: Optional[Callable[[], dict]] = None,
    ):
        canon, bucket_secs, _ = parse_timeframe(interval)
        self.interval = interval
        self.timeframe = canon
        self.bucket_seconds = bucket_secs
        self.bucket_minutes = max(1, bucket_secs // 60)
        self.on_candle = on_candle
        self.orderflow_provider = orderflow_provider
        self.current_bucket: Optional[datetime] = None
        self.current_candle: Optional[dict] = None

    def _bucket_start(self, dt: datetime) -> datetime:
        if self.bucket_seconds < 60:
            sec = (dt.second // self.bucket_seconds) * self.bucket_seconds
            return dt.replace(second=sec, microsecond=0)
        if self.bucket_seconds < 3600:
            minute = (dt.minute // self.bucket_minutes) * self.bucket_minutes
            return dt.replace(minute=minute, second=0, microsecond=0)
        hour_step = max(1, self.bucket_seconds // 3600)
        hour = (dt.hour // hour_step) * hour_step
        return dt.replace(hour=hour, minute=0, second=0, microsecond=0)

    def process_tick(self, price: float, volume: float = 0.0, ts: Optional[datetime] = None) -> Optional[dict]:
        dt = ts or datetime.now()
        bucket = self._bucket_start(dt)
        completed = None

        if self.current_bucket is None:
            self.current_bucket = bucket
            self.current_candle = {
                "timestamp": bucket.strftime("%Y-%m-%d %H:%M:%S"),
                "open": price,
                "high": price,
                "low": price,
                "close": price,
                "volume": volume,
                "symbol": "NIFTY",
                "token": NIFTY_SPOT_TOKEN,
            }
        elif bucket > self.current_bucket:
            completed = dict(self.current_candle)
            if self.orderflow_provider:
                of_snap = self.orderflow_provider() or {}
                completed.update(of_snap)
            if self.on_candle:
                self.on_candle(completed)
            self.current_bucket = bucket
            self.current_candle = {
                "timestamp": bucket.strftime("%Y-%m-%d %H:%M:%S"),
                "open": price,
                "high": price,
                "low": price,
                "close": price,
                "volume": volume,
                "symbol": "NIFTY",
                "token": NIFTY_SPOT_TOKEN,
            }
        else:
            c = self.current_candle
            c["high"] = max(c["high"], price)
            c["low"] = min(c["low"], price)
            c["close"] = price
            c["volume"] += volume

        return completed

    def flush(self) -> Optional[dict]:
        if self.current_candle is not None:
            completed = dict(self.current_candle)
            self.current_candle = None
            self.current_bucket = None
            if self.on_candle:
                self.on_candle(completed)
            return completed
        return None


class WebhookDispatcher:
    """Forwards live NIFTY F&O ticks/candles to a webhook endpoint."""

    def __init__(self, webhook_url: str, secret: str = "", timeout: float = 3.0):
        self.webhook_url = webhook_url.rstrip("/")
        self.secret = secret
        self.timeout = timeout

    def send(self, endpoint: str, payload: dict) -> bool:
        headers = {"Content-Type": "application/json"}
        if self.secret:
            headers["X-Webhook-Secret"] = self.secret
        try:
            resp = requests.post(
                f"{self.webhook_url}{endpoint}",
                json=payload,
                headers=headers,
                timeout=self.timeout,
            )
            return 200 <= resp.status_code < 300
        except Exception:
            return False


class AngelNiftyWebSocketFeed:
    """
    Subscribes via Angel SmartWebSocketV2 ONLY to:
    - NSE_CM: NIFTY 50 Spot (`99926000`)
    - NSE_FO: Selected NIFTY F&O tokens (verified in `NiftyUniverse`)
    """

    def __init__(
        self,
        angel_client,
        universe: NiftyUniverse,
        fno_tokens: Optional[List[str]] = None,
        on_spot_tick: Optional[Callable[[float, dict], None]] = None,
        on_fno_tick: Optional[Callable[[str, float, dict], None]] = None,
        webhook_dispatcher: Optional[WebhookDispatcher] = None,
        orderflow_tracker=None,
        fno_mode: int = SmartWebSocketV2.QUOTE,
    ):
        self.angel_client = angel_client
        self.universe = universe
        self.fno_tokens = self._filter_nifty_fno_tokens(fno_tokens or [])
        self.on_spot_tick = on_spot_tick
        self.on_fno_tick = on_fno_tick
        self.webhook_dispatcher = webhook_dispatcher
        self.orderflow_tracker = orderflow_tracker
        self.fno_mode = fno_mode
        self.ws: Optional[SmartWebSocketV2] = None
        self.thread: Optional[threading.Thread] = None
        self.is_running = False
        self.last_tick_at: float = 0.0
        self.restart_count: int = 0
        self._lifecycle_lock = threading.Lock()

    def _filter_nifty_fno_tokens(self, tokens: List[str]) -> List[str]:
        if not self.universe.by_token:
            return [str(t) for t in tokens if str(t).strip() and not str(t).startswith("SYN_")]
        valid = []
        for t in tokens:
            ts = str(t).strip()
            if ts in self.universe.by_token:
                valid.append(ts)
        return valid

    def subscribe_fno_tokens(self, tokens: List[str]) -> None:
        filtered = self._filter_nifty_fno_tokens(tokens)
        new_tokens = [t for t in filtered if t not in self.fno_tokens]
        if not new_tokens:
            return
        self.fno_tokens.extend(new_tokens)
        if self.ws and self.is_running:
            self.ws.subscribe(
                "niftydyn01",
                self.fno_mode,
                [{"exchangeType": SmartWebSocketV2.NSE_FO, "tokens": new_tokens}],
            )

    def _on_open(self, wsapp) -> None:
        self.ws.subscribe(
            "niftyfno01",
            SmartWebSocketV2.LTP_MODE,
            [{"exchangeType": SmartWebSocketV2.NSE_CM, "tokens": [NIFTY_SPOT_TOKEN]}],
        )
        if self.fno_tokens:
            fut_tokens = [
                t for t in self.fno_tokens
                if (self.universe.by_token.get(t) and self.universe.by_token[t].option_type == "FUT")
            ]
            opt_tokens = [t for t in self.fno_tokens if t not in fut_tokens]
            if opt_tokens:
                self.ws.subscribe(
                    "niftyfno02",
                    self.fno_mode,
                    [{"exchangeType": SmartWebSocketV2.NSE_FO, "tokens": opt_tokens}],
                )
            if fut_tokens:
                self.ws.subscribe(
                    "niftyfut01",
                    SmartWebSocketV2.SNAP_QUOTE,
                    [{"exchangeType": SmartWebSocketV2.NSE_FO, "tokens": fut_tokens}],
                )

    def _on_data(self, wsapp, data: dict) -> None:
        token = str(data.get("token", "")).strip()
        raw_ltp = data.get("last_traded_price", 0)
        ltp = float(raw_ltp) / 100.0 if raw_ltp else 0.0
        if ltp <= 0:
            return
        self.last_tick_at = time.time()

        if token == NIFTY_SPOT_TOKEN:
            if self.on_spot_tick:
                self.on_spot_tick(ltp, data)
            if self.webhook_dispatcher:
                self.webhook_dispatcher.send(
                    "/webhook/tick",
                    {"symbol": "NIFTY", "token": NIFTY_SPOT_TOKEN, "exchange": "NSE", "ltp": ltp},
                )
        elif token in self.universe.by_token:
            contract = self.universe.by_token[token]
            if self.orderflow_tracker is not None:
                best_b = data.get("best_5_buy_data") or []
                best_s = data.get("best_5_sell_data") or []
                best_bid = float(best_b[0].get("price", 0) or 0) / 100.0 if best_b and isinstance(best_b[0], dict) else 0.0
                best_ask = float(best_s[0].get("price", 0) or 0) / 100.0 if best_s and isinstance(best_s[0], dict) else 0.0
                self.orderflow_tracker.on_tick(
                    token=token,
                    option_type=contract.option_type,
                    ltp=ltp,
                    last_traded_qty=float(data.get("last_traded_quantity", 0) or 0),
                    cum_volume=float(data.get("volume_trade_for_the_day", 0) or 0),
                    buy_qty=float(data.get("total_buy_quantity", 0) or 0),
                    sell_qty=float(data.get("total_sell_quantity", 0) or 0),
                    open_interest=float(data.get("open_interest", 0) or 0),
                    best_bid=best_bid,
                    best_ask=best_ask,
                )
            if self.on_fno_tick:
                self.on_fno_tick(contract.symbol, ltp, data)
            if self.webhook_dispatcher:
                self.webhook_dispatcher.send(
                    "/webhook/tick",
                    {
                        "symbol": contract.symbol,
                        "token": token,
                        "exchange": "NFO",
                        "ltp": ltp,
                    },
                )

    def _on_error(self, wsapp, error) -> None:
        print(f"Angel WebSocket Error: {error}")

    def _on_close(self, wsapp) -> None:
        self.is_running = False

    def start(self) -> bool:
        with self._lifecycle_lock:
            self.ws = self.angel_client.create_websocket()
            if not self.ws:
                return False
            self.ws.on_open = self._on_open
            self.ws.on_data = self._on_data
            self.ws.on_error = self._on_error
            self.ws.on_close = self._on_close
            self.is_running = True
            self.last_tick_at = time.time()
            self.thread = threading.Thread(target=self.ws.connect, daemon=True)
            self.thread.start()
            return True

    def stop(self) -> None:
        with self._lifecycle_lock:
            self.is_running = False
            if self.ws:
                try:
                    self.ws.close_connection()
                except Exception:
                    pass
            if self.thread:
                self.thread.join(timeout=2)

    def restart(self) -> bool:
        """Tear down the stalled WebSocket and open a fresh connection."""
        with self._lifecycle_lock:
            self.is_running = False
            if self.ws:
                try:
                    self.ws.close_connection()
                except Exception:
                    pass
            old_thread = self.thread
        if old_thread and old_thread.is_alive():
            old_thread.join(timeout=2)
        time.sleep(0.5)
        self.restart_count += 1
        return self.start()
