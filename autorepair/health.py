"""Zero-cost pure-Python health checker for enabled usage vendors."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .config import REPO_ROOT, atomic_write_json, load_config, state_dir

VENDOR_SPECS: Dict[str, Dict[str, Any]] = {
    "claude": {
        "snapshot": "last_fetch.json",
        "command": ["python3", "fetch_usage.py", "--force"],
    },
    "codex": {
        "snapshot": "codex_last_fetch.json",
        "command": ["python3", "fetch_codex_usage.py"],
    },
    "kimi": {
        "snapshot": "kimi_last_fetch.json",
        "command": ["python3", "fetch_kimi_usage.py", "--force"],
    },
    "grok": {
        "snapshot": "cursor_last_fetch.json",
        "command": ["python3", "fetch_cursor_usage.py", "--force"],
    },
    "antigravity": {
        "snapshot": "antigravity_last_fetch.json",
        "command": ["python3", "antigravity_usage.py"],
    },
}

USAGE_KEYS = ("utilization", "used_pct", "usedPercent", "percent_used", "usage")


def parse_timestamp(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) / 1000.0 if value > 1e12 else float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _valid_pct(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if 0.0 <= num <= 100.0:
        return num
    return None


def _extract_window_pct(data: Dict[str, Any], names: Tuple[str, ...]) -> Optional[float]:
    for name in names:
        blk = data.get(name)
        if not isinstance(blk, dict):
            continue
        for key in USAGE_KEYS:
            if key in blk:
                pct = _valid_pct(blk[key])
                if pct is not None:
                    return pct
                break
    return None


def extract_vendor_usages(vendor: str, data: Dict[str, Any]) -> List[float]:
    """Return all valid 0..100 usage values found in a vendor snapshot payload."""
    values: List[float] = []
    if vendor == "claude":
        for names in (("five_hour", "fiveHour"), ("seven_day", "sevenDay")):
            pct = _extract_window_pct(data, names)
            if pct is not None:
                values.append(pct)
    elif vendor == "codex":
        limits = data.get("rate_limits")
        if isinstance(limits, dict):
            for key in ("primary", "secondary"):
                blk = limits.get(key)
                if isinstance(blk, dict):
                    pct = _valid_pct(blk.get("used_percent"))
                    if pct is not None:
                        values.append(pct)
    elif vendor == "kimi":
        for names in (("five_hour", "fiveHour"), ("cycle",)):
            pct = _extract_window_pct(data, names)
            if pct is not None:
                values.append(pct)
    elif vendor == "grok":
        pct = _extract_window_pct(data, ("seven_day", "sevenDay"))
        if pct is not None:
            values.append(pct)
    elif vendor == "antigravity":
        groups = data.get("groups")
        if isinstance(groups, dict):
            for buckets in groups.values():
                if not isinstance(buckets, dict):
                    continue
                for win in ("5h", "weekly"):
                    pct = _extract_window_pct(buckets, (win,))
                    if pct is not None:
                        values.append(pct)
    return values


def evaluate_payload(
    vendor: str,
    data: Any,
    *,
    now: float,
    stale_after_sec: float,
    file_mtime: Optional[float] = None,
) -> Dict[str, Any]:
    """Evaluate a parsed snapshot payload for health."""
    if not isinstance(data, dict):
        return {"vendor": vendor, "healthy": False, "reason": "invalid_json"}

    if data.get("error"):
        return {
            "vendor": vendor,
            "healthy": False,
            "reason": "error_field",
            "error": str(data.get("error"))[:200],
        }

    usages = extract_vendor_usages(vendor, data)
    if not usages:
        return {"vendor": vendor, "healthy": False, "reason": "no_valid_usage"}

    observed_ts = parse_timestamp(data.get("observed_at"))
    if observed_ts is None:
        observed_ts = file_mtime

    age_sec: Optional[float] = None
    if observed_ts is not None:
        age_sec = max(0.0, now - observed_ts)
        if age_sec > stale_after_sec:
            return {
                "vendor": vendor,
                "healthy": False,
                "reason": "stale",
                "age_sec": round(age_sec, 1),
                "stale_after_sec": stale_after_sec,
            }

    return {
        "vendor": vendor,
        "healthy": True,
        "reason": "ok",
        "age_sec": round(age_sec, 1) if age_sec is not None else None,
        "usages": usages,
    }


def check_vendor_snapshot(
    vendor: str,
    *,
    repo_root: Optional[Path] = None,
    now: Optional[float] = None,
    stale_after_sec: float = 7200,
) -> Dict[str, Any]:
    """Read and evaluate a single vendor's snapshot file."""
    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    spec = VENDOR_SPECS.get(vendor)
    if spec is None:
        return {"vendor": vendor, "healthy": False, "reason": "unknown_vendor"}

    snap_path = root / spec["snapshot"]
    if not snap_path.is_file():
        return {"vendor": vendor, "healthy": False, "reason": "missing_snapshot"}

    try:
        stat = snap_path.stat()
        data = json.loads(snap_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"vendor": vendor, "healthy": False, "reason": "invalid_json"}

    return evaluate_payload(
        vendor,
        data,
        now=now if now is not None else time.time(),
        stale_after_sec=stale_after_sec,
        file_mtime=stat.st_mtime,
    )


def _default_runner(cmd: List[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _load_enabled_vendors(repo_root: Path) -> Dict[str, bool]:
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    import vendor_config  # noqa: PLC0415

    return vendor_config.load_vendors(repo_root / "vendor_state.json")


def run_health_check(
    *,
    repo_root: Optional[Path] = None,
    retry_failed: bool = False,
    now: Optional[float] = None,
    cfg: Optional[Dict[str, Any]] = None,
    enabled_vendors: Optional[Dict[str, bool]] = None,
    runner: Optional[Callable[[List[str], Path], subprocess.CompletedProcess]] = None,
    write_heartbeat: bool = True,
) -> Dict[str, Any]:
    """Run health checks across all enabled vendors and optionally retry failures."""
    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    config = cfg if cfg is not None else load_config(repo_root=root)
    stale_after = float(config.get("stale_after_sec", 7200))
    ts = now if now is not None else time.time()
    enabled = enabled_vendors if enabled_vendors is not None else _load_enabled_vendors(root)
    run_cmd = runner or _default_runner

    results: Dict[str, Dict[str, Any]] = {}
    for vendor in VENDOR_SPECS:
        if not enabled.get(vendor, False):
            continue
        status = check_vendor_snapshot(
            vendor,
            repo_root=root,
            now=ts,
            stale_after_sec=stale_after,
        )
        if not status["healthy"] and retry_failed:
            cmd = VENDOR_SPECS[vendor]["command"]
            try:
                proc = run_cmd(cmd, root)
            except Exception as exc:  # noqa: BLE001
                status["retry"] = {"attempted": True, "error": type(exc).__name__}
            else:
                recheck_now = time.time() if now is None else ts
                recheck = check_vendor_snapshot(
                    vendor,
                    repo_root=root,
                    now=recheck_now,
                    stale_after_sec=stale_after,
                )
                # antigravity_usage.py prints JSON to stdout instead of writing the snapshot file.
                if not recheck["healthy"] and vendor == "antigravity" and proc.returncode == 0 and proc.stdout:
                    try:
                        parsed = json.loads(proc.stdout)
                    except ValueError:
                        parsed = None
                    if parsed is not None:
                        recheck = evaluate_payload(
                            vendor,
                            parsed,
                            now=recheck_now,
                            stale_after_sec=stale_after,
                            file_mtime=recheck_now,
                        )
                recheck["retried"] = True
                status = recheck
        results[vendor] = status

    unhealthy = [v for v, info in results.items() if not info.get("healthy")]
    summary = {
        "updated_at": datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
        "healthy": len(unhealthy) == 0,
        "unhealthy_vendors": unhealthy,
        "vendors": results,
    }

    if write_heartbeat:
        atomic_write_json(state_dir(root) / "heartbeat.json", summary)

    return summary


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Autorepair health checker")
    parser.add_argument("--precheck", action="store_true", help="Exit 1 if any enabled vendor is unhealthy")
    parser.add_argument("--retry-failed", action="store_true", help="Re-run fetcher once for unhealthy vendors")
    parser.add_argument("--json", action="store_true", help="Print JSON summary to stdout")
    parser.add_argument("--repo-root", type=Path, default=None, help="Repository root path")
    args = parser.parse_args(argv)

    summary = run_health_check(
        repo_root=args.repo_root,
        retry_failed=args.retry_failed,
    )

    if args.json or (args.precheck and not summary["healthy"]):
        print(json.dumps(summary, ensure_ascii=False, indent=2))

    if args.precheck and not summary["healthy"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
