import threading
import time
from datetime import datetime
from typing import Callable, Dict, List, Optional

import requests
from SmartApi.smartWebSocketV2 import SmartWebSocketV2

from .nifty_universe import NIFTY_SPOT_TOKEN, NiftyUniverse


INTERVAL_MINUTES = {
    "ONE_MINUTE": 1,
    "THREE_MINUTE": 3,
    "FIVE_MINUTE": 5,
    "FIFTEEN_MINUTE": 15,
    "THIRTY_MINUTE": 30,
    "ONE_HOUR": 60,
}


class NiftyTickToCandleAggregator:
    """Aggregates NIFTY spot ticks into fixed-interval OHLC candles."""

    def __init__(self, interval: str = "FIVE_MINUTE", on_candle: Optional[Callable[[dict], None]] = None):
        self.interval = interval
        self.bucket_minutes = INTERVAL_MINUTES.get(interval, 5)
        self.on_candle = on_candle
        self.current_bucket: Optional[datetime] = None
        self.current_candle: Optional[dict] = None

    def _bucket_start(self, dt: datetime) -> datetime:
        minute = (dt.minute // self.bucket_minutes) * self.bucket_minutes
        return dt.replace(minute=minute, second=0, microsecond=0)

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
    ):
        self.angel_client = angel_client
        self.universe = universe
        self.fno_tokens = self._filter_nifty_fno_tokens(fno_tokens or [])
        self.on_spot_tick = on_spot_tick
        self.on_fno_tick = on_fno_tick
        self.webhook_dispatcher = webhook_dispatcher
        self.ws: Optional[SmartWebSocketV2] = None
        self.thread: Optional[threading.Thread] = None
        self.is_running = False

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
                "nifty_fno_dyn",
                SmartWebSocketV2.LTP_MODE,
                [{"exchangeType": SmartWebSocketV2.NSE_FO, "tokens": new_tokens}],
            )

    def _on_open(self, wsapp) -> None:
        token_list = [{"exchangeType": SmartWebSocketV2.NSE_CM, "tokens": [NIFTY_SPOT_TOKEN]}]
        if self.fno_tokens:
            token_list.append({"exchangeType": SmartWebSocketV2.NSE_FO, "tokens": self.fno_tokens})
        self.ws.subscribe("nifty_fno_stream", SmartWebSocketV2.LTP_MODE, token_list)

    def _on_data(self, wsapp, data: dict) -> None:
        token = str(data.get("token", "")).strip()
        raw_ltp = data.get("last_traded_price", 0)
        ltp = float(raw_ltp) / 100.0 if raw_ltp else 0.0
        if ltp <= 0:
            return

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
        self.ws = self.angel_client.create_websocket()
        if not self.ws:
            return False
        self.ws.on_open = self._on_open
        self.ws.on_data = self._on_data
        self.ws.on_error = self._on_error
        self.ws.on_close = self._on_close
        self.is_running = True
        self.thread = threading.Thread(target=self.ws.connect, daemon=True)
        self.thread.start()
        return True

    def stop(self) -> None:
        self.is_running = False
        if self.ws:
            try:
                self.ws.close_connection()
            except Exception:
                pass
        if self.thread:
            self.thread.join(timeout=2)
