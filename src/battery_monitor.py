"""Battery level watchdog with phone alerts.

Polls ``pmset -g batt`` on macOS and sends a notification through the existing
TotpNotifier channels (Telegram, ntfy, WhatsApp, email, etc.) when the laptop
is running on battery at or below the configured threshold.
"""

from dataclasses import dataclass
import re
import subprocess
import threading
import time
from typing import Callable, Optional


@dataclass(frozen=True)
class BatteryStatus:
    percent: Optional[int]
    charging: bool
    present: bool
    source: str
    raw: str = ""


def parse_pmset_battery_output(output: str) -> BatteryStatus:
    """Parse the text output of ``pmset -g batt``."""
    raw = output or ""
    match = re.search(r"(\d+)%", raw)
    percent = int(match.group(1)) if match else None

    source = "Unknown"
    if "AC Power" in raw:
        source = "AC"
    elif "Battery Power" in raw:
        source = "Battery"

    charging = bool(
        re.search(r";\s*(charging|charged|finishing charge)\b", raw, re.IGNORECASE)
    ) or source == "AC"
    present = percent is not None and (
        "InternalBattery" in raw or "Battery" in raw
    )
    return BatteryStatus(
        percent=percent,
        charging=charging,
        present=present,
        source=source,
        raw=raw,
    )


def read_battery_status() -> BatteryStatus:
    """Read the current battery status from macOS ``pmset``."""
    try:
        proc = subprocess.run(
            ["pmset", "-g", "batt"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return parse_pmset_battery_output(proc.stdout or "")
    except Exception:
        return BatteryStatus(
            percent=None,
            charging=False,
            present=False,
            source="Unknown",
            raw="",
        )


class BatteryMonitor:
    """Background thread that alerts once per discharge when battery hits threshold."""

    def __init__(
        self,
        notifier,
        threshold: int = 5,
        poll_seconds: float = 60.0,
        reader: Optional[Callable[[], BatteryStatus]] = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.notifier = notifier
        self.threshold = int(threshold)
        self.poll_seconds = max(1.0, float(poll_seconds))
        self.reader = reader or read_battery_status
        self.clock = clock
        self._alerted_for_discharge = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last_status: Optional[BatteryStatus] = None
        self.last_alert_results: Optional[dict] = None
        self.last_alert_at: Optional[float] = None

    def check_once(self) -> Optional[BatteryStatus]:
        status = self.reader()
        self.last_status = status
        if not status.present or status.percent is None:
            return status

        # Re-arm after plugging in or recovering comfortably above the threshold.
        if status.charging or status.percent > self.threshold + 5:
            self._alerted_for_discharge = False
            return status

        if status.percent <= self.threshold and not self._alerted_for_discharge:
            self._alerted_for_discharge = True
            self.last_alert_at = self.clock()
            message = (
                f"Laptop battery is at {status.percent}% and discharging. "
                "Plug in the charger now to keep the NIFTY F&O engine running. "
                "If the laptop shuts down, the live engine will stop."
            )
            title = f"LAPTOP BATTERY {status.percent}% - PLUG IN NOW"
            try:
                self.last_alert_results = self.notifier.send_alert(
                    title=title,
                    message=message,
                )
            except Exception as exc:  # never let a failed alert crash the engine
                self.last_alert_results = {"error": str(exc)}
        return status

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.check_once()
            except Exception:
                pass
            if self._stop_event.wait(self.poll_seconds):
                break

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="battery-monitor",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
