"""Unit tests for autorepair core modules (config, health, gates, state)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

from autorepair import config, gates, health, state


def _init_git_repo(path: Path) -> str:
    """Initialize a temporary git repo with baseline files and return base SHA."""
    subprocess.run(["git", "init", "-q"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(path), check=True)

    (path / "fetch_usage.py").write_text("print('claude')\n", encoding="utf-8")
    (path / "fetch_cursor_usage.py").write_text("print('grok')\n", encoding="utf-8")
    (path / "README.md").write_text("# Widget\n", encoding="utf-8")
    (path / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")
    (path / "tests").mkdir()
    (path / "tests" / "test_existing.py").write_text("import unittest\n", encoding="utf-8")
    (path / "autorepair").mkdir()
    (path / "autorepair" / "gates.py").write_text("# gates\n", encoding="utf-8")
    (path / ".github" / "workflows").mkdir(parents=True)
    (path / ".github" / "workflows" / "ci.yml").write_text("name: ci\n", encoding="utf-8")

    subprocess.run(["git", "add", "."], cwd=str(path), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(path), check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(path), text=True).strip()


class ConfigTests(unittest.TestCase):
    def test_load_config_merges_local_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_dir = root / ".autorepair"
            cfg_dir.mkdir()
            (cfg_dir / "config.json").write_text(
                json.dumps(
                    {
                        "enabled": True,
                        "max_attempts": 3,
                        "vendor_files": {"grok": ["fetch_cursor_usage.py"]},
                    }
                ),
                encoding="utf-8",
            )
            loaded = config.load_config(repo_root=root)
            self.assertTrue(loaded["enabled"])
            self.assertFalse(loaded["auto_merge"])
            self.assertEqual(loaded["max_attempts"], 3)
            self.assertEqual(loaded["vendor_files"]["grok"], ["fetch_cursor_usage.py"])
            self.assertIn("fetch_usage.py", loaded["vendor_files"]["claude"])


class HealthTests(unittest.TestCase):
    def _write_json(self, path: Path, payload: dict) -> None:
        path.write_text(json.dumps(payload), encoding="utf-8")

    def test_all_vendor_formats_healthy_and_heartbeat_written(self):
        now = 1_750_000_000.0
        iso_now = datetime.fromtimestamp(now - 60, tz=timezone.utc).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_json(
                root / "last_fetch.json",
                {"five_hour": {"utilization": 25.0}, "observed_at": iso_now},
            )
            self._write_json(
                root / "codex_last_fetch.json",
                {"rate_limits": {"primary": {"window_minutes": 300, "used_percent": 12}}, "observed_at": iso_now},
            )
            self._write_json(
                root / "kimi_last_fetch.json",
                {"cycle": {"used_pct": 40}, "observed_at": iso_now},
            )
            self._write_json(
                root / "cursor_last_fetch.json",
                {"seven_day": {"utilization": 55.5}, "observed_at": iso_now},
            )
            self._write_json(
                root / "antigravity_last_fetch.json",
                {"groups": {"Gemini": {"5h": {"used_pct": 10.0}}}, "observed_at": iso_now},
            )

            enabled = {k: True for k in health.VENDOR_SPECS}
            summary = health.run_health_check(repo_root=root, now=now, enabled_vendors=enabled)
            self.assertTrue(summary["healthy"])
            self.assertEqual(summary["unhealthy_vendors"], [])
            hb = json.loads((root / ".autorepair" / "heartbeat.json").read_text(encoding="utf-8"))
            self.assertTrue(hb["healthy"])
            self.assertEqual(set(hb["vendors"].keys()), set(health.VENDOR_SPECS.keys()))

    def test_stale_error_and_only_enabled_vendors_checked(self):
        now = 1_750_000_000.0
        stale_iso = datetime.fromtimestamp(now - 8000, tz=timezone.utc).isoformat()
        fresh_iso = datetime.fromtimestamp(now - 30, tz=timezone.utc).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # claude: stale
            self._write_json(
                root / "last_fetch.json",
                {"five_hour": {"utilization": 10}, "observed_at": stale_iso},
            )
            # grok: error field
            self._write_json(
                root / "cursor_last_fetch.json",
                {"error": "401 unauthorized", "observed_at": fresh_iso},
            )
            # kimi: disabled (even though missing, should be ignored)
            enabled = {"claude": True, "codex": False, "kimi": False, "grok": True, "antigravity": False}
            summary = health.run_health_check(repo_root=root, now=now, enabled_vendors=enabled)
            self.assertFalse(summary["healthy"])
            self.assertEqual(summary["unhealthy_vendors"], ["claude", "grok"])
            self.assertEqual(summary["vendors"]["claude"]["reason"], "stale")
            self.assertEqual(summary["vendors"]["grok"]["reason"], "error_field")
            self.assertNotIn("kimi", summary["vendors"])

    def test_invalid_usage_range_flagged(self):
        now = 1_750_000_000.0
        fresh_iso = datetime.fromtimestamp(now - 10, tz=timezone.utc).isoformat()
        res = health.evaluate_payload(
            "grok",
            {"seven_day": {"utilization": 150}, "observed_at": fresh_iso},
            now=now,
            stale_after_sec=7200,
        )
        self.assertFalse(res["healthy"])
        self.assertEqual(res["reason"], "no_valid_usage")

    def test_retry_failed_debounces_transient_error(self):
        now = 1_750_000_000.0
        fresh_iso = datetime.fromtimestamp(now - 5, tz=timezone.utc).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_json(root / "cursor_last_fetch.json", {"error": "timeout"})

            def fake_runner(cmd, cwd):
                self._write_json(
                    cwd / "cursor_last_fetch.json",
                    {"seven_day": {"utilization": 22}, "observed_at": fresh_iso},
                )
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            summary = health.run_health_check(
                repo_root=root,
                retry_failed=True,
                now=now,
                enabled_vendors={"grok": True},
                runner=fake_runner,
            )
            self.assertTrue(summary["healthy"])
            self.assertTrue(summary["vendors"]["grok"]["retried"])

    def test_precheck_cli_exit_codes(self):
        now = time.time()
        fresh_iso = datetime.fromtimestamp(now - 10, tz=timezone.utc).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_json(root / "vendor_state.json", {"claude": True, "codex": False, "kimi": False, "grok": False, "antigravity": False})
            # Missing snapshot -> exit 1 + JSON output
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = health.main(["--precheck", "--repo-root", str(root)])
            self.assertEqual(rc, 1)
            parsed = json.loads(buf.getvalue())
            self.assertFalse(parsed["healthy"])

            # Healthy snapshot -> exit 0
            self._write_json(root / "last_fetch.json", {"five_hour": {"utilization": 5}, "observed_at": fresh_iso})
            rc2 = health.main(["--precheck", "--repo-root", str(root)])
            self.assertEqual(rc2, 0)


class GatesTests(unittest.TestCase):
    def test_check_diff_allows_whitelisted_and_new_test(self):
        with tempfile.TemporaryDirectory() as tmp:
            wt = Path(tmp)
            base = _init_git_repo(wt)
            (wt / "fetch_cursor_usage.py").write_text("print('grok fixed')\n", encoding="utf-8")
            (wt / "tests" / "test_grok_fix.py").write_text("import unittest\n", encoding="utf-8")
            ok, errors = gates.check_diff(wt, base, "grok", config.DEFAULT_CONFIG)
            self.assertTrue(ok, errors)

    def test_check_diff_blocks_existing_test_modification(self):
        with tempfile.TemporaryDirectory() as tmp:
            wt = Path(tmp)
            base = _init_git_repo(wt)
            (wt / "tests" / "test_existing.py").write_text("# modified\n", encoding="utf-8")
            ok, errors = gates.check_diff(wt, base, "grok", config.DEFAULT_CONFIG)
            self.assertFalse(ok)
            self.assertTrue(any("existing test" in e for e in errors))

    def test_check_diff_blocks_protected_and_other_vendor_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            wt = Path(tmp)
            base = _init_git_repo(wt)
            (wt / "fetch_usage.py").write_text("# wrong vendor\n", encoding="utf-8")
            (wt / "autorepair" / "gates.py").write_text("# tampered\n", encoding="utf-8")
            (wt / "AGENTS.md").write_text("# tampered\n", encoding="utf-8")
            (wt / ".github" / "workflows" / "ci.yml").write_text("# tampered\n", encoding="utf-8")
            ok, errors = gates.check_diff(wt, base, "grok", config.DEFAULT_CONFIG)
            self.assertFalse(ok)
            self.assertGreaterEqual(len(errors), 4)

    def test_check_diff_blocks_agent_commit_and_deletion_and_runtime_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            wt = Path(tmp)
            base = _init_git_repo(wt)
            # Runtime file
            (wt / "cursor_last_fetch.json").write_text("{}", encoding="utf-8")
            (wt / ".env").write_text("FOO=bar\n", encoding="utf-8")
            # Deletion
            (wt / "README.md").unlink()
            ok, errors = gates.check_diff(wt, base, "grok", config.DEFAULT_CONFIG)
            self.assertFalse(ok)
            self.assertTrue(any("deletion" in e for e in errors))
            self.assertTrue(any("runtime/secret" in e for e in errors))

            # Agent commit (HEAD != base)
            subprocess.run(["git", "checkout", "--", "README.md"], cwd=str(wt), check=True)
            (wt / "cursor_last_fetch.json").unlink()
            (wt / ".env").unlink()
            (wt / "fetch_cursor_usage.py").write_text("print('committed')\n", encoding="utf-8")
            subprocess.run(["git", "add", "fetch_cursor_usage.py"], cwd=str(wt), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "agent commit"], cwd=str(wt), check=True)
            ok2, errors2 = gates.check_diff(wt, base, "grok", config.DEFAULT_CONFIG)
            self.assertFalse(ok2)
            self.assertTrue(any("HEAD" in e and "base" in e for e in errors2))

    def test_check_secrets_blocks_real_patterns_and_allows_test_mocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            wt = Path(tmp)
            base = _init_git_repo(wt)

            # Allowed mock in tests/
            (wt / "tests" / "test_mock_auth.py").write_text(
                'TOKEN = "Bearer test-mock-token-1234567890abcdef"\n'
                'KEY = "sk-ant-test-1234567890abcdef"\n',
                encoding="utf-8",
            )
            ok, findings = gates.check_secrets(wt, base)
            self.assertTrue(ok, findings)

            # Real-looking secrets in source file must be blocked
            (wt / "fetch_cursor_usage.py").write_text(
                'A = "sk-ant-api03-realSecretValue12345"\n'
                'B = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"\n'
                'C = "Bearer AbCdEfGhIjKlMnOpQrStUvWxYz012345"\n'
                'D = "https://open.feishu.cn/open-apis/bot/v2/hook/12345678-abcd-efgh"\n'
                'E = "sessionKey=sk-ant-sid01-abcdef123456"\n',
                encoding="utf-8",
            )
            ok2, findings2 = gates.check_secrets(wt, base)
            self.assertFalse(ok2)
            self.assertGreaterEqual(len(findings2), 5)


class StateTests(unittest.TestCase):
    def test_circuit_breaker_after_max_attempts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = {**config.DEFAULT_CONFIG, "max_attempts": 2}
            inc = state.open_or_get_incident("grok", "error_field", repo_root=root, now=1000.0)
            self.assertEqual(inc["state"], "discovered")

            inc1 = state.record_attempt("grok", repo_root=root, cfg=cfg, now=1010.0)
            self.assertEqual(inc1["attempts"], 1)
            self.assertEqual(inc1["state"], "repairing")

            inc2 = state.record_attempt("grok", repo_root=root, cfg=cfg, now=1020.0)
            self.assertEqual(inc2["attempts"], 2)
            self.assertEqual(inc2["state"], "repairing")

            inc3 = state.record_attempt("grok", repo_root=root, cfg=cfg, now=1030.0)
            self.assertEqual(inc3["attempts"], 3)
            self.assertEqual(inc3["state"], "needs_attention")

    def test_notify_cooldown_and_outbox_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = {**config.DEFAULT_CONFIG, "notify_cooldown_sec": 86400}
            sent_calls = []

            def ok_sender(title, markdown, level="warning", note=""):
                sent_calls.append((title, level))
                return True

            def fail_sender(title, markdown, level="warning", note=""):
                return False

            # First send fails -> queued in outbox
            r1 = state.notify_with_cooldown(
                "grok", "needs_attention", "Grok failed", "body",
                repo_root=root, cfg=cfg, now=1000.0, sender=fail_sender,
            )
            self.assertFalse(r1["sent"])
            self.assertTrue(r1["queued"])

            # Flush outbox succeeds
            flushed = state.flush_outbox(repo_root=root, sender=ok_sender, now=1100.0)
            self.assertEqual(flushed, {"sent": 1, "remaining": 0})
            self.assertEqual(len(sent_calls), 1)

            # Within 24h cooldown -> skipped
            r2 = state.notify_with_cooldown(
                "grok", "needs_attention", "Grok failed again", "body",
                repo_root=root, cfg=cfg, now=1100.0 + 3600, sender=ok_sender,
            )
            self.assertFalse(r2["sent"])
            self.assertEqual(r2["skipped"], "cooldown")
            self.assertEqual(len(sent_calls), 1)

            # After 24h cooldown -> sent again
            r3 = state.notify_with_cooldown(
                "grok", "needs_attention", "Grok still failing", "body",
                repo_root=root, cfg=cfg, now=1100.0 + 86401, sender=ok_sender,
            )
            self.assertTrue(r3["sent"])
            self.assertEqual(len(sent_calls), 2)


if __name__ == "__main__":
    unittest.main()
