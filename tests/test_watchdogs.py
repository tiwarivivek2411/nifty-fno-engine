from datetime import datetime

from main import _is_live_market_window
from src.battery_monitor import (
    BatteryMonitor,
    BatteryStatus,
    parse_pmset_battery_output,
)
from src.feed_watchdog import FeedWatchdog


DISCHARGING_5 = """Now drawing from 'Battery Power'
 -InternalBattery-0 (id=1234567)\t5%; discharging; 0:15 remaining present: true
"""

CHARGING_5 = """Now drawing from 'AC Power'
 -InternalBattery-0 (id=1234567)\t5%; charging; 0:15 remaining present: true
"""

AC_100 = """Now drawing from 'AC Power'
 -InternalBattery-0 (id=1234567)\t100%; charged; 0:00 remaining present: true
"""


def test_parse_pmset_battery_output():
    st = parse_pmset_battery_output(DISCHARGING_5)
    assert st.present is True
    assert st.percent == 5
    assert st.charging is False
    assert st.source == "Battery"

    st_ac = parse_pmset_battery_output(AC_100)
    assert st_ac.percent == 100
    assert st_ac.charging is True
    assert st_ac.source == "AC"

    st_charge = parse_pmset_battery_output(CHARGING_5)
    assert st_charge.charging is True
    assert st_charge.percent == 5

    missing = parse_pmset_battery_output("No batteries found.")
    assert missing.present is False
    assert missing.percent is None


class FakeNotifier:
    def __init__(self):
        self.alerts = []

    def send_alert(self, title, message, click_url=""):
        self.alerts.append((title, message))
        return {"telegram": {"ok": True}}


def test_battery_monitor_alerts_once_at_threshold_and_rearms():
    statuses = [
        parse_pmset_battery_output(DISCHARGING_5),
        parse_pmset_battery_output(DISCHARGING_5),
        parse_pmset_battery_output(CHARGING_5),
        parse_pmset_battery_output(DISCHARGING_5),
        parse_pmset_battery_output(AC_100),
    ]
    idx = {"i": 0}

    def reader():
        status = statuses[min(idx["i"], len(statuses) - 1)]
        idx["i"] += 1
        return status

    notifier = FakeNotifier()
    clock_values = iter([100.0, 200.0])
    monitor = BatteryMonitor(
        notifier=notifier,
        threshold=5,
        reader=reader,
        clock=lambda: next(clock_values),
    )

    monitor.check_once()  # 5% discharging -> alert
    monitor.check_once()  # still 5% discharging -> no duplicate
    monitor.check_once()  # charging -> re-arm, no alert
    monitor.check_once()  # 5% discharging again -> alert
    monitor.check_once()  # 100% AC -> no alert

    assert len(notifier.alerts) == 2
    assert "5%" in notifier.alerts[0][0]
    assert "Plug in" in notifier.alerts[0][1]


def test_battery_monitor_does_not_alert_above_threshold():
    notifier = FakeNotifier()
    monitor = BatteryMonitor(
        notifier=notifier,
        threshold=5,
        reader=lambda: BatteryStatus(
            percent=6, charging=False, present=True, source="Battery"
        ),
    )
    monitor.check_once()
    assert notifier.alerts == []


def test_feed_watchdog_restarts_on_stall_or_closed_feed():
    wd = FeedWatchdog(stall_seconds=120, cooldown_seconds=60)
    now = 1000.0
    # Healthy tick 10s ago.
    assert not wd.needs_restart(
        now=now,
        last_tick_at=now - 10,
        is_running=True,
        market_open=True,
        last_restart_at=0,
    )
    # Silent for 120s.
    assert wd.needs_restart(
        now=now,
        last_tick_at=now - 120,
        is_running=True,
        market_open=True,
        last_restart_at=0,
    )
    # Feed reports closed.
    assert wd.needs_restart(
        now=now,
        last_tick_at=now - 10,
        is_running=False,
        market_open=True,
        last_restart_at=0,
    )
    # Never received a tick.
    assert wd.needs_restart(
        now=now,
        last_tick_at=0.0,
        is_running=True,
        market_open=True,
        last_restart_at=0,
    )
    # Cooldown prevents tight restart loops.
    assert not wd.needs_restart(
        now=now,
        last_tick_at=now - 500,
        is_running=True,
        market_open=True,
        last_restart_at=now - 30,
    )
    # Outside market hours never restarts.
    assert not wd.needs_restart(
        now=now,
        last_tick_at=now - 500,
        is_running=False,
        market_open=False,
        last_restart_at=0,
    )


def test_live_market_window():
    # Thursday 10:30 IST -> open
    assert _is_live_market_window(datetime(2026, 12, 17, 10, 30)) is True
    # Before open / after close
    assert _is_live_market_window(datetime(2026, 12, 17, 9, 14)) is False
    assert _is_live_market_window(datetime(2026, 12, 17, 15, 35)) is False
    # Weekend
    assert _is_live_market_window(datetime(2026, 12, 19, 10, 30)) is False
