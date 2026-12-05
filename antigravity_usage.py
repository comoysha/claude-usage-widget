"""Read model quotas using the official Antigravity CLI /usage command."""

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from vendor_config import load_vendors


RAW = Path(__file__).resolve().with_name("antigravity_last_fetch.json")
WINDOWS = {"5h": ("5小时", 5 * 3600), "weekly": ("7天", 7 * 86400)}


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


def _run_usage_cli(cli):
    result = subprocess.run(
        [cli, "--print", "/usage", "--output-format", "json", "--print-timeout", "45s",
         "--log-file", os.devnull, "--settings", '{"disableSlashCommands":false}'],
        cwd=Path.home(), stdin=subprocess.DEVNULL, capture_output=True,
        encoding="utf-8", errors="replace", timeout=50, check=True,
        env={**os.environ, "TZ": "Asia/Shanghai"},
    )
    try:
        groups = parse_report(json.loads(result.stdout))
    except (AttributeError, KeyError, TypeError, ValueError):
        groups = {}
    return {"groups": groups} if groups else {"error": "Antigravity CLI 暂无额度数据"}


def fetch_usage():
    cli = shutil.which("agy") or Path.home() / ".local/bin/agy"
    try:
        return _run_usage_cli(cli)
    except FileNotFoundError:
        return {"error": "未找到 Antigravity CLI"}
    except subprocess.TimeoutExpired:
        return {"error": "Antigravity 用量查询超时"}
    except (OSError, subprocess.CalledProcessError):
        return {"error": "Antigravity CLI 无法读取用量"}


if __name__ == "__main__" and load_vendors()["antigravity"]:
    payload = fetch_usage()
    if not quota_groups(payload):
        print(payload.get("error", "Antigravity CLI 暂无额度数据"), file=sys.stderr)
        raise SystemExit(1)
    payload["fetched_at"] = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat()
    print(json.dumps(payload, ensure_ascii=False))
