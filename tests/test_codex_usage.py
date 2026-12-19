"""Unit tests for fetch_codex_usage.py PATH augmentation and app-server launch."""

from __future__ import annotations

import io
import json
import os
import unittest
from pathlib import Path
from unittest import mock

import fetch_codex_usage


class _FakeProc:
    def __init__(self, responses):
        self.stdin = io.StringIO()
        self._lines = [json.dumps(r) + "\n" for r in responses]
        self.stdout = io.StringIO("".join(self._lines))
        self.terminated = False

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.terminated = True


class CodexUsagePathTests(unittest.TestCase):
    def test_augmented_path_adds_standard_dirs_for_minimal_swiftbar_path(self):
        minimal = "/usr/bin:/bin:/usr/sbin:/sbin"
        result = fetch_codex_usage._augmented_path(minimal, extra_dir="/custom/codex/bin")
        parts = result.split(os.pathsep)

        self.assertEqual(parts[:4], ["/usr/bin", "/bin", "/usr/sbin", "/sbin"])
        self.assertIn("/custom/codex/bin", parts)
        self.assertIn("/opt/homebrew/bin", parts)
        self.assertIn("/usr/local/bin", parts)
        self.assertIn(str(Path.home() / ".local" / "bin"), parts)
        # No duplicate entries
        self.assertEqual(len(parts), len(set(parts)))

    def test_resolve_codex_bin_uses_augmented_path(self):
        captured = {}

        def fake_which(cmd, path=None):
            captured["cmd"] = cmd
            captured["path"] = path
            return "/opt/homebrew/bin/codex"

        with mock.patch.object(fetch_codex_usage.shutil, "which", side_effect=fake_which):
            resolved = fetch_codex_usage._resolve_codex_bin("/usr/bin:/bin")

        self.assertEqual(resolved, "/opt/homebrew/bin/codex")
        self.assertEqual(captured["cmd"], "codex")
        self.assertIn("/opt/homebrew/bin", captured["path"].split(os.pathsep))
        self.assertIn("/usr/local/bin", captured["path"].split(os.pathsep))

    def test_app_server_snapshot_passes_augmented_path_in_env(self):
        fake_proc = _FakeProc(
            [
                {"id": 1, "result": {}},
                {
                    "id": 2,
                    "result": {
                        "rateLimits": {
                            "limitId": "codex",
                            "primary": {
                                "usedPercent": 12,
                                "windowDurationMins": 300,
                                "resetsAt": 1797700000,
                            },
                            "secondary": {
                                "usedPercent": 45,
                                "windowDurationMins": 10080,
                                "resetsAt": 1798000000,
                            },
                            "planType": "plus",
                        }
                    },
                },
            ]
        )

        captured_kwargs = {}

        def fake_popen(cmd, **kwargs):
            captured_kwargs["cmd"] = cmd
            captured_kwargs["kwargs"] = kwargs
            return fake_proc

        fake_selector = mock.MagicMock()
        fake_selector.select.return_value = [(None, None)]

        with (
            mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}, clear=False),
            mock.patch.object(fetch_codex_usage, "CODEX_BIN", "/custom/bin/codex"),
            mock.patch.object(fetch_codex_usage.subprocess, "Popen", side_effect=fake_popen),
            mock.patch.object(
                fetch_codex_usage.selectors, "DefaultSelector", return_value=fake_selector
            ),
        ):
            snap = fetch_codex_usage.app_server_snapshot()

        env_path = captured_kwargs["kwargs"]["env"]["PATH"].split(os.pathsep)
        self.assertIn("/custom/bin", env_path)
        self.assertIn("/opt/homebrew/bin", env_path)
        self.assertIn("/usr/local/bin", env_path)
        self.assertEqual(snap["source"], "app-server")
        self.assertEqual(snap["rate_limits"]["primary"]["used_percent"], 12)
        self.assertEqual(snap["rate_limits"]["secondary"]["used_percent"], 45)
        self.assertTrue(fake_proc.terminated)

    def test_write_snapshot_atomically_persists_json(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "codex_last_fetch.json"
            payload = {"observed_at": "2026-12-19T22:00:00+08:00", "source": "app-server"}
            fetch_codex_usage._write_snapshot(payload, path=target)
            self.assertTrue(target.is_file())
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), payload)


if __name__ == "__main__":
    unittest.main()
