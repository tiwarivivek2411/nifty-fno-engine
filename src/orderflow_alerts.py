"""Real-time Telegram alerts for orderflow-generated trading signals."""

import os
import threading
from typing import Any, Dict, Optional, Set, Tuple

import requests

ORDERFLOW_ALGO_KEYS: Set[str] = {
    "cvd_divergence",
    "orderbook_imbalance",
    "delta_surge",
    "oi_flow",
    "footprint",
    "footprint_poc_rejection",
    "footprint_absorption",
    "cvd_slope",
    "flow_exhaustion",
}


class OrderflowTelegramNotifier:
    """
    Sends deduplicated, non-blocking real-time Telegram alerts whenever any
    orderflow algorithm (`cvd_divergence`, `orderbook_imbalance`, `delta_surge`,
    `oi_flow`) emits a BULLISH or BEARISH signal.
    """

    def __init__(
        self,
        bot_token: str = "",
        chat_id: str = "",
        http: Any = None,
        async_send: bool = True,
    ) -> None:
        self.bot_token = (bot_token or "").strip()
        self.chat_id = (chat_id or "").strip()
        self.http = http or requests
        self.async_send = async_send
        self._lock = threading.Lock()
        self._seen: Set[Tuple[str, str, str, str]] = set()

    @classmethod
    def from_env(cls) -> "OrderflowTelegramNotifier":
        token = os.getenv("ORDERFLOW_TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = (
            os.getenv("ORDERFLOW_TELEGRAM_CHAT_ID", "").strip()
            or os.getenv("TELEGRAM_CHAT_ID", "").strip()
        )
        return cls(bot_token=token, chat_id=chat_id)

    @property
    def enabled(self) -> bool:
        return bool(self.bot_token and self.chat_id)

    @staticmethod
    def format_signal_message(
        algo_key: str,
        algo_name: str,
        timeframe: str,
        bias: str,
        spot: float,
        timestamp: str,
        candle: Optional[Dict[str, Any]] = None,
    ) -> str:
        c = candle or {}
        icon = "🟢" if bias == "BULLISH" else "🔴"
        delta = float(c.get("delta", 0.0) or 0.0)
        imb = float(c.get("imbalance", 0.0) or 0.0) * 100.0
        oi_delta = float(c.get("oi_delta", 0.0) or 0.0)
        return (
            f"{icon} NIFTY Orderflow Signal: {bias}\n"
            f"Algo: {algo_name} ({algo_key})\n"
            f"Timeframe: {timeframe} | Spot: {spot:.2f}\n"
            f"Delta: {delta:+.0f} | Imbalance: {imb:+.1f}% | OI Flow: {oi_delta:+.0f}\n"
            f"Time (IST): {timestamp}"
        )

    def _post_message(self, text: str) -> bool:
        try:
            resp = self.http.post(
                f"https://api.telegram.org/bot{self.bot_token}/sendMessage",
                json={"chat_id": self.chat_id, "text": text},
                timeout=6,
            )
            return bool(getattr(resp, "ok", True))
        except Exception:
            return False

    def maybe_notify_from_candle_result(
        self,
        strategy_key: str,
        timeframe: str,
        candle: Dict[str, Any],
        result: Optional[Dict[str, Any]],
    ) -> bool:
        """
        Emit one Telegram alert per unique (algo_key, timeframe, timestamp, bias)
        when an orderflow algorithm triggers BULLISH or BEARISH.
        """
        if not self.enabled or not result:
            return False

        algo_key = (strategy_key or "").split("__", 1)[0]
        if algo_key not in ORDERFLOW_ALGO_KEYS:
            return False

        bias = str(result.get("bias") or "HOLD").upper()
        if bias not in ("BULLISH", "BEARISH"):
            return False

        ts = str(result.get("timestamp") or candle.get("timestamp") or "")
        dedup_key = (algo_key, timeframe, ts, bias)
        with self._lock:
            if dedup_key in self._seen:
                return False
            self._seen.add(dedup_key)
            if len(self._seen) > 5000:
                self._seen.clear()

        msg = self.format_signal_message(
            algo_key=algo_key,
            algo_name=str(result.get("algo") or algo_key),
            timeframe=timeframe,
            bias=bias,
            spot=float(result.get("spot") or candle.get("close") or 0.0),
            timestamp=ts,
            candle=candle,
        )
        if self.async_send:
            threading.Thread(target=self._post_message, args=(msg,), daemon=True).start()
            return True
        return self._post_message(msg)
