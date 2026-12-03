import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import autorepair_watchdog


class AutorepairWatchdogTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.hb_path = self.root / "heartbeat.json"
        self.state_path = self.root / "watchdog.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_heartbeat(self, ts: float) -> None:
        iso = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        self.hb_path.write_text(json.dumps({"updated_at": iso}), encoding="utf-8")

    def test_healthy_heartbeat_is_silent(self) -> None:
        now = 1_700_000_000.0
        self._write_heartbeat(now - 600)

        with patch("autorepair_watchdog.feishu_notify.notify_card") as mock_notify:
            rc = autorepair_watchdog.check_once(
                heartbeat_path=self.hb_path,
                state_path=self.state_path,
                stale_after_sec=5400,
                now_ts=now,
            )

        self.assertEqual(rc, 0)
        mock_notify.assert_not_called()

    def test_stale_alerts_once_and_does_not_repeat(self) -> None:
        now = 1_700_000_000.0
        self._write_heartbeat(now - 6000)

        with patch("autorepair_watchdog.feishu_notify.notify_card", return_value=True) as mock_notify:
            autorepair_watchdog.check_once(
                heartbeat_path=self.hb_path,
                state_path=self.state_path,
                stale_after_sec=5400,
                now_ts=now,
            )
            autorepair_watchdog.check_once(
                heartbeat_path=self.hb_path,
                state_path=self.state_path,
                stale_after_sec=5400,
                now_ts=now + 3600,
            )

        mock_notify.assert_called_once()
        self.assertEqual(mock_notify.call_args.kwargs["level"], "error")
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertTrue(state["alerting"])

    def test_recovery_sends_once_and_resets_state(self) -> None:
        now = 1_700_000_000.0
        self.state_path.write_text(json.dumps({"alerting": True}), encoding="utf-8")
        self._write_heartbeat(now - 100)

        with patch("autorepair_watchdog.feishu_notify.notify_card", return_value=True) as mock_notify:
            autorepair_watchdog.check_once(
                heartbeat_path=self.hb_path,
                state_path=self.state_path,
                stale_after_sec=5400,
                now_ts=now,
            )
            autorepair_watchdog.check_once(
                heartbeat_path=self.hb_path,
                state_path=self.state_path,
                stale_after_sec=5400,
                now_ts=now + 600,
            )

        mock_notify.assert_called_once()
        self.assertEqual(mock_notify.call_args.kwargs["level"], "success")
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertFalse(state["alerting"])

    def test_failed_notify_does_not_advance_state(self) -> None:
        now = 1_700_000_000.0
        # 缺失心跳文件也视为超时
        with patch("autorepair_watchdog.feishu_notify.notify_card", return_value=False) as mock_notify:
            autorepair_watchdog.check_once(
                heartbeat_path=self.hb_path,
                state_path=self.state_path,
                stale_after_sec=5400,
                now_ts=now,
            )

        mock_notify.assert_called_once()
        self.assertFalse(self.state_path.exists())


if __name__ == "__main__":
    unittest.main()
