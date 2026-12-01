import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import antigravity_usage
import render
import vendor_config
from PIL import Image


class AntigravityUsageTests(unittest.TestCase):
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

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot.json"
            path.write_text(json.dumps({"groups": groups}))
            with (
                mock.patch.object(antigravity_usage, "RAW", path),
                mock.patch.object(render.imggen, "HERE", path.parent),
            ):
                reset = groups["Gemini Models"]["5h"]["resets_at"]
                rows = render.antigravity_section(render.antigravity_windows(reset - 9000))
            self.assertEqual(len(rows), 6)
            self.assertEqual(rows[0], "Google Antigravity")
            self.assertEqual(rows[2::2], ["---", "---"])
            self.assertTrue(all(row.startswith("| image=") and "width=" in row
                                for row in rows[1::2]))
            self.assertFalse(path.with_name("antigravity_1_weekly_panel.png").exists())
            with Image.open(path.with_name("antigravity_1_5h_panel.png")) as image:
                self.assertEqual(image.format, "PNG")
                self.assertAlmostEqual(image.info["dpi"][0], 144, places=0)

    def test_existing_vendor_choices_are_kept_when_new_provider_is_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "vendor_state.json"
            path.write_text('{"claude": false, "grok": true}')
            state = vendor_config.load_vendors(path)
        self.assertFalse(state["claude"])
        self.assertTrue(state["grok"])
        self.assertTrue(state["antigravity"])

    def test_only_antigravity_shows_both_top_columns_for_the_most_used_groups(self):
        snapshot = {"groups": {
            "Gemini Models": {"5h": {"used_pct": 25, "resets_at": 8600},
                              "weekly": {"used_pct": 5}},
            "Claude and GPT models": {"5h": {"used_pct": 10},
                                      "weekly": {"used_pct": 75}},
        }}
        state = dict.fromkeys(vendor_config.VENDORS, False)
        state["antigravity"] = True
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            snapshot_path = root / "snapshot.json"
            snapshot_path.write_text(json.dumps(snapshot))
            with (
                mock.patch.object(render, "load_vendors", return_value=state),
                mock.patch.object(render.time, "time", return_value=500),
                mock.patch.object(antigravity_usage, "RAW", snapshot_path),
                mock.patch.object(render.imggen, "HERE", root),
                mock.patch.object(render, "send_usage_alerts"),
                mock.patch.object(render.imggen, "combined_menubar_icon",
                                  wraps=render.imggen.combined_menubar_icon) as menubar,
                redirect_stdout(output),
            ):
                render.main()
                used, elapsed = menubar.call_args.kwargs["antigravity_five"]
                self.assertEqual(used, 25)
                self.assertAlmostEqual(elapsed, 55)
                self.assertEqual(menubar.call_args.kwargs["antigravity_seven"], (75, None))
                with Image.open(root / "menubar.png") as image:
                    self.assertEqual(image.size, (148, 44))
                self.assertIn("\nGoogle Antigravity\n", output.getvalue())

    def test_fetch_usage_retries_once_on_timeout(self):
        report = {
            "status": "SUCCESS",
            "command": {"name": "usage", "data": {"groups": [
                {"name": "Gemini Models", "buckets": [
                    {"window": "5h", "remaining_fraction": 0.5},
                ]},
            ]}},
        }
        proc = subprocess.CompletedProcess(
            args=["agy"], returncode=0, stdout=json.dumps(report), stderr="",
        )
        with (
            mock.patch.object(antigravity_usage.shutil, "which", return_value="/usr/bin/agy"),
            mock.patch.object(
                antigravity_usage.subprocess, "run",
                side_effect=[subprocess.TimeoutExpired("agy", 50), proc],
            ) as run_mock,
        ):
            result = antigravity_usage.fetch_usage()
        self.assertEqual(run_mock.call_count, 2)
        self.assertEqual(result["groups"]["Gemini Models"]["5h"]["used_pct"], 50)

    def test_antigravity_section_shows_error_detail_when_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot.json"
            path.write_text('{"error": "Antigravity 用量查询超时"}')
            with mock.patch.object(antigravity_usage, "RAW", path):
                rows = render.antigravity_section({}, render.antigravity_error())
        self.assertEqual(rows, [
            "Google Antigravity · 暂无数据 | color=#8E8E93",
            "--Antigravity 用量查询超时 | color=#8E8E93",
        ])


if __name__ == "__main__":
    unittest.main()
