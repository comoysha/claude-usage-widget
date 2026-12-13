import fcntl
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

import antigravity_usage
import render
import vendor_config
from PIL import Image


def _sample_report(remaining=0.5):
    return {
        "status": "SUCCESS",
        "command": {"name": "usage", "data": {"groups": [
            {"name": "Gemini Models", "buckets": [
                {"window": "5h", "remaining_fraction": remaining},
            ]},
        ]}},
    }


class AntigravityUsageTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.raw = self.root / "antigravity_last_fetch.json"
        self.state = self.root / ".antigravity_state.json"
        self.lock = self.root / ".antigravity_fetch.lock"
        for target, value in (
            ("RAW", self.raw),
            ("STATE_FILE", self.state),
            ("LOCK_FILE", self.lock),
        ):
            patcher = mock.patch.object(antigravity_usage, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_cli_report_preserves_model_groups_and_ignores_epoch_reset(self):
        report = {
            "status": "SUCCESS",
            "command": {"name": "usage", "data": {"groups": [
                {"name": "Gemini Models", "buckets": [
                    {"window": "5h", "remaining_fraction": 0.75,
                     "reset_time": "2026-11-27T13:19:25Z"},
                    {"window": "weekly", "remaining_fraction": 0.25},
                    {"window": "unavailable", "remaining_fraction": 0.5},
                ]},
                {"name": "Claude and GPT models", "buckets": [
                    {"window": "5h", "remaining_fraction": 1,
                     "reset_time": "1970-01-01T00:00:00Z"},
                    {"window": "weekly", "remaining_fraction": 0, "disabled": True},
                ]},
            ]}},
        }
        groups = antigravity_usage.parse_report(report)
        self.assertEqual(groups["Gemini Models"]["5h"]["used_pct"], 25)
        self.assertEqual(groups["Gemini Models"]["weekly"]["used_pct"], 75)
        self.assertEqual(groups["Claude and GPT models"], {
            "5h": {"used_pct": 0, "resets_at": None},
        })

        self.raw.write_text(json.dumps({
            "groups": groups,
            "fetched_at": "2026-11-27T18:45:00+08:00",
        }))
        with mock.patch.object(render.imggen, "HERE", self.root):
            reset = groups["Gemini Models"]["5h"]["resets_at"]
            rows = render.antigravity_section(render.antigravity_windows(reset - 9000))
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[0], "Google Antigravity · 更新于 11-27 18:45 北京时间")
        self.assertEqual(rows[2::2], ["---", "---"])
        self.assertTrue(all(row.startswith("| image=") and "width=" in row
                            for row in rows[1::2]))
        self.assertFalse(self.root.joinpath("antigravity_1_weekly_panel.png").exists())
        with Image.open(self.root / "antigravity_1_5h_panel.png") as image:
            self.assertEqual(image.format, "PNG")
            self.assertAlmostEqual(image.info["dpi"][0], 144, places=0)

    def test_existing_vendor_choices_are_kept_when_new_provider_is_missing(self):
        path = self.root / "vendor_state.json"
        path.write_text('{"claude": false, "grok": true}')
        state = vendor_config.load_vendors(path)
        self.assertFalse(state["claude"])
        self.assertTrue(state["grok"])
        self.assertTrue(state["antigravity_gemini"])
        self.assertTrue(state["antigravity_claude"])
        self.assertNotIn("antigravity", state)

    def test_legacy_antigravity_vendor_flag_migrates_to_split_vendors(self):
        path = self.root / "vendor_state.json"
        path.write_text('{"claude": true, "antigravity": false}')
        state = vendor_config.load_vendors(path)
        self.assertTrue(state["claude"])
        self.assertFalse(state["antigravity_gemini"])
        self.assertFalse(state["antigravity_claude"])

        # Explicit split keys override the legacy antigravity key independently.
        path.write_text('{"antigravity": false, "antigravity_gemini": true}')
        override = vendor_config.load_vendors(path)
        self.assertTrue(override["antigravity_gemini"])
        self.assertFalse(override["antigravity_claude"])

        # Independent toggle preserves the sibling split key.
        path.write_text('{"antigravity_gemini": false, "antigravity_claude": true}')
        independent = vendor_config.load_vendors(path)
        self.assertFalse(independent["antigravity_gemini"])
        self.assertTrue(independent["antigravity_claude"])

    def test_only_antigravity_splits_gemini_and_claude_groups_in_menubar(self):
        snapshot = {
            "groups": {
                "Gemini Models": {"5h": {"used_pct": 25, "resets_at": 8600},
                                  "weekly": {"used_pct": 5}},
                "Claude and GPT models": {"5h": {"used_pct": 10},
                                          "weekly": {"used_pct": 75}},
            },
            "fetched_at": "2026-12-05T17:10:00+08:00",
        }
        state = dict.fromkeys(vendor_config.VENDORS, False)
        state["antigravity_gemini"] = True
        state["antigravity_claude"] = True
        output = io.StringIO()
        self.raw.write_text(json.dumps(snapshot))
        with (
            mock.patch.object(render, "load_vendors", return_value=state),
            mock.patch.object(render.time, "time", return_value=500),
            mock.patch.object(render.imggen, "HERE", self.root),
            mock.patch.object(render, "send_usage_alerts"),
            mock.patch.object(render.imggen, "combined_menubar_icon",
                              wraps=render.imggen.combined_menubar_icon) as menubar,
            redirect_stdout(output),
        ):
            render.main()
            used, elapsed = menubar.call_args.kwargs["antigravity_five"]
            self.assertEqual(used, 25)
            self.assertAlmostEqual(elapsed, 55)
            self.assertEqual(menubar.call_args.kwargs["antigravity_seven"], (5, None))
            self.assertEqual(menubar.call_args.kwargs["antigravity_claude_five"], (10, None))
            self.assertEqual(menubar.call_args.kwargs["antigravity_claude_seven"], (75, None))
            with Image.open(self.root / "menubar.png") as image:
                self.assertEqual(image.height, 44)
                self.assertGreaterEqual(image.width, 296)
            rendered = output.getvalue()
            self.assertIn("\nGoogle Antigravity (Gemini) · 更新于 12-05 17:10 北京时间\n", rendered)
            self.assertIn("\nGoogle Antigravity (Claude / GPT) · 更新于 12-05 17:10 北京时间\n", rendered)
            self.assertTrue((self.root / "antigravity_gemini_0_5h_panel.png").is_file())
            self.assertTrue((self.root / "antigravity_gemini_0_weekly_panel.png").is_file())
            self.assertTrue((self.root / "antigravity_claude_0_5h_panel.png").is_file())
            self.assertTrue((self.root / "antigravity_claude_0_weekly_panel.png").is_file())

    def test_split_antigravity_vendors_toggle_independently_in_render(self):
        snapshot = {
            "groups": {
                "Gemini Models": {"5h": {"used_pct": 25, "resets_at": 8600}},
                "Claude and GPT models": {"weekly": {"used_pct": 75}},
            },
            "fetched_at": "2026-12-05T17:10:00+08:00",
        }
        self.raw.write_text(json.dumps(snapshot))

        # Only Gemini enabled
        gemini_only = dict.fromkeys(vendor_config.VENDORS, False)
        gemini_only["antigravity_gemini"] = True
        out_gemini = io.StringIO()
        with (
            mock.patch.object(render, "load_vendors", return_value=gemini_only),
            mock.patch.object(render.time, "time", return_value=500),
            mock.patch.object(render.imggen, "HERE", self.root),
            mock.patch.object(render, "send_usage_alerts"),
            mock.patch.object(render.imggen, "combined_menubar_icon",
                              wraps=render.imggen.combined_menubar_icon) as menubar,
            redirect_stdout(out_gemini),
        ):
            render.main()
        self.assertIsNotNone(menubar.call_args.kwargs["antigravity_five"])
        self.assertIsNone(menubar.call_args.kwargs["antigravity_claude_five"])
        self.assertIsNone(menubar.call_args.kwargs["antigravity_claude_seven"])
        gemini_sections, gemini_menu = out_gemini.getvalue().split("\n---\n供应商\n", 1)
        self.assertIn("Google Antigravity (Gemini) · 更新于", gemini_sections)
        self.assertNotIn("Google Antigravity (Claude / GPT)", gemini_sections)
        self.assertIn("param1=antigravity_gemini terminal=false refresh=true checked=true", gemini_menu)
        self.assertIn("param1=antigravity_claude terminal=false refresh=true checked=false", gemini_menu)
        self.assertTrue((self.root / "antigravity_gemini_0_5h_panel.png").is_file())
        self.assertFalse((self.root / "antigravity_claude_0_weekly_panel.png").exists())

        # Only Claude/GPT enabled
        claude_only = dict.fromkeys(vendor_config.VENDORS, False)
        claude_only["antigravity_claude"] = True
        out_claude = io.StringIO()
        with (
            mock.patch.object(render, "load_vendors", return_value=claude_only),
            mock.patch.object(render.time, "time", return_value=500),
            mock.patch.object(render.imggen, "HERE", self.root),
            mock.patch.object(render, "send_usage_alerts"),
            mock.patch.object(render.imggen, "combined_menubar_icon",
                              wraps=render.imggen.combined_menubar_icon) as menubar,
            redirect_stdout(out_claude),
        ):
            render.main()
        self.assertIsNone(menubar.call_args.kwargs["antigravity_five"])
        self.assertIsNone(menubar.call_args.kwargs["antigravity_seven"])
        self.assertEqual(menubar.call_args.kwargs["antigravity_claude_seven"], (75.0, None))
        claude_sections, claude_menu = out_claude.getvalue().split("\n---\n供应商\n", 1)
        self.assertIn("Google Antigravity (Claude / GPT) · 更新于", claude_sections)
        self.assertNotIn("Google Antigravity (Gemini)", claude_sections)
        self.assertIn("param1=antigravity_gemini terminal=false refresh=true checked=false", claude_menu)
        self.assertIn("param1=antigravity_claude terminal=false refresh=true checked=true", claude_menu)
        self.assertTrue((self.root / "antigravity_claude_0_weekly_panel.png").is_file())

    def test_split_antigravity_empty_states_and_section_filtering(self):
        snapshot = {
            "groups": {
                "Gemini Models": {"5h": {"used_pct": 12}},
                "Claude and GPT models": {"weekly": {"used_pct": 90}},
            },
            "fetched_at": "2026-12-05T17:10:00+08:00",
        }
        self.raw.write_text(json.dumps(snapshot))
        windows = render.antigravity_windows(500)
        with mock.patch.object(render.imggen, "HERE", self.root):
            gemini_rows = render.antigravity_section(windows, vendor_key="antigravity_gemini")
            claude_rows = render.antigravity_section(windows, vendor_key="antigravity_claude")
        self.assertEqual(len(gemini_rows), 2)
        self.assertTrue(gemini_rows[0].startswith("Google Antigravity (Gemini) · 更新于"))
        self.assertEqual(len(claude_rows), 2)
        self.assertTrue(claude_rows[0].startswith("Google Antigravity (Claude / GPT) · 更新于"))

        # When only Gemini data exists, Claude/GPT section degrades independently to 暂无数据.
        self.raw.write_text(json.dumps({
            "groups": {"Gemini Models": {"5h": {"used_pct": 12}}},
            "fetched_at": "2026-12-05T17:10:00+08:00",
        }))
        both = dict.fromkeys(vendor_config.VENDORS, False)
        both["antigravity_gemini"] = True
        both["antigravity_claude"] = True
        out = io.StringIO()
        with (
            mock.patch.object(render, "load_vendors", return_value=both),
            mock.patch.object(render.time, "time", return_value=500),
            mock.patch.object(render.imggen, "HERE", self.root),
            mock.patch.object(render, "send_usage_alerts"),
            redirect_stdout(out),
        ):
            render.main()
        self.assertIn("Google Antigravity (Gemini) · 更新于", out.getvalue())
        self.assertIn("Google Antigravity (Claude / GPT) · 暂无数据", out.getvalue())

        # When only one split vendor is enabled and has no data, top bar reflects it.
        self.raw.unlink()
        only_claude = dict.fromkeys(vendor_config.VENDORS, False)
        only_claude["antigravity_claude"] = True
        out_muted = io.StringIO()
        with (
            mock.patch.object(render, "load_vendors", return_value=only_claude),
            mock.patch.object(render.imggen, "HERE", self.root),
            mock.patch.object(render, "send_usage_alerts"),
            redirect_stdout(out_muted),
        ):
            render.main()
        self.assertTrue(out_muted.getvalue().startswith("Antigravity (Claude / GPT) | color=#8E8E93"))

    def test_antigravity_usage_main_runs_if_either_split_vendor_enabled(self):
        only_claude = dict.fromkeys(vendor_config.VENDORS, False)
        only_claude["antigravity_claude"] = True
        with (
            mock.patch.object(antigravity_usage, "load_vendors", return_value=only_claude),
            mock.patch.object(antigravity_usage, "_fetch_with_meta", return_value=({}, False, 0)) as fetch_mock,
        ):
            self.assertEqual(antigravity_usage.main([]), 0)
            fetch_mock.assert_called_once()

        all_off = dict.fromkeys(vendor_config.VENDORS, False)
        with (
            mock.patch.object(antigravity_usage, "load_vendors", return_value=all_off),
            mock.patch.object(antigravity_usage, "_fetch_with_meta") as fetch_mock,
        ):
            self.assertEqual(antigravity_usage.main([]), 0)
            fetch_mock.assert_not_called()

    def test_antigravity_exhausted_claude_group_does_not_mask_gemini_quota(self):
        snapshot = {
            "groups": {
                "Gemini Models": {
                    "5h": {"used_pct": 4.83, "resets_at": 8600},
                    "weekly": {"used_pct": 1.58, "resets_at": 300000},
                },
                "Claude and GPT models": {
                    "weekly": {"used_pct": 100, "resets_at": 300000},
                },
            },
            "fetched_at": "2026-12-13T15:40:00+08:00",
        }
        state = dict.fromkeys(vendor_config.VENDORS, False)
        state["antigravity_gemini"] = True
        state["antigravity_claude"] = True
        output = io.StringIO()
        self.raw.write_text(json.dumps(snapshot))
        with (
            mock.patch.object(render, "load_vendors", return_value=state),
            mock.patch.object(render.time, "time", return_value=500),
            mock.patch.object(render.imggen, "HERE", self.root),
            mock.patch.object(render, "send_usage_alerts"),
            mock.patch.object(render.imggen, "combined_menubar_icon",
                              wraps=render.imggen.combined_menubar_icon) as menubar,
            redirect_stdout(output),
        ):
            render.main()
            self.assertAlmostEqual(menubar.call_args.kwargs["antigravity_five"][0], 4.83)
            self.assertAlmostEqual(menubar.call_args.kwargs["antigravity_seven"][0], 1.58)
            self.assertIsNone(menubar.call_args.kwargs["antigravity_claude_five"])
            self.assertEqual(menubar.call_args.kwargs["antigravity_claude_seven"][0], 100.0)
            with Image.open(self.root / "menubar.png") as image:
                self.assertEqual(image.height, 44)
                # 3 columns: A5h, A7d, and AC7d (expanded past 3*74=222 so 100% never clips)
                self.assertGreater(image.width, 222)

    def test_antigravity_only_claude_group_still_renders_menubar_icon(self):
        snapshot = {
            "groups": {
                "Claude and GPT models": {"weekly": {"used_pct": 100}},
            },
            "fetched_at": "2026-12-13T15:40:00+08:00",
        }
        state = dict.fromkeys(vendor_config.VENDORS, False)
        state["antigravity_claude"] = True
        output = io.StringIO()
        self.raw.write_text(json.dumps(snapshot))
        with (
            mock.patch.object(render, "load_vendors", return_value=state),
            mock.patch.object(render.time, "time", return_value=500),
            mock.patch.object(render.imggen, "HERE", self.root),
            mock.patch.object(render, "send_usage_alerts"),
            mock.patch.object(render.imggen, "combined_menubar_icon",
                              wraps=render.imggen.combined_menubar_icon) as menubar,
            redirect_stdout(output),
        ):
            render.main()
            self.assertIsNone(menubar.call_args.kwargs["antigravity_five"])
            self.assertIsNone(menubar.call_args.kwargs["antigravity_seven"])
            self.assertIsNone(menubar.call_args.kwargs["antigravity_claude_five"])
            self.assertEqual(menubar.call_args.kwargs["antigravity_claude_seven"], (100.0, None))
            self.assertTrue(output.getvalue().startswith(" | image="))

    def test_antigravity_multiple_non_claude_groups_prefer_remaining_quota(self):
        snapshot = {
            "groups": {
                "Gemini Pro": {"5h": {"used_pct": 100}, "weekly": {"used_pct": 100}},
                "Gemini Flash": {"5h": {"used_pct": 12}, "weekly": {"used_pct": 4}},
                "Claude and GPT models": {"weekly": {"used_pct": 100}},
            },
            "fetched_at": "2026-12-13T15:40:00+08:00",
        }
        self.raw.write_text(json.dumps(snapshot))
        windows = render.antigravity_windows(500)
        cols = render.antigravity_menubar_columns(windows)
        self.assertEqual(cols["gemini_5h"], (12.0, None))
        self.assertEqual(cols["gemini_weekly"], (4.0, None))
        self.assertEqual(cols["claude_weekly"], (100.0, None))
        self.assertNotIn("claude_5h", cols)

    def test_classify_failure_treats_token_refresh_eof_as_transient_not_auth(self):
        log_text = (
            'I1205 02:17:17.100 1 printmode.go:410] Print mode: not authenticated, trying silent auth\n'
            'W1205 02:17:17.424 108 browser.go:256] token refresh failed due to network error: '
            'Post "https://oauth2.googleapis.com/token": EOF\n'
            'W1205 02:17:17.424 108 keyring.go:74] keyringAuth: token validation failed due to network error '
            '(token may still be valid): Post "https://oauth2.googleapis.com/token": EOF\n'
            'W1205 02:17:17.424 1 printmode.go:428] Print mode: not logged in and no controlling terminal; '
            'cannot complete interactive login\n'
        )
        kind, msg = antigravity_usage.classify_failure(
            stdout='{"status":"ERROR","error":"authentication required"}',
            stderr="error: authentication required",
            log_text=log_text,
        )
        self.assertEqual(kind, "transient")
        self.assertIn("网络波动", msg)

    def test_classify_failure_detects_explicit_invalid_grant_as_auth(self):
        log_text = (
            'I1205 09:00:00.100 1 printmode.go:410] Print mode: not authenticated, trying silent auth\n'
            'W1205 09:00:00.400 108 browser.go:256] oauth2: "invalid_grant" "Token has been expired or revoked."\n'
            'W1205 09:00:00.401 1 printmode.go:428] Print mode: not logged in and no controlling terminal\n'
        )
        kind, msg = antigravity_usage.classify_failure(stderr="", log_text=log_text)
        self.assertEqual(kind, "auth")
        self.assertIn("认证失效", msg)

    def test_classify_failure_detects_logged_out_without_network_error_as_auth(self):
        log_text = (
            'I1205 09:00:00.100 1 printmode.go:410] Print mode: not authenticated, trying silent auth\n'
            'W1205 09:00:00.120 1 printmode.go:428] Print mode: not logged in and no controlling terminal; '
            'cannot complete interactive login\n'
        )
        kind, msg = antigravity_usage.classify_failure(
            stderr="error: authentication required", log_text=log_text,
        )
        self.assertEqual(kind, "auth")
        self.assertIn("认证失效", msg)

    def test_classify_failure_ignores_startup_not_logged_in_noise_after_oauth_success(self):
        log_text = (
            'W1205 17:00:48.438 67 cache.go:269] error getting token source: You are not logged into Antigravity.\n'
            'I1205 17:00:48.512 1 server_oauth.go:226] OAuth: authenticated successfully as user@example.com\n'
            'E1205 17:00:49.000 1 printmode.go:298] unknown backend failure\n'
        )
        kind, _ = antigravity_usage.classify_failure(stderr="unknown backend failure", log_text=log_text)
        self.assertEqual(kind, "transient")

    def test_headless_env_and_open_guard_block_browser_launch(self):
        captured = {}

        def fake_exec(cmd, *, cwd, env, timeout):
            captured["cmd"] = cmd
            captured["env"] = env
            captured["timeout"] = timeout
            # Verify the PATH-prepended `open` guard blocks execution safely.
            open_path = Path(env["PATH"].split(os.pathsep)[0]) / "open"
            self.assertTrue(open_path.is_file())
            guard = subprocess.run(
                [str(open_path), "https://accounts.google.com/o/oauth2/auth"],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(guard.returncode, 0)
            self.assertIn(antigravity_usage.OPEN_BLOCK_MARKER, guard.stderr)
            return subprocess.CompletedProcess(
                args=cmd, returncode=0, stdout=json.dumps(_sample_report(0.4)), stderr="",
            )

        with (
            mock.patch.dict(os.environ, {"SSH_TTY": "/dev/ttys001"}, clear=False),
            mock.patch.object(antigravity_usage, "_exec_cli", side_effect=fake_exec),
        ):
            payload = antigravity_usage._run_usage_cli("/usr/bin/agy")

        self.assertEqual(payload["groups"]["Gemini Models"]["5h"]["used_pct"], 60)
        env = captured["env"]
        self.assertEqual(env["CI"], "true")
        self.assertEqual(env["NO_BROWSER"], "true")
        self.assertEqual(env["BROWSER"], "/usr/bin/false")
        self.assertEqual(env["AGY_CLI_DISABLE_AUTO_UPDATE"], "true")
        self.assertIn("SSH_CONNECTION", env)
        self.assertNotIn("SSH_TTY", env)
        self.assertIn("--log-file", captured["cmd"])
        log_file_path = Path(captured["cmd"][captured["cmd"].index("--log-file") + 1])
        self.assertFalse(log_file_path.exists())

    def test_transient_eof_recovers_with_backoff_retry(self):
        eof_proc = subprocess.CompletedProcess(
            args=["agy"], returncode=1,
            stdout='{"status":"ERROR","error":"Post \\"https://oauth2.googleapis.com/token\\": EOF"}',
            stderr="",
        )
        ok_proc = subprocess.CompletedProcess(
            args=["agy"], returncode=0,
            stdout=json.dumps(_sample_report(0.5)), stderr="",
        )
        with (
            mock.patch.object(antigravity_usage.shutil, "which", return_value="/usr/bin/agy"),
            mock.patch.object(antigravity_usage, "_exec_cli", side_effect=[eof_proc, ok_proc]) as exec_mock,
            mock.patch.object(antigravity_usage.time, "sleep") as sleep_mock,
        ):
            result = antigravity_usage.fetch_usage(now=1_800_000_000.0)

        self.assertEqual(exec_mock.call_count, 2)
        sleep_mock.assert_called_once_with(antigravity_usage.RETRY_DELAYS_S[0])
        self.assertEqual(result["groups"]["Gemini Models"]["5h"]["used_pct"], 50)
        self.assertIn("fetched_at", result)
        self.assertIn("observed_at", result)
        saved = antigravity_usage.load_state()
        self.assertEqual(saved["consecutive_failures"], 0)
        self.assertFalse(saved["auth_failed"])

    def test_timeout_exhausting_budget_does_not_immediately_retry(self):
        clock = iter([100.0, 130.0, 130.0])
        with (
            mock.patch.object(antigravity_usage.shutil, "which", return_value="/usr/bin/agy"),
            mock.patch.object(
                antigravity_usage, "_exec_cli",
                side_effect=subprocess.TimeoutExpired("agy", 30),
            ) as exec_mock,
            mock.patch.object(antigravity_usage.time, "monotonic", side_effect=lambda: next(clock)),
            mock.patch.object(antigravity_usage.time, "sleep") as sleep_mock,
        ):
            result = antigravity_usage.fetch_usage(now=1_800_000_000.0)

        self.assertEqual(exec_mock.call_count, 1)
        sleep_mock.assert_not_called()
        self.assertEqual(result["error_kind"], "transient")
        self.assertIn("超时", result["error"])

    def test_sustained_transient_failures_enter_cooldown_and_preserve_snapshot(self):
        old_snapshot = {
            "groups": {"Gemini Models": {"5h": {"used_pct": 12.0, "resets_at": None}}},
            "fetched_at": "2026-12-05T08:26:00+08:00",
            "observed_at": "2026-12-05T08:26:00+08:00",
        }
        self.raw.write_text(json.dumps(old_snapshot))
        eof_proc = subprocess.CompletedProcess(
            args=["agy"], returncode=1, stdout="",
            stderr='Post "https://oauth2.googleapis.com/token": EOF',
        )
        t0 = 1_800_000_000.0
        with (
            mock.patch.object(antigravity_usage.shutil, "which", return_value="/usr/bin/agy"),
            mock.patch.object(antigravity_usage, "_exec_cli", return_value=eof_proc) as exec_mock,
            mock.patch.object(antigravity_usage.time, "sleep"),
        ):
            # 1st failed tick -> consecutive=1, cooldown=0
            r1 = antigravity_usage.fetch_usage(now=t0)
            self.assertEqual(r1["error_kind"], "transient")
            self.assertEqual(exec_mock.call_count, antigravity_usage.MAX_ATTEMPTS)
            # 2nd failed tick -> consecutive=2, cooldown=10m
            r2 = antigravity_usage.fetch_usage(now=t0 + 300)
            self.assertEqual(r2["error_kind"], "transient")
            self.assertEqual(exec_mock.call_count, antigravity_usage.MAX_ATTEMPTS * 2)
            # Inside cooldown window -> does not invoke agy
            r3 = antigravity_usage.fetch_usage(now=t0 + 360)
            self.assertTrue(r3.get("cooldown"))
            self.assertEqual(exec_mock.call_count, antigravity_usage.MAX_ATTEMPTS * 2)
            # --force bypasses cooldown immediately
            antigravity_usage.fetch_usage(force=True, now=t0 + 365)
            self.assertEqual(exec_mock.call_count, antigravity_usage.MAX_ATTEMPTS * 3)

        # Existing good snapshot was never overwritten.
        self.assertEqual(json.loads(self.raw.read_text()), old_snapshot)

    def test_explicit_auth_failure_stops_immediately_and_marks_relogin(self):
        auth_proc = subprocess.CompletedProcess(
            args=["agy"], returncode=1, stdout="",
            stderr='oauth2: "invalid_grant" "Token has been expired or revoked."',
        )
        t0 = 1_800_000_000.0
        with (
            mock.patch.object(antigravity_usage.shutil, "which", return_value="/usr/bin/agy"),
            mock.patch.object(antigravity_usage, "_exec_cli", return_value=auth_proc) as exec_mock,
            mock.patch.object(antigravity_usage.time, "sleep") as sleep_mock,
        ):
            result = antigravity_usage.fetch_usage(now=t0)

        exec_mock.assert_called_once()
        sleep_mock.assert_not_called()
        self.assertEqual(result["error_kind"], "auth")
        state = antigravity_usage.load_state()
        self.assertTrue(state["auth_failed"])
        self.assertEqual(state["cooldown_until"], t0 + antigravity_usage.AUTH_COOLDOWN_S)

        rows = render.antigravity_section({}, render.antigravity_error())
        self.assertEqual(rows[0], "Google Antigravity · 重新登录 | color=#8E8E93")
        self.assertIn("认证失效", rows[1])

    def test_single_flight_lock_skips_duplicate_background_invocation(self):
        with self.lock.open("a+") as held:
            fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                with mock.patch.object(antigravity_usage, "_exec_cli") as exec_mock:
                    payload, should_emit, code = antigravity_usage._fetch_with_meta(force=False)
                exec_mock.assert_not_called()
                self.assertFalse(should_emit)
                self.assertEqual(code, 0)
                self.assertTrue(payload.get("skipped"))
            finally:
                fcntl.flock(held.fileno(), fcntl.LOCK_UN)

    def test_fresh_cache_throttles_without_rewriting_snapshot(self):
        now_ts = 1_800_000_000.0
        fresh_iso = datetime.fromtimestamp(now_ts - 60, antigravity_usage.SHANGHAI).isoformat()
        self.raw.write_text(json.dumps({
            "groups": {"Gemini Models": {"5h": {"used_pct": 10, "resets_at": None}}},
            "fetched_at": fresh_iso,
            "observed_at": fresh_iso,
        }))
        with mock.patch.object(antigravity_usage, "_exec_cli") as exec_mock:
            payload, should_emit, code = antigravity_usage._fetch_with_meta(force=False, now=now_ts)
        exec_mock.assert_not_called()
        self.assertFalse(should_emit)
        self.assertEqual(code, 0)
        self.assertEqual(payload["groups"]["Gemini Models"]["5h"]["used_pct"], 10)

    def test_antigravity_section_shows_error_detail_when_empty(self):
        self.raw.write_text('{"error": "Antigravity 用量查询超时"}')
        rows = render.antigravity_section({}, render.antigravity_error())
        self.assertEqual(rows, [
            "Google Antigravity · 暂无数据 | color=#8E8E93",
            "--Antigravity 用量查询超时 | color=#8E8E93",
        ])

    def test_antigravity_section_preserves_bars_and_adds_relogin_hint_on_auth_failure(self):
        self.raw.write_text(json.dumps({
            "groups": {"Gemini Models": {"5h": {"used_pct": 20, "resets_at": None}}},
            "fetched_at": "2026-12-05T17:10:00+08:00",
        }))
        antigravity_usage._save_state({
            **antigravity_usage.load_state(),
            "auth_failed": True,
            "last_error": "Antigravity 认证失效，请在终端运行 agy 重新登录",
        })
        with mock.patch.object(render.imggen, "HERE", self.root):
            rows = render.antigravity_section(render.antigravity_windows(1_800_000_000.0))
        self.assertEqual(rows[0], "Google Antigravity · 更新于 12-05 17:10 北京时间 · 需重新登录")
        self.assertIn("认证失效", rows[1])
        self.assertTrue(rows[2].startswith("| image="))


if __name__ == "__main__":
    unittest.main()
