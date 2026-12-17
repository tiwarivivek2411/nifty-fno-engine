"""Watchdog logic for the live Angel WebSocket feed.

SmartWebSocketV2 can occasionally hit a broken pipe and exhaust its internal
reconnect attempts.  The feed then stays "open" from the engine's perspective
while no new ticks arrive.  FeedWatchdog detects this and decides when to
recreate the WebSocket connection.
"""

from dataclasses import dataclass


@dataclass
class FeedWatchdog:
    stall_seconds: float = 120.0
    cooldown_seconds: float = 60.0

    def needs_restart(
        self,
        *,
        now: float,
        last_tick_at: float,
        is_running: bool,
        market_open: bool,
        last_restart_at: float = 0.0,
    ) -> bool:
        """Return True when the feed is down or has gone silent during market hours."""
        if not market_open:
            return False
        if now - last_restart_at < self.cooldown_seconds:
            return False
        stale = last_tick_at <= 0 or (now - last_tick_at) >= self.stall_seconds
        if not is_running:
            return True
        return stale
