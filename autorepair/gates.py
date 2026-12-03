"""Deterministic merge gates and security checks for autorepair."""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import load_config
from .health import VENDOR_SPECS, check_vendor_snapshot, evaluate_payload

VENDOR_DISPLAY_NAMES = {
    "claude": "Claude",
    "codex": "Codex",
    "kimi": "Kimi",
    "grok": "Grok",
    "antigravity": "Google Antigravity",
}

FORBIDDEN_RUNTIME_PATTERNS = (
    "*_last_fetch.json",
    "last_fetch.json",
    "usage_raw.json",
    ".env",
    ".env.*",
    "vendor_state.json",
    "alert_state.json",
    "watchdog_state.json",
    "watchdog_mode.txt",
    ".autorepair/*",
    ".autorepair",
)

SECRET_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("anthropic_api_key", re.compile(r"sk-ant-[A-Za-z0-9_-]{10,}")),
    ("jwt_token", re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("bearer_token", re.compile(r"Bearer\s+([A-Za-z0-9._~+/=-]{20,})")),
    ("feishu_webhook", re.compile(r"https://open\.feishu\.cn/open-apis/bot/v2/hook/[A-Za-z0-9-]+")),
    ("session_key", re.compile(r"sessionKey=([A-Za-z0-9._%-]{12,})")),
]

TEST_FAKE_MARKERS = ("test-", "test_", "fake-", "fake_", "dummy-", "dummy_", "mock-", "mock_", "example")


def _git(wt: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(wt),
        capture_output=True,
        text=True,
        check=False,
    )


def _is_forbidden_runtime_file(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    name = Path(norm).name
    for pat in FORBIDDEN_RUNTIME_PATTERNS:
        if fnmatch.fnmatch(norm, pat) or fnmatch.fnmatch(name, pat):
            return True
    return False


def _is_tracked_at_base(wt: Path, base: str, rel_path: str) -> bool:
    proc = _git(wt, "cat-file", "-e", f"{base}:{rel_path}")
    return proc.returncode == 0


def check_diff(
    wt: Path,
    base: str,
    vendor: str,
    cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, List[str]]:
    """Validate git HEAD, file whitelist, no deletions/symlinks, no runtime files."""
    worktree = Path(wt)
    config = cfg if cfg is not None else load_config(repo_root=worktree)
    errors: List[str] = []

    head_proc = _git(worktree, "rev-parse", "HEAD")
    if head_proc.returncode != 0:
        return False, [f"git rev-parse HEAD failed: {head_proc.stderr.strip()}"]
    head_sha = head_proc.stdout.strip()

    base_proc = _git(worktree, "rev-parse", base)
    if base_proc.returncode != 0:
        return False, [f"git rev-parse {base} failed: {base_proc.stderr.strip()}"]
    base_sha = base_proc.stdout.strip()

    if head_sha != base_sha:
        errors.append(f"HEAD ({head_sha[:12]}) != base ({base_sha[:12]}): agent must not commit or switch branches")

    allowed_files = set((config.get("vendor_files") or {}).get(vendor, []))
    if not allowed_files:
        errors.append(f"unknown vendor or empty vendor_files whitelist for '{vendor}'")

    # Inspect tracked changes against base (staged + unstaged)
    diff_proc = _git(worktree, "diff", "--name-status", base_sha)
    if diff_proc.returncode != 0:
        return False, [f"git diff failed: {diff_proc.stderr.strip()}"]

    changed_entries: List[Tuple[str, str]] = []
    for line in diff_proc.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0]
        if status.startswith("R") or status.startswith("C"):
            # Rename/copy: treat old as deleted and new as added
            changed_entries.append(("D", parts[1]))
            changed_entries.append(("A", parts[2]))
        else:
            changed_entries.append((status, parts[1]))

    # Inspect untracked files
    status_proc = _git(worktree, "status", "--porcelain", "-uall")
    if status_proc.returncode != 0:
        return False, [f"git status failed: {status_proc.stderr.strip()}"]

    untracked_files: List[str] = []
    for line in status_proc.stdout.splitlines():
        if line.startswith("?? "):
            untracked_files.append(line[3:].strip())

    # Check symlink modes in git diff --raw
    raw_proc = _git(worktree, "diff", "--raw", base_sha)
    if raw_proc.returncode == 0:
        for line in raw_proc.stdout.splitlines():
            if not line.startswith(":"):
                continue
            meta, _, rel = line.partition("\t")
            cols = meta[1:].split()
            if len(cols) >= 2 and (cols[0] == "120000" or cols[1] == "120000"):
                errors.append(f"symlink change forbidden: {rel}")

    for status, rel in changed_entries:
        norm = rel.replace("\\", "/")
        if status.startswith("D"):
            errors.append(f"file deletion forbidden: {norm}")
            continue

        full = worktree / norm
        if full.is_symlink():
            errors.append(f"symlink forbidden: {norm}")
            continue

        if _is_forbidden_runtime_file(norm):
            errors.append(f"runtime/secret file forbidden: {norm}")
            continue

        if norm in allowed_files:
            continue

        if norm.startswith("tests/"):
            if _is_tracked_at_base(worktree, base_sha, norm):
                errors.append(f"modifying existing test file forbidden: {norm}")
            continue

        errors.append(f"file outside vendor '{vendor}' whitelist: {norm}")

    for rel in untracked_files:
        norm = rel.replace("\\", "/")
        full = worktree / norm
        if full.is_symlink():
            errors.append(f"symlink forbidden: {norm}")
            continue

        if _is_forbidden_runtime_file(norm):
            errors.append(f"runtime/secret file forbidden: {norm}")
            continue

        if norm in allowed_files:
            continue

        if norm.startswith("tests/"):
            continue

        errors.append(f"untracked file outside vendor '{vendor}' whitelist: {norm}")

    return len(errors) == 0, errors


def _is_allowed_test_mock(rel_path: str, matched_text: str) -> bool:
    norm = rel_path.replace("\\", "/")
    if not norm.startswith("tests/"):
        return False
    lowered = matched_text.lower()
    return any(marker in lowered for marker in TEST_FAKE_MARKERS)


def _scan_text_for_secrets(rel_path: str, lines: List[str]) -> List[str]:
    findings: List[str] = []
    for idx, line in enumerate(lines, start=1):
        for name, pattern in SECRET_PATTERNS:
            for match in pattern.finditer(line):
                token_text = match.group(0)
                if _is_allowed_test_mock(rel_path, token_text):
                    continue
                findings.append(f"{rel_path}:{idx}: possible {name} detected")
    return findings


def check_secrets(wt: Path, base: str) -> Tuple[bool, List[str]]:
    """Scan added diff lines and untracked files for secret patterns."""
    worktree = Path(wt)
    findings: List[str] = []

    diff_proc = _git(worktree, "diff", "-U0", base)
    if diff_proc.returncode != 0:
        return False, [f"git diff failed: {diff_proc.stderr.strip()}"]

    current_file = ""
    added_by_file: Dict[str, List[str]] = {}
    for line in diff_proc.stdout.splitlines():
        if line.startswith("+++ b/"):
            current_file = line[6:].strip()
        elif line.startswith("+") and not line.startswith("+++"):
            if current_file:
                added_by_file.setdefault(current_file, []).append(line[1:])

    for rel_path, lines in added_by_file.items():
        findings.extend(_scan_text_for_secrets(rel_path, lines))

    status_proc = _git(worktree, "status", "--porcelain", "-uall")
    if status_proc.returncode == 0:
        for line in status_proc.stdout.splitlines():
            if not line.startswith("?? "):
                continue
            rel = line[3:].strip()
            full = worktree / rel
            if full.is_file() and not full.is_symlink():
                try:
                    content = full.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                findings.extend(_scan_text_for_secrets(rel, content.splitlines()))

    return len(findings) == 0, findings


def run_unit_tests(wt: Path) -> Tuple[bool, str]:
    """Run the full unittest suite in the given worktree."""
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
        cwd=str(wt),
        capture_output=True,
        text=True,
        check=False,
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode == 0, output


def verify_vendor_live(wt: Path, vendor: str) -> Tuple[bool, List[str]]:
    """Run vendor fetcher live, then verify render.py and mobile_usage.py."""
    worktree = Path(wt)
    errors: List[str] = []
    spec = VENDOR_SPECS.get(vendor)
    if spec is None:
        return False, [f"unknown vendor: {vendor}"]

    cmd = [sys.executable, *spec["command"][1:]]
    proc = subprocess.run(
        cmd,
        cwd=str(worktree),
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    if proc.returncode != 0:
        errors.append(f"fetcher exited {proc.returncode}: {proc.stderr.strip()[:200]}")
        return False, errors

    now = time.time()
    snap_status = check_vendor_snapshot(vendor, repo_root=worktree, now=now)
    if not snap_status["healthy"] and vendor == "antigravity" and proc.stdout.strip():
        try:
            parsed = json.loads(proc.stdout)
        except ValueError:
            parsed = None
        if parsed is not None:
            snap_status = evaluate_payload(vendor, parsed, now=now, stale_after_sec=7200, file_mtime=now)

    if not snap_status["healthy"]:
        errors.append(f"snapshot still unhealthy after live fetch: {snap_status.get('reason')}")
        return False, errors

    display = VENDOR_DISPLAY_NAMES.get(vendor, vendor)
    bad_markers = ("暂无数据", "无数据", "重新登录")

    for script in ("render.py", "mobile_usage.py"):
        rproc = subprocess.run(
            [sys.executable, script],
            cwd=str(worktree),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if rproc.returncode != 0:
            errors.append(f"{script} exited {rproc.returncode}: {rproc.stderr.strip()[:200]}")
            continue
        matched_lines = [ln for ln in rproc.stdout.splitlines() if display in ln]
        for ln in matched_lines:
            if any(marker in ln for marker in bad_markers):
                errors.append(f"{script} still reports degraded status for {display}: {ln.strip()[:120]}")

    return len(errors) == 0, errors


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Autorepair merge gates")
    parser.add_argument("--vendor", required=True, help="Vendor name")
    parser.add_argument("--base", required=True, help="Base git commit SHA")
    parser.add_argument("--worktree", type=Path, default=Path.cwd(), help="Worktree path")
    parser.add_argument("--skip-live", action="store_true", help="Skip live vendor verification")
    parser.add_argument("--json", action="store_true", help="Print JSON result")
    args = parser.parse_args(argv)

    cfg = load_config(repo_root=args.worktree)
    diff_ok, diff_errors = check_diff(args.worktree, args.base, args.vendor, cfg)
    sec_ok, sec_findings = check_secrets(args.worktree, args.base)
    tests_ok, tests_out = run_unit_tests(args.worktree)

    live_ok = True
    live_errors: List[str] = []
    if not args.skip_live:
        live_ok, live_errors = verify_vendor_live(args.worktree, args.vendor)

    overall = diff_ok and sec_ok and tests_ok and live_ok
    result = {
        "ok": overall,
        "vendor": args.vendor,
        "base": args.base,
        "diff": {"ok": diff_ok, "errors": diff_errors},
        "secrets": {"ok": sec_ok, "findings": sec_findings},
        "tests": {"ok": tests_ok},
        "live": {"ok": live_ok, "skipped": args.skip_live, "errors": live_errors},
    }

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"gates ok={overall} diff={diff_ok} secrets={sec_ok} tests={tests_ok} live={live_ok}")
        for err in diff_errors + sec_findings + live_errors:
            print(f"  - {err}", file=sys.stderr)
        if not tests_ok:
            print(tests_out, file=sys.stderr)

    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(main())
