import unittest
from datetime import datetime, timedelta

import mobile_usage


class MobileUsageTests(unittest.TestCase):
    def test_elapsed_percent_uses_window_duration(self):
        now = datetime(2026, 11, 19, 12, 30, tzinfo=mobile_usage.SHANGHAI)
        reset = now + timedelta(hours=2, minutes=30)
        text = mobile_usage.fmt_usage("5小时", 25, reset.timestamp(), now, 5 * 3600)
        self.assertIn("用量 25% / 时间 50%", text)

    def test_subscription_cycle_uses_actual_start(self):
        now = datetime(2026, 11, 19, 12, 0, tzinfo=mobile_usage.SHANGHAI)
        start = now - timedelta(days=3)
        reset = now + timedelta(days=9)
        data = {"cycle": {"utilization": 90, "starts_at": start.isoformat(),
                          "resets_at": reset.isoformat(), "private_token": "secret"}}
        text = mobile_usage.fmt_window("订阅周期", data, ("cycle",), now, 30 * 86400)
        self.assertIn("用量 90% / 时间 25%", text)
        self.assertNotIn("secret", text)


if __name__ == "__main__":
    unittest.main()
