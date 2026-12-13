#!/usr/bin/env python3
"""Read model quotas using the official Antigravity CLI /usage command.

Key guarantees for background SwiftBar polling:
- Never launches an interactive browser (Arc) on network hiccups or missing auth:
  runs ``agy --print /usage`` detached from any controlling terminal
  (``start_new_session=True``, ``stdin=DEVNULL``) with documented non-browser
  headless environment variables (``SSH_CONNECTION``, ``CI``, ``NO_BROWSER``,
  ``BROWSER=/usr/bin/false``, ``AGY_CLI_DISABLE_AUTO_UPDATE``) plus a per-call
  ``open`` PATH guard.
- Cross-process single-flight file lock prevents overlapping SwiftBar/manual/
  watchdog ticks from piling up concurrent ``agy`` invocations.
- Inspects a temporary per-call ``--log-file`` (deleted immediately after each
  attempt) to separate transient network/EOF/timeout/429/5xx errors from genuine
  credential revocation (``invalid_grant`` / logged out).
- Bounded exponential-backoff retries inside a single invocation (capped by a
  wall-clock budget) plus cross-tick cooldown backoff on sustained outages;
  explicit auth failures stop retrying immediately and surface a clear re-login
  hint without overwriting the last successful quota snapshot.
"""

import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from vendor_config import antigravity_enabled, load_vendors


HERE = Path(__file__).resolve().parent
RAW = HERE / "antigravity_last_fetch.json"
STATE_FILE = HERE / ".antigravity_state.json"
LOCK_FILE = HERE / ".antigravity_fetch.lock"
SHANGHAI = ZoneInfo("Asia/Shanghai")
WINDOWS = {"5h": ("5小时", 5 * 3600), "weekly": ("7天", 7 * 86400)}

MIN_FETCH_S = 240
INFLIGHT_REUSE_S = 15
CLI_PRINT_TIMEOUT_S = 25
SUBPROCESS_TIMEOUT_S = 30
MAX_ATTEMPTS = 3
RETRY_DELAYS_S = (2, 6)
MAX_TOTAL_BUDGET_S = 45
TRANSIENT_COOLDOWNS_S = (0, 10 * 60, 15 * 60, 30 * 60)
AUTH_COOLDOWN_S = 30 * 60

OPEN_BLOCK_MARKER = "antigravity_usage: blocked browser launch"

_EXPLICIT_AUTH_RE = re.compile(
    r"invalid_grant|token has been expired or revoked|invalid_client|"
    r"unauthorized_client|deleted_client",
    re.IGNORECASE,
)
_TRANSIENT_NET_RE = re.compile(
    r"token refresh failed due to network error|"
    r"token validation failed due to network error|"
    r"unexpected eof|\beof\b|"
    r"connection reset|connection refused|broken pipe|"
    r"no such host|temporary failure in name resolution|"
    r"network is unreachable|host is down|no route to host|"
    r"i/o timeout|context deadline exceeded|client\.timeout|timed out|"
    r"tls handshake|tls:|http2|remote error|proxyconnect|"
    r"(?:status|http)\s*(?:429|500|502|503|504)\b|"
    r"too many requests|rate limit|"
    r"502 bad gateway|503 service unavailable|504 gateway timeout|"
    r"internal server error",
    re.IGNORECASE,
)
_GENERIC_AUTH_RE = re.compile(
    r"authentication required|not logged in|cannot complete interactive login|"
    r"no controlling terminal|you are not logged into antigravity|"
    r"secret keyring is locked|unauthenticated|"
    r"(?:status|http)\s*401\b|" + re.escape(OPEN_BLOCK_MARKER),
    re.IGNORECASE,
)


def is_claude_gpt_group(name):
    """Return True if an Antigravity quota group belongs to Claude/GPT models."""
    lower = name.lower()
    return "claude" in lower or "gpt" in lower


def group_matches_vendor(name, vendor_key):
    """Return True if a quota group belongs to the requested Antigravity vendor."""
    if vendor_key == "antigravity_gemini":
        return not is_claude_gpt_group(name)
    if vendor_key == "antigravity_claude":
        return is_claude_gpt_group(name)
    return True


def parse_report(report):
    command = report.get("command") or {}
    if report.get("status") != "SUCCESS" or command.get("name") != "usage":
        return {}

    groups = {}
    for group in (command.get("data") or {}).get("groups", []):
        # Keep display names on a single line and out of SwiftBar markup.
        name = " ".join(group["name"].replace("|", " ").split())
        if not name or name.startswith("-"):
            continue
        for bucket in group.get("buckets", []):
            window = bucket.get("window")
            remaining = bucket.get("remaining_fraction")
            if window not in WINDOWS or bucket.get("disabled"):
                continue
            if type(remaining) not in (int, float) or not 0 <= remaining <= 1:
                continue
            try:
                reset = datetime.fromisoformat(bucket["reset_time"].replace("Z", "+00:00"))
                reset = reset.timestamp() if reset.tzinfo is not None else None
            except (AttributeError, KeyError, ValueError):
                reset = None
            # A fresh bucket can have the Unix epoch as its reset placeholder.
            groups.setdefault(name, {})[window] = {
                "used_pct": (1 - remaining) * 100,
                "resets_at": reset if reset and reset > 0 else None,
            }
    return groups


def quota_groups(data):
    groups = data.get("groups") if isinstance(data, dict) and not data.get("error") else None
    return groups.items() if isinstance(groups, dict) else ()


def _parse_iso_timestamp(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _snapshot_timestamp(data, path=None):
    if isinstance(data, dict):
        for key in ("fetched_at", "observed_at"):
            ts = _parse_iso_timestamp(data.get(key))
            if ts is not None:
                return ts
    target = path or RAW
    try:
        return target.stat().st_mtime
    except OSError:
        return None


def _load_last_good():
    try:
        data = json.loads(RAW.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if quota_groups(data) else None


def load_state():
    default = {
        "last_success_at": 0.0,
        "last_attempt_at": 0.0,
        "consecutive_failures": 0,
        "cooldown_until": 0.0,
        "auth_failed": False,
        "last_error": "",
        "last_error_kind": "",
    }
    try:
        raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    if not isinstance(raw, dict):
        return default
    default.update({k: raw[k] for k in default if k in raw})
    return default


def _save_state(state):
    tmp = None
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(STATE_FILE.parent),
            prefix=f".{STATE_FILE.name}.",
        )
        tmp = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, STATE_FILE)
    except OSError:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


@contextmanager
def _single_flight_lock(blocking=False):
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    fh = LOCK_FILE.open("a+", encoding="utf-8")
    flags = fcntl.LOCK_EX if blocking else (fcntl.LOCK_EX | fcntl.LOCK_NB)
    acquired = False
    try:
        try:
            fcntl.flock(fh.fileno(), flags)
            acquired = True
        except BlockingIOError:
            acquired = False
        yield acquired
    finally:
        if acquired:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


def _relevant_log_tail(log_text):
    """Strip normal pre-auth startup noise before keyring/printmode runs."""
    if not log_text:
        return ""
    markers = (
        "Print mode: not authenticated",
        "keyringAuth:",
        "ChainedAuth:",
        "OAuth: authenticated successfully",
    )
    positions = [log_text.rfind(marker) for marker in markers]
    start = max(positions)
    return log_text[start:] if start >= 0 else log_text


def _extract_json_error(stdout):
    if not stdout:
        return ""
    try:
        parsed = json.loads(stdout)
    except ValueError:
        return ""
    if isinstance(parsed, dict):
        return str(parsed.get("error") or "")
    return ""


def classify_failure(stdout="", stderr="", log_text="", *, timed_out=False):
    """Classify an ``agy`` failure into ``('transient' | 'auth', message)``."""
    json_error = _extract_json_error(stdout)
    relevant_log = _relevant_log_tail(log_text)
    combined = "\n".join(part for part in (json_error, stderr, relevant_log) if part)

    if _EXPLICIT_AUTH_RE.search(combined):
        return "auth", "Antigravity 认证失效，请在终端运行 agy 重新登录"
    if timed_out:
        return "transient", "Antigravity 用量查询超时"
    if _TRANSIENT_NET_RE.search(combined):
        return "transient", "Antigravity 网络波动，暂沿用上次快照"
    # If local keyring auth already succeeded in this run, only an explicit
    # post-auth 401/unauthenticated should be treated as auth failure.
    auth_succeeded = "OAuth: authenticated successfully" in log_text
    if not auth_succeeded and _GENERIC_AUTH_RE.search(combined):
        return "auth", "Antigravity 认证失效，请在终端运行 agy 重新登录"
    if auth_succeeded and re.search(
        r"unauthenticated|(?:status|http)\s*401\b|" + re.escape(OPEN_BLOCK_MARKER),
        "\n".join(part for part in (json_error, stderr) if part),
        re.IGNORECASE,
    ):
        return "auth", "Antigravity 认证失效，请在终端运行 agy 重新登录"
    return "transient", "Antigravity CLI 无法读取用量"


def _build_headless_env(bin_dir):
    env = dict(os.environ)
    env.pop("SSH_TTY", None)
    existing_path = env.get("PATH", "")
    env["PATH"] = f"{bin_dir}{os.pathsep}{existing_path}" if existing_path else str(bin_dir)
    env.update({
        "TZ": "Asia/Shanghai",
        "CI": "true",
        "TERM": "dumb",
        "NO_BROWSER": "true",
        "BROWSER": "/usr/bin/false",
        "SSH_CONNECTION": "127.0.0.1 0 127.0.0.1 22",
        "SSH_CLIENT": "127.0.0.1 0 22",
        "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
    })
    return env


def _install_open_guard(bin_dir):
    stub = Path(bin_dir) / "open"
    stub.write_text(
        f'#!/bin/sh\necho "{OPEN_BLOCK_MARKER}: $*" >&2\nexit 1\n',
        encoding="utf-8",
    )
    stub.chmod(0o755)
    return stub


def _kill_process_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass


def _exec_cli(cmd, *, cwd, env, timeout):
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        env=env,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        _kill_process_group(proc)
        try:
            out, err = proc.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            out, err = "", ""
        exc.output = out
        exc.stderr = err
        raise
    return subprocess.CompletedProcess(
        args=cmd, returncode=proc.returncode, stdout=stdout, stderr=stderr,
    )


def _run_usage_cli(cli):
    with tempfile.TemporaryDirectory(prefix="agy-usage-") as tmpdir:
        tmp_path = Path(tmpdir)
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir(mode=0o700)
        _install_open_guard(bin_dir)
        log_path = tmp_path / "agy.log"
        cmd = [
            str(cli),
            "--print", "/usage",
            "--output-format", "json",
            "--print-timeout", f"{CLI_PRINT_TIMEOUT_S}s",
            "--log-file", str(log_path),
            "--settings", '{"disableSlashCommands":false}',
        ]
        env = _build_headless_env(bin_dir)
        timed_out = False
        stdout = ""
        stderr = ""
        returncode = 0
        try:
            result = _exec_cli(
                cmd, cwd=Path.home(), env=env, timeout=SUBPROCESS_TIMEOUT_S,
            )
            stdout = result.stdout or ""
            stderr = result.stderr or ""
            returncode = result.returncode
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            stdout = exc.output or ""
            stderr = exc.stderr or ""
            returncode = -1
        finally:
            try:
                log_text = log_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                log_text = ""

    if not timed_out and returncode == 0:
        try:
            groups = parse_report(json.loads(stdout))
        except (AttributeError, KeyError, TypeError, ValueError):
            groups = {}
        if groups:
            return {"groups": groups}

    kind, message = classify_failure(
        stdout=stdout, stderr=stderr, log_text=log_text, timed_out=timed_out,
    )
    return {"error": message, "error_kind": kind}


def _transient_cooldown(consecutive_failures):
    idx = min(max(consecutive_failures - 1, 0), len(TRANSIENT_COOLDOWNS_S) - 1)
    return TRANSIENT_COOLDOWNS_S[idx]


def _stamp_success(payload, now_ts):
    stamp = datetime.fromtimestamp(now_ts, SHANGHAI).isoformat()
    stamped = dict(payload)
    stamped["fetched_at"] = stamp
    stamped["observed_at"] = stamp
    return stamped


def _fetch_once_with_retries(cli):
    deadline = time.monotonic() + MAX_TOTAL_BUDGET_S
    last_payload = None
    for attempt in range(MAX_ATTEMPTS):
        try:
            payload = _run_usage_cli(cli)
        except FileNotFoundError:
            return {"error": "未找到 Antigravity CLI", "error_kind": "transient"}
        except OSError:
            payload = {"error": "Antigravity CLI 无法读取用量", "error_kind": "transient"}

        if quota_groups(payload):
            return payload

        last_payload = payload
        if payload.get("error_kind") == "auth":
            # Never retry definitive auth/credential failures.
            break
        if attempt + 1 >= MAX_ATTEMPTS:
            break
        delay = RETRY_DELAYS_S[min(attempt, len(RETRY_DELAYS_S) - 1)]
        # Stop retrying within this tick if the remaining wall-clock budget cannot
        # accommodate another CLI print-timeout attempt (e.g. after a 30s timeout).
        if time.monotonic() + delay + CLI_PRINT_TIMEOUT_S > deadline:
            break
        time.sleep(delay)

    return last_payload or {
        "error": "Antigravity CLI 暂无额度数据",
        "error_kind": "transient",
    }


def _fetch_with_meta(*, force=False, now=None):
    """Return ``(payload, should_emit, exit_code)``."""
    cli = shutil.which("agy") or Path.home() / ".local/bin/agy"
    with _single_flight_lock(blocking=force) as acquired:
        now_ts = time.time() if now is None else float(now)
        last_good = _load_last_good()
        if not acquired:
            if last_good is not None:
                return last_good, False, 0
            return {
                "error": "Antigravity 正在后台刷新",
                "error_kind": "transient",
                "skipped": True,
            }, False, 0

        state = load_state()
        last_good_ts = _snapshot_timestamp(last_good) if last_good is not None else None

        if not force:
            if (
                last_good is not None
                and last_good_ts is not None
                and now_ts - last_good_ts < MIN_FETCH_S
            ):
                return last_good, False, 0
            if state.get("cooldown_until", 0.0) > now_ts:
                return {
                    "error": state.get("last_error") or "Antigravity 冷却中，暂沿用上次快照",
                    "error_kind": state.get("last_error_kind") or "transient",
                    "cooldown": True,
                }, False, 1
        elif (
            last_good is not None
            and last_good_ts is not None
            and now_ts - last_good_ts < INFLIGHT_REUSE_S
        ):
            # Another caller just wrote a fresh snapshot while we waited on the lock.
            return last_good, False, 0

        payload = _fetch_once_with_retries(cli)
        done_ts = time.time() if now is None else float(now)
        state["last_attempt_at"] = done_ts

        if quota_groups(payload):
            stamped = _stamp_success(payload, done_ts)
            state.update({
                "last_success_at": done_ts,
                "consecutive_failures": 0,
                "cooldown_until": 0.0,
                "auth_failed": False,
                "last_error": "",
                "last_error_kind": "",
            })
            _save_state(state)
            return stamped, True, 0

        kind = payload.get("error_kind") or "transient"
        error_msg = payload.get("error") or "Antigravity CLI 暂无额度数据"
        state["consecutive_failures"] = int(state.get("consecutive_failures") or 0) + 1
        state["last_error"] = error_msg
        state["last_error_kind"] = kind
        if kind == "auth":
            state["auth_failed"] = True
            state["cooldown_until"] = done_ts + AUTH_COOLDOWN_S
        else:
            state["auth_failed"] = False
            cooldown = _transient_cooldown(state["consecutive_failures"])
            state["cooldown_until"] = done_ts + cooldown if cooldown > 0 else 0.0
        _save_state(state)
        return payload, False, 1


def fetch_usage(*, force=False, now=None):
    """Fetch Antigravity quotas with single-flight, cache, retry, and cooldown."""
    payload, _, _ = _fetch_with_meta(force=force, now=now)
    return payload


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    if not antigravity_enabled(load_vendors()):
        return 0
    force = "--force" in args
    payload, should_emit, exit_code = _fetch_with_meta(force=force)
    if should_emit and quota_groups(payload):
        print(json.dumps(payload, ensure_ascii=False))
        return 0
    if exit_code != 0:
        print(payload.get("error", "Antigravity CLI 暂无额度数据"), file=sys.stderr)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
