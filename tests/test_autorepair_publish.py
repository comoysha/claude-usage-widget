"""Unit tests for Orca precheck hook and autorepair.publish pipeline."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from autorepair import health, publish, state


def _init_git_repo(path: Path) -> str:
    subprocess.run(["git", "init", "-q"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(path), check=True)
    (path / ".gitignore").write_text(".autorepair/\n", encoding="utf-8")
    (path / "force_refresh.sh").write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
    (path / "fetch_cursor_usage.py").write_text("print('grok')\n", encoding="utf-8")
    (path / "tests").mkdir()
    (path / "tests" / "test_ok.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): self.assertTrue(True)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=str(path), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(path), check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(path), text=True).strip()


class OrcaPrecheckTests(unittest.TestCase):
    def _write_json(self, path: Path, payload: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")

    def test_healthy_skips_agent_and_writes_heartbeat(self):
        now = 1_750_000_000.0
        fresh_iso = datetime.fromtimestamp(now - 30, tz=timezone.utc).isoformat()
        sent: List[Dict[str, Any]] = []

        def fake_sender(title, md, level="info", note=""):
            sent.append({"title": title, "md": md, "level": level})
            return True

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_json(root / ".autorepair" / "config.json", {"enabled": True})
            self._write_json(
                root / "cursor_last_fetch.json",
                {"seven_day": {"utilization": 20.0}, "observed_at": fresh_iso},
            )
            should_wake, summary = health.evaluate_orca_precheck(
                repo_root=root,
                retry_failed=False,
                now=now,
                enabled_vendors={"grok": True},
                sender=fake_sender,
            )
            self.assertFalse(should_wake)
            self.assertEqual(summary["precheck_action"], "skip_healthy")
            self.assertTrue((root / ".autorepair" / "heartbeat.json").is_file())
            self.assertEqual(sent, [])

    def test_disabled_config_skips_agent_even_when_unhealthy(self):
        now = 1_750_000_000.0
        fresh_iso = datetime.fromtimestamp(now - 30, tz=timezone.utc).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_json(root / ".autorepair" / "config.json", {"enabled": False})
            self._write_json(
                root / "cursor_last_fetch.json",
                {"error": "401 unauthorized", "observed_at": fresh_iso},
            )
            should_wake, summary = health.evaluate_orca_precheck(
                repo_root=root,
                retry_failed=False,
                now=now,
                enabled_vendors={"grok": True},
                sender=lambda *a, **kw: True,
            )
            self.assertFalse(should_wake)
            self.assertEqual(summary["precheck_action"], "skip_disabled")

    def test_unhealthy_enabled_wakes_agent_and_notifies_once(self):
        now = 1_750_000_000.0
        fresh_iso = datetime.fromtimestamp(now - 30, tz=timezone.utc).isoformat()
        sent: List[Dict[str, Any]] = []

        def fake_sender(title, md, level="info", note=""):
            sent.append({"title": title, "md": md, "level": level})
            return True

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_json(root / ".autorepair" / "config.json", {"enabled": True, "notify_cooldown_sec": 3600})
            self._write_json(
                root / "cursor_last_fetch.json",
                {"error": "401 unauthorized", "observed_at": fresh_iso},
            )
            should_wake, summary = health.evaluate_orca_precheck(
                repo_root=root,
                retry_failed=False,
                now=now,
                enabled_vendors={"grok": True},
                sender=fake_sender,
            )
            self.assertTrue(should_wake)
            self.assertEqual(summary["precheck_action"], "wake_agent")
            self.assertEqual(len(sent), 1)
            self.assertIn("grok", sent[0]["title"])

            # Second call within cooldown wakes agent (still not needs_attention) without duplicate alert
            should_wake2, _ = health.evaluate_orca_precheck(
                repo_root=root,
                retry_failed=False,
                now=now + 60,
                enabled_vendors={"grok": True},
                sender=fake_sender,
            )
            self.assertTrue(should_wake2)
            self.assertEqual(len(sent), 1)

            # Once marked needs_attention, precheck skips waking agent
            state.transition_incident("grok", "needs_attention", repo_root=root, now=now + 120)
            should_wake3, summary3 = health.evaluate_orca_precheck(
                repo_root=root,
                retry_failed=False,
                now=now + 180,
                enabled_vendors={"grok": True},
                sender=fake_sender,
            )
            self.assertFalse(should_wake3)
            self.assertEqual(summary3["precheck_action"], "skip_needs_attention")


class PublishPipelineTests(unittest.TestCase):
    def test_report_unfixable_marks_needs_attention_and_notifies(self):
        sent: List[Dict[str, Any]] = []

        def fake_sender(title, md, level="info", note=""):
            sent.append({"title": title, "md": md, "level": level})
            return True

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            res = publish.report_unfixable(
                vendor="grok",
                root_cause="all local sessions expired",
                manual_action="Re-login to Grok Build CLI",
                main_repo=root,
                sender=fake_sender,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(state.load_incident("grok", root)["state"], "needs_attention")
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0]["level"], "warning")

    def test_publish_gate_failure_records_attempt_and_notifies_error(self):
        sent: List[Dict[str, Any]] = []
        cmds: List[List[str]] = []

        def fake_sender(title, md, level="info", note=""):
            sent.append({"title": title, "md": md, "level": level})
            return True

        def fake_runner(cmd, cwd, timeout=120):
            cmds.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = _init_git_repo(root)
            # Modify a file outside grok whitelist -> diff gate must fail
            (root / "other.py").write_text("x = 1\n", encoding="utf-8")

            res = publish.publish_fix(
                vendor="grok",
                base=base,
                root_cause="bad change",
                worktree=root,
                main_repo=root,
                skip_live=True,
                runner=fake_runner,
                sender=fake_sender,
            )
            self.assertFalse(res["ok"])
            self.assertEqual(res["stage"], "gates")
            self.assertEqual(cmds, [])
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0]["level"], "error")

    def test_publish_auto_merge_success_and_refresh(self):
        sent: List[Dict[str, Any]] = []
        cmds: List[List[str]] = []

        def fake_sender(title, md, level="info", note=""):
            sent.append({"title": title, "md": md, "level": level})
            return True

        def fake_runner(cmd, cwd, timeout=120):
            cmds.append(cmd)
            if cmd[:3] == ["gh", "pr", "create"]:
                return subprocess.CompletedProcess(cmd, 0, stdout="https://github.com/u/r/pull/42\n", stderr="")
            if cmd[:2] == ["git", "rev-parse"]:
                return subprocess.CompletedProcess(cmd, 0, stdout="abc123456789\n", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = _init_git_repo(root)
            (root / ".autorepair").mkdir()
            (root / ".autorepair" / "config.json").write_text(
                json.dumps({"enabled": True, "auto_merge": True}),
                encoding="utf-8",
            )
            (root / "fetch_cursor_usage.py").write_text("print('grok fixed')\n", encoding="utf-8")

            res = publish.publish_fix(
                vendor="grok",
                base=base,
                root_cause="prefer CLI session token",
                worktree=root,
                main_repo=root,
                skip_live=True,
                review_approved=True,
                runner=fake_runner,
                sender=fake_sender,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["stage"], "merged")
            self.assertEqual(res["pr_url"], "https://github.com/u/r/pull/42")
            self.assertEqual(state.load_incident("grok", root)["state"], "done")
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0]["level"], "success")
            self.assertTrue(any(c[:3] == ["gh", "pr", "merge"] for c in cmds))
            self.assertTrue(any(c[:2] == ["git", "pull"] for c in cmds))

    def test_publish_refresh_failure_rolls_back_main_repo(self):
        sent: List[Dict[str, Any]] = []
        cmds: List[List[str]] = []

        def fake_sender(title, md, level="info", note=""):
            sent.append({"title": title, "md": md, "level": level})
            return True

        def fake_runner(cmd, cwd, timeout=120):
            cmds.append(cmd)
            if cmd[:3] == ["gh", "pr", "create"]:
                return subprocess.CompletedProcess(cmd, 0, stdout="https://github.com/u/r/pull/43\n", stderr="")
            if cmd[:2] == ["git", "rev-parse"]:
                return subprocess.CompletedProcess(cmd, 0, stdout="deadbeef1234\n", stderr="")
            if cmd[0] == "bash" and "force_refresh.sh" in cmd[1]:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="refresh boom")
            return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = _init_git_repo(root)
            (root / ".autorepair").mkdir()
            (root / ".autorepair" / "config.json").write_text(
                json.dumps({"enabled": True, "auto_merge": True}),
                encoding="utf-8",
            )
            (root / "fetch_cursor_usage.py").write_text("print('grok fixed')\n", encoding="utf-8")

            res = publish.publish_fix(
                vendor="grok",
                base=base,
                root_cause="broken refresh",
                worktree=root,
                main_repo=root,
                skip_live=True,
                runner=fake_runner,
                sender=fake_sender,
            )
            self.assertFalse(res["ok"])
            self.assertEqual(res["stage"], "refresh")
            self.assertIn(["git", "reset", "--hard", "deadbeef1234"], cmds)
            self.assertEqual(sent[0]["level"], "error")


if __name__ == "__main__":
    unittest.main()
