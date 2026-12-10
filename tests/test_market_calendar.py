import json
import unittest
from datetime import date, datetime
from pathlib import Path

from src.market_calendar import is_trading_day, parse_holidays, to_date


class MarketCalendarTest(unittest.TestCase):
    def test_to_date_variants(self):
        self.assertEqual(to_date("2026-01-26"), date(2026, 1, 26))
        self.assertEqual(to_date(date(2026, 1, 26)), date(2026, 1, 26))
        self.assertEqual(to_date(datetime(2026, 1, 26, 9, 0)), date(2026, 1, 26))
        self.assertIsNone(to_date("not-a-date"))
        self.assertIsNone(to_date(""))

    def test_parse_holidays_ignores_malformed_entries(self):
        holidays = parse_holidays(["2026-01-26", "bogus", None, "2026-12-25"])
        self.assertEqual(holidays, {date(2026, 1, 26), date(2026, 12, 25)})

    def test_weekends_are_not_trading_days(self):
        # 2026-12-12 is a Saturday, 2026-12-13 a Sunday.
        self.assertFalse(is_trading_day(date(2026, 12, 12)))
        self.assertFalse(is_trading_day(date(2026, 12, 13)))

    def test_weekends_can_be_included(self):
        self.assertTrue(is_trading_day(date(2026, 12, 12), skip_weekends=False))

    def test_holiday_is_not_a_trading_day(self):
        # 2026-01-26 (Republic Day) is a Monday.
        self.assertFalse(is_trading_day(date(2026, 1, 26), ["2026-01-26"]))

    def test_regular_weekday_is_a_trading_day(self):
        # 2026-12-11 is a Friday and not a holiday.
        self.assertTrue(is_trading_day(date(2026, 12, 11), ["2026-01-26"]))
        self.assertTrue(is_trading_day(date(2026, 12, 11)))

    def test_default_config_holidays_parse(self):
        config_path = Path(__file__).resolve().parents[1] / "config" / "default_config.json"
        config = json.loads(config_path.read_text())
        holidays = parse_holidays(config.get("nse_holidays", []))
        self.assertIn(date(2026, 1, 26), holidays)
        self.assertIn(date(2026, 12, 25), holidays)
        self.assertTrue(config.get("skip_weekends", True))


if __name__ == "__main__":
    unittest.main()
