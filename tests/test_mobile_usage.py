import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import antigravity_usage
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

    def test_antigravity_freshness_uses_fetched_at_and_shows_auth_hint(self):
        now = datetime(2026, 12, 5, 17, 20, tzinfo=mobile_usage.SHANGHAI)
        reset_5h = (now + timedelta(hours=2, minutes=30)).timestamp()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "antigravity_last_fetch.json"
            state = root / ".antigravity_state.json"
            enabled = {"claude": False, "codex": False, "kimi": False, "grok": False, "antigravity": True}
            with (
                mock.patch.object(mobile_usage, "load_vendors", return_value=enabled),
                mock.patch.object(antigravity_usage, "RAW", raw),
                mock.patch.object(antigravity_usage, "STATE_FILE", state),
            ):
                # Fresh snapshot (< 15m): no stale warning.
                raw.write_text(json.dumps({
                    "groups": {"Gemini Models": {"5h": {"used_pct": 10, "resets_at": reset_5h}}},
                    "fetched_at": (now - timedelta(minutes=3)).isoformat(),
                }))
                fresh_text = mobile_usage.summary(now)
                self.assertIn("Google Antigravity · 更新于 2026-12-05 17:17 北京时间", fresh_text)
                self.assertNotIn("数据超过15分钟", fresh_text)

                # Stale snapshot (> 15m based on fetched_at even though file was just written) + auth_failed.
                raw.write_text(json.dumps({
                    "groups": {"Gemini Models": {"5h": {"used_pct": 10, "resets_at": reset_5h}}},
                    "fetched_at": (now - timedelta(minutes=30)).isoformat(),
                }))
                state.write_text(json.dumps({"auth_failed": True}))
                stale_text = mobile_usage.summary(now)
                self.assertIn("数据超过15分钟", stale_text)
                self.assertIn("需重新登录 agy", stale_text)


if __name__ == "__main__":
    unittest.main()
