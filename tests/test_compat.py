import base64
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import fetch_usage
import imggen
import render
import window_log
from PIL import Image


def make_panel(path):
    Image.new("RGBA", (20, 10), (0, 0, 0, 0)).save(path, dpi=(144, 144))
    return path


class ClaudePayloadTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patches = [
            mock.patch.object(fetch_usage, "DEBUG_LOG", Path(tmp.name) / "debug.log"),
            mock.patch.object(fetch_usage, "_system_proxy", return_value=None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    @mock.patch.object(fetch_usage.subprocess, "run")
    def test_region_403_is_not_auth_failure(self, run):
        run.return_value = mock.Mock(
            stdout='{"type":"error","error":{"type":"permission_error",'
                   '"details":{"error_code":"region_unavailable"}}}\n'
                   f"{fetch_usage.STATUS_MARKER}403",
            stderr="", returncode=0,
        )

        with self.assertRaises(fetch_usage.RegionUnavailableError):
            fetch_usage.curl_json("https://example.test/usage", "secret")

    def test_null_window_is_not_a_usable_cache_payload(self):
        self.assertFalse(fetch_usage._is_usable_usage({"five_hour": None}))

    def test_window_object_is_a_usable_cache_payload(self):
        self.assertTrue(
            fetch_usage._is_usable_usage(
                {"five_hour": {"utilization": 0, "resets_at": None}}
            )
        )

    def test_malformed_usage_is_not_a_usable_cache_payload(self):
        self.assertFalse(
            fetch_usage._is_usable_usage(
                {"five_hour": {"utilization": "not-a-number"}}
            )
        )

    @mock.patch.object(fetch_usage.time, "sleep")
    @mock.patch.object(fetch_usage.subprocess, "run")
    def test_curl_json_retries_transient_non_json_response(self, run, sleep):
        run.side_effect = [
            mock.Mock(stdout="<html>302 Found</html>", stderr="", returncode=0),
            mock.Mock(stdout='{"five_hour": {"utilization": 25}}', stderr="", returncode=0),
        ]

        result = fetch_usage.curl_json("https://example.test/usage", "secret")

        self.assertEqual(25, result["five_hour"]["utilization"])
        self.assertEqual(2, run.call_count)
        sleep.assert_called_once_with(fetch_usage.RETRY_DELAYS_S[0])

    @mock.patch.object(fetch_usage.time, "sleep")
    @mock.patch.object(fetch_usage.subprocess, "run")
    def test_curl_json_reports_failure_after_bounded_retries(self, run, sleep):
        run.return_value = mock.Mock(
            stdout="<html>302 Found</html>", stderr="", returncode=0
        )

        with self.assertRaisesRegex(fetch_usage.TransientFetchError, "连续 3 次非 JSON 响应"):
            fetch_usage.curl_json("https://example.test/usage", "secret")

        self.assertEqual(fetch_usage.REQUEST_ATTEMPTS, run.call_count)
        self.assertEqual(
            [mock.call(3), mock.call(10)], sleep.call_args_list
        )

    @mock.patch.object(fetch_usage.subprocess, "run")
    def test_curl_json_does_not_retry_explicit_auth_failure(self, run):
        run.return_value = mock.Mock(
            stdout=f'not authorized\n{fetch_usage.STATUS_MARKER}401',
            stderr="",
            returncode=0,
        )

        with self.assertRaisesRegex(fetch_usage.AuthenticationError, "HTTP 401"):
            fetch_usage.curl_json("https://example.test/usage", "secret")

        run.assert_called_once()

    @mock.patch.object(fetch_usage.time, "sleep")
    @mock.patch.object(fetch_usage.subprocess, "run")
    def test_curl_json_retries_cloudflare_challenge_403(self, run, sleep):
        run.side_effect = [
            mock.Mock(
                stdout=f"<!DOCTYPE html><title>Just a moment...</title>\n"
                       f"{fetch_usage.STATUS_MARKER}403",
                stderr="", returncode=0,
            ),
            mock.Mock(
                stdout=f'{{"five_hour": {{"utilization": 69}}}}\n{fetch_usage.STATUS_MARKER}200',
                stderr="", returncode=0,
            ),
        ]

        result = fetch_usage.curl_json("https://example.test/usage", "secret")

        self.assertEqual(69, result["five_hour"]["utilization"])
        self.assertEqual(2, run.call_count)

    @mock.patch.object(fetch_usage.subprocess, "run")
    def test_curl_json_json_403_is_auth_failure(self, run):
        run.return_value = mock.Mock(
            stdout=f'{{"type":"error","error":{{"type":"permission_error"}}}}\n'
                   f"{fetch_usage.STATUS_MARKER}403",
            stderr="", returncode=0,
        )

        with self.assertRaisesRegex(fetch_usage.AuthenticationError, "HTTP 403"):
            fetch_usage.curl_json("https://example.test/usage", "secret")

        run.assert_called_once()

    def test_transient_failure_reuses_last_good_payload(self):
        cached = {"five_hour": {"utilization": 21}}
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.object(fetch_usage, "STAMP", Path(tmp) / ".last_attempt"),
                mock.patch.object(fetch_usage, "recently_tried", return_value=False),
                mock.patch.object(fetch_usage, "get_session_key", return_value="secret"),
                mock.patch.object(
                    fetch_usage, "get_org", side_effect=fetch_usage.TransientFetchError("302")
                ),
                mock.patch.object(fetch_usage, "_last_good", return_value=cached),
            ):
                self.assertEqual(cached, fetch_usage.fetch_usage())


class RenderCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp_root = Path(self._tmp.name)
        vendors = {key: True for key in render.VENDORS}
        p1 = mock.patch.object(render, "load_vendors", return_value=vendors)
        p2 = mock.patch.object(
            render.antigravity_usage, "RAW", tmp_root / "missing-antigravity.json"
        )
        p3 = mock.patch.object(
            render.antigravity_usage,
            "STATE_FILE",
            tmp_root / ".antigravity_state.json",
        )
        p4 = mock.patch.object(
            render.antigravity_usage,
            "LOCK_FILE",
            tmp_root / ".antigravity_fetch.lock",
        )
        p5 = mock.patch.object(render, "HERE", tmp_root)
        p6 = mock.patch.object(render, "send_usage_alerts")
        for p in (p1, p2, p3, p4, p5, p6):
            p.start()
            self.addCleanup(p.stop)

    def test_claude_utilization_is_already_percentage_points(self):
        for percentage in (0, 0.5, 1.0, 2, 100):
            with self.subTest(percentage=percentage):
                payload = {
                    "five_hour": {
                        "utilization": percentage,
                        "resets_at": "2026-09-02T02:49:59+00:00",
                    }
                }

                used, _ = render.find_window(
                    payload, ("five_hour", "fiveHour")
                )
                logged, _ = window_log._extract(
                    payload, ("five_hour", "fiveHour")
                )

                self.assertEqual(float(percentage), used)
                self.assertEqual(float(percentage), logged)

    def test_claude_image_rows_are_separated_for_swiftbar(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            claude = root / "last_fetch.json"
            codex = root / "codex_last_fetch.json"
            claude.write_text(
                json.dumps(
                    {
                        "five_hour": {"utilization": 10},
                        "seven_day": {"utilization": 20},
                    }
                )
            )
            codex.write_text(
                json.dumps(
                    {
                        "rate_limits": {
                            "secondary": {
                                "used_percent": 30,
                                "window_minutes": 10080,
                            }
                        }
                    }
                )
            )

            output = io.StringIO()
            with (
                mock.patch.object(render, "RAW", claude),
                mock.patch.object(render, "CACHE", claude),
                mock.patch.object(render, "CODEX_RAW", codex),
                mock.patch.object(render, "KIMI_RAW", codex),
                mock.patch.object(render, "CURSOR_RAW", root / "missing-cursor.json"),
                mock.patch.object(render, "b64", return_value="menubar-data"),
                mock.patch.object(
                    render.imggen,
                    "combined_menubar_icon",
                    return_value=root / "menubar.png",
                ),
                mock.patch.object(
                    render.imggen,
                    "panel",
                    side_effect=lambda *args, **kwargs: root / args[3],
                ),
                mock.patch.object(
                    render,
                    "panel_image_line",
                    side_effect=lambda path: "PANEL:" + path.name,
                ),
                redirect_stdout(output),
            ):
                render.main()

            self.assertIn(
                "PANEL:claude_five_panel.png\n---\nPANEL:claude_seven_panel.png",
                output.getvalue(),
            )

    def test_codex_five_hour_window_gets_its_own_column_and_panel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            claude = root / "last_fetch.json"
            codex = root / "codex_last_fetch.json"
            claude.write_text(json.dumps({"five_hour": None}))
            codex.write_text(
                json.dumps(
                    {
                        "rate_limits": {
                            "primary": {
                                "used_percent": 100,
                                "window_minutes": 300,
                                "resets_at": 4102444800,
                            },
                            "secondary": {
                                "used_percent": 37,
                                "window_minutes": 10080,
                                "resets_at": 4102444800,
                            },
                        }
                    }
                )
            )

            output = io.StringIO()
            with (
                mock.patch.object(render, "RAW", claude),
                mock.patch.object(render, "CACHE", claude),
                mock.patch.object(render, "CODEX_RAW", codex),
                mock.patch.object(render, "KIMI_RAW", codex),
                mock.patch.object(render, "CURSOR_RAW", root / "missing-cursor.json"),
                mock.patch.object(render, "b64", return_value="menubar-data"),
                mock.patch.object(
                    render.imggen,
                    "combined_menubar_icon",
                    return_value=root / "menubar.png",
                ) as menubar,
                mock.patch.object(
                    render.imggen,
                    "panel",
                    side_effect=lambda *args, **kwargs: root / args[3],
                ),
                mock.patch.object(
                    render,
                    "panel_image_line",
                    side_effect=lambda path: "PANEL:" + path.name,
                ),
                redirect_stdout(output),
            ):
                render.main()

            self.assertIn(
                "PANEL:codex_five_panel.png\n---\nPANEL:codex_panel.png",
                output.getvalue(),
            )
            self.assertEqual(100.0, menubar.call_args.kwargs["codex_five"][0])
            self.assertEqual(37.0, menubar.call_args.args[2][0])

    def test_claude_failure_keeps_codex_panel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            claude = root / "last_fetch.json"
            codex = root / "codex_last_fetch.json"
            claude.write_text(
                json.dumps(
                    {"five_hour": None, "member_dashboard_available": False}
                )
            )
            codex.write_text(
                json.dumps(
                    {
                        "rate_limits": {
                            "secondary": {
                                "used_percent": 12,
                                "window_minutes": 10080,
                                "resets_at": 4102444800,
                            }
                        }
                    }
                )
            )

            output = io.StringIO()
            with (
                mock.patch.object(render, "RAW", claude),
                mock.patch.object(render, "CACHE", claude),
                mock.patch.object(render, "CODEX_RAW", codex),
                mock.patch.object(render, "KIMI_RAW", root / "missing-kimi.json"),
                mock.patch.object(render, "CURSOR_RAW", root / "missing-cursor.json"),
                mock.patch.object(render, "b64", return_value="image-data"),
                mock.patch.object(
                    render.imggen, "combined_menubar_icon", return_value=root / "menubar.png"
                ) as menubar,
                mock.patch.object(
                    render.imggen,
                    "panel",
                    side_effect=lambda *args, **kwargs: make_panel(root / "codex-panel.png"),
                ) as panel,
                redirect_stdout(output),
            ):
                render.main()

            text = output.getvalue()
            self.assertIn("Claude Code · 无数据", text)
            self.assertNotIn("待确认字段", text)
            self.assertNotIn("顶层键", text)
            self.assertIn("立即刷新", text)
            self.assertIn("width=10.0 height=5.0", text)
            panel.assert_called_once()
            self.assertEqual(panel.call_args.args[2], "Codex")
            self.assertFalse(menubar.call_args.kwargs["show_claude"])

    def test_malformed_claude_usage_keeps_codex_panel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            claude = root / "last_fetch.json"
            codex = root / "codex_last_fetch.json"
            claude.write_text(
                json.dumps({"five_hour": {"utilization": "not-a-number"}})
            )
            codex.write_text(
                json.dumps(
                    {
                        "rate_limits": {
                            "primary": {
                                "used_percent": 12,
                                "window_minutes": 10080,
                                "resets_at": 4102444800,
                            }
                        }
                    }
                )
            )

            output = io.StringIO()
            with (
                mock.patch.object(render, "RAW", claude),
                mock.patch.object(render, "CACHE", claude),
                mock.patch.object(render, "CODEX_RAW", codex),
                mock.patch.object(render, "KIMI_RAW", root / "missing-kimi.json"),
                mock.patch.object(render, "CURSOR_RAW", root / "missing-cursor.json"),
                mock.patch.object(render, "b64", return_value="image-data"),
                mock.patch.object(
                    render.imggen, "combined_menubar_icon", return_value=root / "menubar.png"
                ),
                mock.patch.object(
                    render.imggen,
                    "panel",
                    side_effect=lambda *args, **kwargs: make_panel(root / "codex-panel.png"),
                ) as panel,
                redirect_stdout(output),
            ):
                render.main()

            self.assertIn("Claude Code · 无数据", output.getvalue())
            self.assertIn("width=10.0 height=5.0", output.getvalue())
            self.assertEqual(panel.call_args.args[2], "Codex")

    def test_panel_image_line_uses_retina_point_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            panel = make_panel(Path(tmp) / "panel.png")
            line = render.panel_image_line(panel)
            encoded = base64.b64encode(panel.read_bytes()).decode()
            self.assertEqual(f"| image={encoded} width=10.0 height=5.0", line)

    def test_claude_windows_render_as_two_short_retina_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            win = {
                "used": 25,
                "time": 50,
                "rem": "2h30m",
                "ucol": imggen.OK,
                "verdict": "↓ 落后 · 有余量",
                "vcol": imggen.OK,
            }
            with mock.patch.object(imggen, "HERE", root):
                five = imggen.panel(
                    win, None, "Claude Code", "five.png", single_window="five"
                )
                seven = imggen.panel(
                    None, win, None, "seven.png", single_window="seven"
                )
                codex = imggen.panel(
                    None, win, "Codex", "codex.png", only_weekly=True
                )

            with (
                Image.open(five) as five_image,
                Image.open(seven) as seven_image,
                Image.open(codex) as codex_image,
            ):
                self.assertLessEqual(five_image.height, codex_image.height)
                self.assertLess(seven_image.height, codex_image.height)
                self.assertEqual(five_image.info.get("dpi"), codex_image.info.get("dpi"))
                self.assertEqual(seven_image.info.get("dpi"), codex_image.info.get("dpi"))

    def test_menubar_icon_hides_claude_columns_and_separators(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(imggen, "HERE", Path(tmp)):
                hidden = imggen.combined_menubar_icon(
                    (None, None), (None, None), (16, 27), show_claude=False
                )
                with Image.open(hidden) as image:
                    self.assertEqual((74, 44), image.size)

                full = imggen.combined_menubar_icon(
                    (10, 20), (30, 40), (16, 27), show_claude=True
                )
                with Image.open(full) as image:
                    self.assertEqual((222, 44), image.size)

                with_codex_five = imggen.combined_menubar_icon(
                    (10, 20), (30, 40), (16, 27), show_claude=True, codex_five=(100, 50)
                )
                with Image.open(with_codex_five) as image:
                    self.assertEqual((296, 44), image.size)

                with_kimi = imggen.combined_menubar_icon(
                    (10, 20), (30, 40), (16, 27), show_claude=True,
                    kimi_five=(0, 5), kimi_cycle=(5, 1),
                )
                with Image.open(with_kimi) as image:
                    self.assertEqual((370, 44), image.size)

    def test_kimi_cycle_window_gets_its_own_column_and_panels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            claude = root / "last_fetch.json"
            kimi = root / "kimi_last_fetch.json"
            claude.write_text(json.dumps({"five_hour": None}))
            # Mid-cycle: 15 of 30 days elapsed, so the pace clock reads ~50%.
            now = datetime.now(timezone.utc)
            cycle_start = (now - timedelta(days=15)).isoformat()
            cycle_reset = (now + timedelta(days=15)).isoformat()
            kimi.write_text(json.dumps({
                "five_hour": {"utilization": 10,
                              "resets_at": "2026-10-19T12:00:00+00:00"},
                "cycle": {"utilization": 40,
                          "resets_at": cycle_reset,
                          "starts_at": cycle_start},
            }))

            output = io.StringIO()
            with (
                mock.patch.object(render, "RAW", claude),
                mock.patch.object(render, "CACHE", claude),
                mock.patch.object(render, "CODEX_RAW", root / "missing-codex.json"),
                mock.patch.object(render, "KIMI_RAW", kimi),
                mock.patch.object(render, "CURSOR_RAW", root / "missing-cursor.json"),
                mock.patch.object(render, "b64", return_value="menubar-data"),
                mock.patch.object(
                    render.imggen, "combined_menubar_icon",
                    return_value=root / "menubar.png",
                ) as menubar,
                mock.patch.object(
                    render.imggen,
                    "panel",
                    side_effect=lambda *args, **kwargs: root / args[3],
                ),
                mock.patch.object(
                    render,
                    "panel_image_line",
                    side_effect=lambda path: "PANEL:" + path.name,
                ),
                redirect_stdout(output),
            ):
                render.main()

            self.assertIn(
                "PANEL:kimi_five_panel.png\n---\nPANEL:kimi_cycle_panel.png",
                output.getvalue(),
            )
            self.assertEqual(10.0, menubar.call_args.kwargs["kimi_five"][0])
            # The cycle window's elapsed time comes from starts_at..resets_at
            # (mid-cycle of a 30-day span ≈ 50%).
            self.assertAlmostEqual(
                50.0, menubar.call_args.kwargs["kimi_cycle"][1], delta=1.0
            )

    def test_kimi_failure_shows_muted_row_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            claude = root / "last_fetch.json"
            kimi = root / "kimi_last_fetch.json"
            claude.write_text(json.dumps({"five_hour": None}))
            kimi.write_text(json.dumps({"error": "Kimi 认证失效 (HTTP 401)"}))

            output = io.StringIO()
            with (
                mock.patch.object(render, "load_vendors", return_value=dict.fromkeys(render.VENDORS, True)),
                mock.patch.object(render, "RAW", claude),
                mock.patch.object(render, "CACHE", claude),
                mock.patch.object(render, "CODEX_RAW", root / "missing-codex.json"),
                mock.patch.object(render, "KIMI_RAW", kimi),
                mock.patch.object(render, "CURSOR_RAW", root / "missing-cursor.json"),
                mock.patch.object(render, "b64", return_value="menubar-data"),
                mock.patch.object(
                    render.imggen, "combined_menubar_icon",
                    return_value=root / "menubar.png",
                ) as menubar,
                mock.patch.object(
                    render.imggen,
                    "panel",
                    side_effect=lambda *args, **kwargs: make_panel(root / "p.png"),
                ),
                redirect_stdout(output),
            ):
                render.main()

            self.assertIn("Kimi · 重新登录", output.getvalue())
            self.assertTrue(output.getvalue().startswith("用量 |"))
            menubar.assert_not_called()

    def test_cursor_weekly_gets_g7d_column_and_panel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            claude = root / "last_fetch.json"
            cursor = root / "cursor_last_fetch.json"
            claude.write_text(json.dumps({"five_hour": None}))
            now = datetime.now(timezone.utc)
            start = (now - timedelta(days=1)).isoformat()
            reset = (now + timedelta(days=6)).isoformat()
            cursor.write_text(json.dumps({
                "seven_day": {"utilization": 9.81581798483207,
                              "resets_at": reset, "starts_at": start},
                "plan": "Premium",
                "included_usage_period": "weekly",
            }))

            output = io.StringIO()
            with (
                mock.patch.object(render, "RAW", claude),
                mock.patch.object(render, "CACHE", claude),
                mock.patch.object(render, "CODEX_RAW", root / "missing-codex.json"),
                mock.patch.object(render, "KIMI_RAW", root / "missing-kimi.json"),
                mock.patch.object(render, "CURSOR_RAW", cursor),
                mock.patch.object(render, "b64", return_value="menubar-data"),
                mock.patch.object(
                    render.imggen, "combined_menubar_icon",
                    return_value=root / "menubar.png",
                ) as menubar,
                mock.patch.object(
                    render.imggen,
                    "panel",
                    side_effect=lambda *args, **kwargs: root / args[3],
                ) as panel,
                mock.patch.object(
                    render,
                    "panel_image_line",
                    side_effect=lambda path: "PANEL:" + path.name,
                ),
                redirect_stdout(output),
            ):
                render.main()

            self.assertIn("PANEL:cursor_panel.png", output.getvalue())
            used, elapsed = menubar.call_args.kwargs["cursor_seven"]
            self.assertAlmostEqual(9.81581798483207, used)
            # 1 of 7 days elapsed ≈ 14%.
            self.assertAlmostEqual(100.0 / 7.0, elapsed, delta=1.0)
            self.assertEqual("Grok", panel.call_args.args[2])
            self.assertEqual("Weekly usage limit", panel.call_args.kwargs["seven_title"])

    def test_cursor_auth_failure_shows_muted_row_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            claude = root / "last_fetch.json"
            cursor = root / "cursor_last_fetch.json"
            claude.write_text(json.dumps({"five_hour": None}))
            cursor.write_text(json.dumps({"error": "Cursor 认证失效 (HTTP 401)"}))

            output = io.StringIO()
            with (
                mock.patch.object(render, "RAW", claude),
                mock.patch.object(render, "CACHE", claude),
                mock.patch.object(render, "CODEX_RAW", root / "missing-codex.json"),
                mock.patch.object(render, "KIMI_RAW", root / "missing-kimi.json"),
                mock.patch.object(render, "CURSOR_RAW", cursor),
                mock.patch.object(render, "b64", return_value="menubar-data"),
                mock.patch.object(
                    render.imggen, "combined_menubar_icon",
                    return_value=root / "menubar.png",
                ) as menubar,
                mock.patch.object(
                    render.imggen,
                    "panel",
                    side_effect=lambda *args, **kwargs: make_panel(root / "p.png"),
                ),
                redirect_stdout(output),
            ):
                render.main()

            self.assertIn("Grok · 重新登录", output.getvalue())
            if menubar.called:
                self.assertIsNone(menubar.call_args.kwargs.get("cursor_seven"))

    def test_menubar_icon_adds_g7d_column(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(imggen, "HERE", Path(tmp)):
                with_g = imggen.combined_menubar_icon(
                    (10, 20), (30, 40), (16, 27), show_claude=True,
                    cursor_seven=(9.8, 14),
                )
                with Image.open(with_g) as image:
                    self.assertEqual((296, 44), image.size)

    def test_menubar_icon_splits_antigravity_without_clipping(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(imggen, "HERE", Path(tmp)):
                legacy_antigravity = imggen.combined_menubar_icon(
                    (None, None), (None, None), None, show_claude=False,
                    antigravity_five=(5, 20), antigravity_seven=(2, 30),
                )
                with Image.open(legacy_antigravity) as image:
                    self.assertEqual((148, 44), image.size)

                split_antigravity = imggen.combined_menubar_icon(
                    (None, None), (None, None), None, show_claude=False,
                    antigravity_five=(5, 20), antigravity_seven=(2, 30),
                    antigravity_claude_seven=(100, 50),
                )
                with Image.open(split_antigravity) as image:
                    self.assertEqual(44, image.height)
                    # Third column "AC7d 100%" expands beyond 74px so the % sign is not clipped.
                    self.assertGreater(image.width, 222)
                    # Rightmost column should have non-transparent text pixels inside bounds
                    # and a clean 2px right margin before the image edge.
                    alpha = image.getchannel("A")
                    self.assertEqual(alpha.crop((image.width - 1, 0, image.width, 44)).getbbox(), None)

    def test_compat_isolates_antigravity_state_and_watchdog_mode(self):
        tmp_root = Path(self._tmp.name)
        repo_root = Path(render.__file__).resolve().parent
        self.assertEqual(tmp_root / ".antigravity_state.json", render.antigravity_usage.STATE_FILE)
        self.assertEqual(tmp_root / ".antigravity_fetch.lock", render.antigravity_usage.LOCK_FILE)
        self.assertEqual(tmp_root, render.HERE)
        self.assertNotEqual(repo_root, render.HERE)

        # Even if an auth-failed state is written to the isolated STATE_FILE,
        # it stays inside tmp_root and does not touch repo_root/.antigravity_state.json.
        render.antigravity_usage.STATE_FILE.write_text(
            json.dumps({"auth_failed": True, "last_error": "fake"}),
            encoding="utf-8",
        )
        self.assertTrue(render.antigravity_usage.load_state().get("auth_failed"))
        self.assertEqual(
            tmp_root / ".antigravity_state.json",
            render.antigravity_usage.STATE_FILE,
        )

    def test_autorepair_health_maps_split_antigravity_vendors(self):
        from autorepair import health

        tmp_root = Path(self._tmp.name)
        vendor_state = tmp_root / "vendor_state.json"
        vendor_state.write_text(
            json.dumps({
                "claude": False,
                "codex": False,
                "kimi": False,
                "grok": False,
                "antigravity_gemini": False,
                "antigravity_claude": True,
            }),
            encoding="utf-8",
        )
        mapped = health._load_enabled_vendors(tmp_root)
        self.assertTrue(mapped["antigravity"])
        self.assertFalse(mapped["antigravity_gemini"])
        self.assertTrue(mapped["antigravity_claude"])


class CursorFetchTests(unittest.TestCase):
    def test_normalize_maps_weekly_percent_and_ms_reset(self):
        import fetch_cursor_usage as fcu

        period = {
            "billingCycleStart": "1793156082693",
            "billingCycleEnd": "1793760882693",
            "planUsage": {"totalPercentUsed": 9.81581798483207},
            "displayMessage": "You've used 10% of your included usage",
        }
        plan = {
            "planInfo": {
                "planName": "Premium",
                "includedUsagePeriod": "INCLUDED_USAGE_PERIOD_WEEKLY",
                "includedUsageResetsAt": "1793760882693",
            }
        }
        out = fcu.normalize(period, plan)
        self.assertEqual("Premium", out["plan"])
        self.assertEqual("weekly", out["included_usage_period"])
        self.assertAlmostEqual(9.81581798483207, out["seven_day"]["utilization"])
        self.assertTrue(out["seven_day"]["resets_at"].startswith("2026-11-04"))
        self.assertTrue(out["seven_day"]["starts_at"].startswith("2026-10-28"))

    def test_decrypt_passes_through_legacy_plaintext_jwt(self):
        import fetch_cursor_usage as fcu

        jwt = "aaa.bbb.ccc"
        self.assertEqual(jwt, fcu._decrypt_safe_storage(jwt))

    def test_decrypt_roundtrips_v10_safe_storage_blob(self):
        import base64
        import hashlib
        import subprocess
        from unittest import mock

        import fetch_cursor_usage as fcu

        plain = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1In0.sig"
        key = "test-cursor-safe-storage-key"
        dk = hashlib.pbkdf2_hmac("sha1", key.encode(), b"saltysalt", 1003, 16)
        pad = 16 - (len(plain) % 16)
        padded = plain.encode() + bytes([pad]) * pad
        enc = subprocess.check_output(
            ["openssl", "enc", "-e", "-aes-128-cbc",
             "-K", dk.hex(), "-iv", "20" * 16, "-nopad"],
            input=padded,
        )
        blob = fcu.SAFE_STORAGE_PREFIX + base64.b64encode(b"v10" + enc).decode()
        with mock.patch.object(fcu, "_safe_storage_key", return_value=key):
            self.assertEqual(plain, fcu._decrypt_safe_storage(blob))


if __name__ == "__main__":
    unittest.main()
