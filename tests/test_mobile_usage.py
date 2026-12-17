import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import antigravity_usage
import mobile_server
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
            enabled = {
                "claude": False,
                "codex": False,
                "kimi": False,
                "grok": False,
                "antigravity_gemini": True,
                "antigravity_claude": True,
            }
            with (
                mock.patch.object(mobile_usage, "load_vendors", return_value=enabled),
                mock.patch.object(antigravity_usage, "RAW", raw),
                mock.patch.object(antigravity_usage, "STATE_FILE", state),
            ):
                # Fresh snapshot (< 15m): no stale warning; Claude/GPT has no group yet.
                raw.write_text(json.dumps({
                    "groups": {"Gemini Models": {"5h": {"used_pct": 10, "resets_at": reset_5h}}},
                    "fetched_at": (now - timedelta(minutes=3)).isoformat(),
                }))
                fresh_text = mobile_usage.summary(now)
                self.assertIn("Google Antigravity (Gemini) · 更新于 2026-12-05 17:17 北京时间", fresh_text)
                self.assertIn("Google Antigravity (Claude / GPT)：暂无数据", fresh_text)
                self.assertNotIn("数据超过15分钟", fresh_text)

                # Stale snapshot (> 15m based on fetched_at even though file was just written) + auth_failed.
                raw.write_text(json.dumps({
                    "groups": {"Gemini Models": {"5h": {"used_pct": 10, "resets_at": reset_5h}}},
                    "fetched_at": (now - timedelta(minutes=30)).isoformat(),
                }))
                state.write_text(json.dumps({"auth_failed": True}))
                stale_text = mobile_usage.summary(now)
                self.assertIn("Google Antigravity (Gemini) · 更新于 2026-12-05 16:50 北京时间（数据超过15分钟）（需重新登录 agy）", stale_text)
                self.assertIn("Google Antigravity (Claude / GPT)：需重新登录 agy", stale_text)

    def test_antigravity_splits_cards_and_honors_independent_toggles(self):
        now = datetime(2026, 12, 5, 17, 20, tzinfo=mobile_usage.SHANGHAI)
        reset_5h = (now + timedelta(hours=2, minutes=30)).timestamp()
        reset_7d = (now + timedelta(days=3, hours=12)).timestamp()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "antigravity_last_fetch.json"
            state = root / ".antigravity_state.json"
            raw.write_text(json.dumps({
                "groups": {
                    "Gemini Models": {"5h": {"used_pct": 15, "resets_at": reset_5h}},
                    "Claude and GPT models": {"weekly": {"used_pct": 80, "resets_at": reset_7d}},
                },
                "fetched_at": (now - timedelta(minutes=2)).isoformat(),
            }))
            with (
                mock.patch.object(antigravity_usage, "RAW", raw),
                mock.patch.object(antigravity_usage, "STATE_FILE", state),
            ):
                both = {
                    "claude": False, "codex": False, "kimi": False, "grok": False,
                    "antigravity_gemini": True, "antigravity_claude": True,
                }
                with mock.patch.object(mobile_usage, "load_vendors", return_value=both):
                    both_text = mobile_usage.summary(now)
                self.assertIn("Google Antigravity (Gemini) · 更新于 2026-12-05 17:18 北京时间", both_text)
                self.assertIn("Gemini Models：5小时：用量 15%", both_text)
                self.assertIn("Google Antigravity (Claude / GPT) · 更新于 2026-12-05 17:18 北京时间", both_text)
                self.assertIn("Claude and GPT models：7天：用量 80%", both_text)

                gemini_only = {**both, "antigravity_claude": False}
                with mock.patch.object(mobile_usage, "load_vendors", return_value=gemini_only):
                    gemini_text = mobile_usage.summary(now)
                self.assertIn("Google Antigravity (Gemini)", gemini_text)
                self.assertNotIn("Google Antigravity (Claude / GPT)", gemini_text)
                self.assertNotIn("Claude and GPT models", gemini_text)

                claude_only = {**both, "antigravity_gemini": False}
                with mock.patch.object(mobile_usage, "load_vendors", return_value=claude_only):
                    claude_text = mobile_usage.summary(now)
                self.assertNotIn("Google Antigravity (Gemini)", claude_text)
                self.assertNotIn("Gemini Models", claude_text)
                self.assertIn("Google Antigravity (Claude / GPT)", claude_text)
                self.assertIn("Claude and GPT models：7天：用量 80%", claude_text)

    def test_pace_level_boundaries(self):
        self.assertEqual(mobile_usage.pace_level(55, 50), "ok")
        self.assertEqual(mobile_usage.pace_level(55.1, 50), "ahead")
        self.assertEqual(mobile_usage.pace_level(65, 50), "ahead")
        self.assertEqual(mobile_usage.pace_level(65.1, 50), "hot")
        self.assertEqual(mobile_usage.pace_level(50, None), "unknown")
        self.assertEqual(mobile_usage.pace_level(None, 50), "unknown")

    def test_summary_payload_full_11_items_order_and_fields(self):
        now = datetime(2026, 12, 5, 17, 20, tzinfo=mobile_usage.SHANGHAI)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "last_fetch.json"
            codex_raw = root / "codex_last_fetch.json"
            kimi_raw = root / "kimi_last_fetch.json"
            cursor_raw = root / "cursor_last_fetch.json"
            ag_raw = root / "antigravity_last_fetch.json"
            ag_state = root / ".antigravity_state.json"

            raw.write_text(json.dumps({
                "five_hour": {"utilization": 25.0, "resets_at": (now + timedelta(hours=2, minutes=30)).isoformat()},
                "seven_day": {"utilization": 40.0, "resets_at": (now + timedelta(days=3, hours=12)).isoformat()},
                "private_token": "secret-claude",
            }))
            # Stale by mtime (> 15m) since last_fetch.json has no observed_at
            stale_mtime = (now - timedelta(minutes=20)).timestamp()
            os.utime(raw, (stale_mtime, stale_mtime))

            codex_raw.write_text(json.dumps({
                "observed_at": (now - timedelta(minutes=2)).isoformat(),
                "rate_limits": {
                    "plan_type": "pro",
                    "primary": {"window_minutes": 300, "used_percent": 15.0,
                                "resets_at": (now + timedelta(hours=4)).timestamp()},
                    "secondary": {"window_minutes": 10080, "used_percent": 60.0,
                                  "resets_at": (now + timedelta(days=2)).timestamp()},
                },
                "access_token": "secret-codex",
            }))

            kimi_start = now - timedelta(days=3)
            kimi_reset = now + timedelta(days=9)
            kimi_raw.write_text(json.dumps({
                "observed_at": (now - timedelta(minutes=1)).isoformat(),
                "five_hour": {"utilization": 10.0, "resets_at": (now + timedelta(hours=1)).isoformat()},
                "cycle": {
                    "utilization": 90.0,
                    "starts_at": kimi_start.isoformat(),
                    "resets_at": kimi_reset.isoformat(),
                    "private_token": "secret-kimi",
                },
            }))

            cursor_raw.write_text(json.dumps({
                "observed_at": (now - timedelta(minutes=5)).isoformat(),
                "seven_day": {"utilization": 35.0, "resets_at": (now + timedelta(days=5)).isoformat()},
                "cookie": "secret-grok",
            }))

            ag_raw.write_text(json.dumps({
                "fetched_at": (now - timedelta(minutes=4)).isoformat(),
                "groups": {
                    "Gemini Pro": {
                        "5h": {"used_pct": 100.0, "resets_at": (now + timedelta(hours=2)).timestamp()},
                        "weekly": {"used_pct": 100.0, "resets_at": (now + timedelta(days=4)).timestamp()},
                    },
                    "Gemini Flash": {
                        "5h": {"used_pct": 12.0, "resets_at": (now + timedelta(hours=2, minutes=30)).timestamp()},
                        "weekly": {"used_pct": 20.0, "resets_at": (now + timedelta(days=3)).timestamp()},
                    },
                    "Claude Sonnet": {
                        "5h": {"used_pct": 30.0, "resets_at": (now + timedelta(hours=3)).timestamp()},
                        "weekly": {"used_pct": 85.0, "resets_at": (now + timedelta(days=1)).timestamp()},
                    },
                    "GPT OSS": {
                        "5h": {"used_pct": 70.0, "resets_at": (now + timedelta(hours=3)).timestamp()},
                        "weekly": {"used_pct": 40.0, "resets_at": (now + timedelta(days=1)).timestamp()},
                    },
                },
            }))

            enabled = {
                "claude": True,
                "codex": True,
                "kimi": False,
                "grok": True,
                "antigravity_gemini": True,
                "antigravity_claude": False,
            }
            with (
                mock.patch.object(mobile_usage, "RAW", raw),
                mock.patch.object(mobile_usage, "CODEX_RAW", codex_raw),
                mock.patch.object(mobile_usage, "KIMI_RAW", kimi_raw),
                mock.patch.object(mobile_usage, "CURSOR_RAW", cursor_raw),
                mock.patch.object(antigravity_usage, "RAW", ag_raw),
                mock.patch.object(antigravity_usage, "STATE_FILE", ag_state),
                mock.patch.object(mobile_usage, "load_vendors", return_value=enabled),
            ):
                payload = mobile_usage.summary_payload(now)
                plain_text = mobile_usage.summary(now)

        serialized = json.dumps(payload, ensure_ascii=False)
        for secret in ("secret-claude", "secret-codex", "secret-kimi", "secret-grok", "private_token", "access_token", "cookie"):
            self.assertNotIn(secret, serialized)

        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["generated_at"], now.isoformat())
        self.assertEqual(payload["timezone"], "Asia/Shanghai")
        self.assertEqual(payload["stale_after_seconds"], 900)
        items = payload["items"]
        self.assertEqual(len(items), 11)

        expected_pairs = [
            ("claude_5h", "C5h"),
            ("claude_7d", "C7d"),
            ("codex_5h", "X5h"),
            ("codex_7d", "X7d"),
            ("kimi_5h", "K5h"),
            ("kimi_30d", "K30d"),
            ("grok_7d", "G7d"),
            ("ag_gemini_5h", "A5h"),
            ("ag_gemini_7d", "A7d"),
            ("ag_claude_5h", "AC5h"),
            ("ag_claude_7d", "AC7d"),
        ]
        self.assertEqual([(item["id"], item["code"]) for item in items], expected_pairs)

        required_keys = {
            "id", "code", "vendor_key", "vendor_label", "window_label",
            "mac_enabled", "used_pct", "time_pct", "pace_level",
            "resets_at", "remaining_seconds", "updated_at", "stale", "status",
        }
        for item in items:
            self.assertEqual(set(item.keys()), required_keys)
            self.assertEqual(item["status"], "ok")

        by_id = {item["id"]: item for item in items}
        # Claude stale via file mtime fallback
        self.assertTrue(by_id["claude_5h"]["stale"])
        self.assertEqual(by_id["claude_5h"]["used_pct"], 25.0)
        self.assertEqual(by_id["claude_5h"]["time_pct"], 50.0)
        self.assertEqual(by_id["claude_5h"]["pace_level"], "ok")
        self.assertEqual(by_id["claude_5h"]["remaining_seconds"], 9000)

        # Disabled vendors in vendor_state.json stay in JSON with mac_enabled=False, hidden in summary()
        self.assertFalse(by_id["kimi_5h"]["mac_enabled"])
        self.assertFalse(by_id["kimi_30d"]["mac_enabled"])
        self.assertFalse(by_id["ag_claude_5h"]["mac_enabled"])
        self.assertNotIn("Kimi：", plain_text)
        self.assertNotIn("Google Antigravity (Claude / GPT)", plain_text)

        # Kimi cycle uses actual starts_at -> elapsed 25%, used 90% -> hot
        self.assertEqual(by_id["kimi_30d"]["time_pct"], 25.0)
        self.assertEqual(by_id["kimi_30d"]["pace_level"], "hot")

        # Antigravity non-Claude prefers open Gemini Flash (12%) over exhausted Gemini Pro (100%)
        self.assertEqual(by_id["ag_gemini_5h"]["used_pct"], 12.0)
        self.assertEqual(by_id["ag_gemini_7d"]["used_pct"], 20.0)
        # Antigravity Claude/GPT takes highest used_pct per window across groups (70% for 5h, 85% for 7d)
        self.assertEqual(by_id["ag_claude_5h"]["used_pct"], 70.0)
        self.assertEqual(by_id["ag_claude_7d"]["used_pct"], 85.0)

    def test_summary_payload_codex_free_plan_and_auth_failed_and_stale(self):
        now = datetime(2026, 12, 5, 17, 20, tzinfo=mobile_usage.SHANGHAI)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "last_fetch.json"
            codex_raw = root / "codex_last_fetch.json"
            kimi_raw = root / "kimi_last_fetch.json"
            cursor_raw = root / "cursor_last_fetch.json"
            ag_raw = root / "antigravity_last_fetch.json"
            ag_state = root / ".antigravity_state.json"

            codex_raw.write_text(json.dumps({
                "observed_at": (now - timedelta(minutes=30)).isoformat(),
                "rate_limits": {"plan_type": "free"},
            }))
            ag_raw.write_text(json.dumps({
                "fetched_at": (now - timedelta(minutes=25)).isoformat(),
                "groups": {},
            }))
            ag_state.write_text(json.dumps({"auth_failed": True}))

            with (
                mock.patch.object(mobile_usage, "RAW", raw),
                mock.patch.object(mobile_usage, "CODEX_RAW", codex_raw),
                mock.patch.object(mobile_usage, "KIMI_RAW", kimi_raw),
                mock.patch.object(mobile_usage, "CURSOR_RAW", cursor_raw),
                mock.patch.object(antigravity_usage, "RAW", ag_raw),
                mock.patch.object(antigravity_usage, "STATE_FILE", ag_state),
                mock.patch.object(mobile_usage, "load_vendors", return_value={k: True for k in mobile_usage.VENDORS}),
            ):
                payload = mobile_usage.summary_payload(now)

        self.assertEqual(len(payload["items"]), 11)
        by_id = {item["id"]: item for item in payload["items"]}

        for slot in ("codex_5h", "codex_7d"):
            self.assertEqual(by_id[slot]["status"], "free_plan")
            self.assertIsNone(by_id[slot]["used_pct"])
            self.assertIsNone(by_id[slot]["time_pct"])
            self.assertEqual(by_id[slot]["pace_level"], "unknown")
            self.assertTrue(by_id[slot]["stale"])

        for slot in ("ag_gemini_5h", "ag_gemini_7d", "ag_claude_5h", "ag_claude_7d"):
            self.assertEqual(by_id[slot]["status"], "auth_failed")
            self.assertTrue(by_id[slot]["stale"])
            self.assertIsNotNone(by_id[slot]["updated_at"])

        for slot in ("claude_5h", "claude_7d", "kimi_5h", "kimi_30d", "grok_7d"):
            self.assertEqual(by_id[slot]["status"], "no_data")
            self.assertFalse(by_id[slot]["stale"])
            self.assertIsNone(by_id[slot]["updated_at"])

    def test_mobile_server_http_routing_and_headers(self):
        now = datetime(2026, 12, 5, 17, 20, tzinfo=mobile_usage.SHANGHAI)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "last_fetch.json"
            codex_raw = root / "codex_last_fetch.json"
            kimi_raw = root / "kimi_last_fetch.json"
            cursor_raw = root / "cursor_last_fetch.json"
            ag_raw = root / "antigravity_last_fetch.json"
            ag_state = root / ".antigravity_state.json"

            raw.write_text(json.dumps({
                "five_hour": {"utilization": 25.0, "resets_at": (now + timedelta(hours=2)).isoformat()},
                "private_token": "top-secret-token",
            }))

            with (
                mock.patch.object(mobile_usage, "RAW", raw),
                mock.patch.object(mobile_usage, "CODEX_RAW", codex_raw),
                mock.patch.object(mobile_usage, "KIMI_RAW", kimi_raw),
                mock.patch.object(mobile_usage, "CURSOR_RAW", cursor_raw),
                mock.patch.object(antigravity_usage, "RAW", ag_raw),
                mock.patch.object(antigravity_usage, "STATE_FILE", ag_state),
                mock.patch.object(mobile_usage, "load_vendors", return_value={k: True for k in mobile_usage.VENDORS}),
            ):
                server = ThreadingHTTPServer(("127.0.0.1", 0), mobile_server.Handler)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                port = server.server_address[1]
                try:
                    def fetch(path, accept=None):
                        headers = {"Accept": accept} if accept is not None else {}
                        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers)
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            return resp.status, dict(resp.headers), resp.read().decode("utf-8")

                    for path in ("/", "/usage", "/usage/"):
                        status, headers, body = fetch(path, accept="*/*")
                        self.assertEqual(status, 200)
                        self.assertEqual(headers["Content-Type"], "text/plain; charset=utf-8")
                        self.assertEqual(headers["Cache-Control"], "no-store")
                        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                        self.assertIn("用量 · 北京时间", body)

                    for path, accept in (
                        ("/usage?format=json", None),
                        ("/?format=json", None),
                        ("/usage/?format=json", None),
                        ("/json", None),
                        ("/usage/json", None),
                        ("/usage/json/", None),
                        ("/usage", "application/json"),
                        ("/", "text/plain, application/json;q=0.9"),
                    ):
                        status, headers, body = fetch(path, accept=accept)
                        self.assertEqual(status, 200)
                        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
                        self.assertEqual(headers["Cache-Control"], "no-store")
                        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                        self.assertNotIn("top-secret-token", body)
                        parsed = json.loads(body)
                        self.assertEqual(parsed["schema_version"], 1)
                        self.assertEqual(len(parsed["items"]), 11)

                    for bad_path in ("/unknown", "/unknown?format=json", "/usage/other"):
                        req = urllib.request.Request(f"http://127.0.0.1:{port}{bad_path}")
                        with self.assertRaises(urllib.error.HTTPError) as ctx:
                            urllib.request.urlopen(req, timeout=5)
                        self.assertEqual(ctx.exception.code, 404)
                finally:
                    server.shutdown()
                    server.server_close()


if __name__ == "__main__":
    unittest.main()
