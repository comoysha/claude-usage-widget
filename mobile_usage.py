#!/usr/bin/env python3
"""Small, credential-free usage summary for the iPhone Shortcut."""

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import antigravity_usage
from vendor_config import ANTIGRAVITY_VENDORS, VENDORS, load_vendors

SHANGHAI = ZoneInfo("Asia/Shanghai")
STALE_SECONDS = 15 * 60
ROOT = Path(__file__).resolve().parent
RAW = ROOT / "last_fetch.json"
CODEX_RAW = ROOT / "codex_last_fetch.json"
KIMI_RAW = ROOT / "kimi_last_fetch.json"
CURSOR_RAW = ROOT / "cursor_last_fetch.json"


def parse_time(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return value / 1000 if value > 1e12 else float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def find_window(data, names):
    if not isinstance(data, dict):
        return None, None
    block = next((data[name] for name in names if isinstance(data.get(name), dict)), None)
    if block is None:
        return None, None
    used = next((block[key] for key in
                 ("utilization", "used_pct", "usedPercent", "percent_used", "usage")
                 if key in block), None)
    try:
        used = max(0.0, min(100.0, float(used))) if used is not None else None
    except (TypeError, ValueError):
        used = None
    reset = next((block[key] for key in
                  ("resets_at", "resetsAt", "reset_at", "resetAt") if key in block), None)
    return used, parse_time(reset)


def codex_windows(data):
    limits = data.get("rate_limits")
    if not isinstance(limits, dict):
        return {}
    windows = {}
    for key in ("primary", "secondary"):
        block = limits.get(key)
        if not isinstance(block, dict) or not block.get("window_minutes"):
            continue
        try:
            minutes = int(block["window_minutes"])
            used = block.get("used_percent")
            used = max(0.0, min(100.0, float(used))) if used is not None else None
        except (TypeError, ValueError):
            continue
        windows[minutes] = (used, parse_time(block.get("resets_at")), minutes * 60)
    return windows


def snapshot(path, now):
    try:
        data = json.loads(path.read_text())
        age = max(0, now.timestamp() - path.stat().st_mtime)
        return data, age
    except (OSError, ValueError):
        return None, None


def fmt_usage(label, used, reset, now, span_seconds, start=None):
    if used is None:
        return None
    text = f"{label}：用量 {used:.0f}%"
    if reset:
        begin = start if start is not None and start < reset else reset - span_seconds
        elapsed = max(0.0, min(100.0, (now.timestamp() - begin) / (reset - begin) * 100))
        stamp = datetime.fromtimestamp(reset, SHANGHAI).strftime("%m-%d %H:%M")
        text += f" / 时间 {elapsed:.0f}%（{stamp} 重置）"
    else:
        text += " / 时间暂无数据"
    return text


def fmt_window(label, data, names, now, span_seconds):
    used, reset = find_window(data, names)
    if used is None:
        return None
    block = next((data[name] for name in names if isinstance(data.get(name), dict)), {})
    start = parse_time(block.get("starts_at") or block.get("startsAt"))
    return fmt_usage(label, used, reset, now, span_seconds, start)


def fmt_codex(label, item, now):
    if not item or item[0] is None:
        return None
    used, reset, span_seconds = item
    return fmt_usage(label, used, reset, now, span_seconds)


def _antigravity_rows(vendor_key, data, file_age, state, now):
    """Build mobile usage rows for one split Antigravity vendor."""
    title = VENDORS[vendor_key]
    auth_failed = bool(state.get("auth_failed"))
    groups = []
    for name, buckets in antigravity_usage.quota_groups(data):
        if not antigravity_usage.group_matches_vendor(name, vendor_key):
            continue
        items = [fmt_window(label, buckets, (window,), now, span)
                 for window, (label, span) in antigravity_usage.WINDOWS.items()]
        if any(items):
            groups.append(f"{name}：{' · '.join(filter(None, items))}")
    if groups:
        updated_value = (
            (data.get("fetched_at") or data.get("observed_at"))
            if isinstance(data, dict) else None
        )
        updated_time = parse_time(updated_value) if updated_value else (
            antigravity_usage.RAW.stat().st_mtime if file_age is not None else None)
        if updated_time is not None:
            updated_label = datetime.fromtimestamp(updated_time, SHANGHAI).strftime("%Y-%m-%d %H:%M")
            title += f" · 更新于 {updated_label} 北京时间"
            age = max(0.0, now.timestamp() - updated_time)
        else:
            age = file_age
        freshness = "（数据超过15分钟）" if age is not None and age > STALE_SECONDS else ""
        auth_note = "（需重新登录 agy）" if auth_failed else ""
        return [title + freshness + auth_note, *groups]
    return [f"{title}：{'需重新登录 agy' if auth_failed else '暂无数据'}"]


def summary(now=None):
    now = now or datetime.now(SHANGHAI)
    enabled = load_vendors()
    rows = []
    sources = (
        ("claude", "Claude", RAW),
        ("codex", "Codex", CODEX_RAW),
        ("kimi", "Kimi", KIMI_RAW),
        ("grok", "Grok", CURSOR_RAW),
    )
    for name, title, path in sources:
        if not enabled[name]:
            continue
        data, age = snapshot(path, now)
        if not isinstance(data, dict) or data.get("error"):
            rows.append(f"{title}：暂无数据")
            continue
        if name == "codex":
            limits = data.get("rate_limits") or {}
            if not isinstance(limits, dict) or str(limits.get("plan_type", "")).lower() == "free":
                continue
            windows = codex_windows(data) or {}
            items = [fmt_codex("5小时", windows.get(300), now),
                     fmt_codex("7天", windows.get(10080), now)]
        elif name == "grok":
            items = [fmt_window("7天", data, ("seven_day", "sevenDay"), now, 7 * 86400)]
        else:
            items = [fmt_window("5小时", data, ("five_hour", "fiveHour"), now, 5 * 3600),
                     fmt_window("7天" if name == "claude" else "订阅周期", data,
                                ("seven_day", "sevenDay") if name == "claude" else ("cycle",),
                                now, 7 * 86400 if name == "claude" else 30 * 86400)]
        items = [item for item in items if item]
        freshness = "（数据超过15分钟）" if age is not None and age > STALE_SECONDS else ""
        rows.append(f"{title}：{' · '.join(items) if items else '暂无数据'}{freshness}")
    enabled_ag = [key for key in ANTIGRAVITY_VENDORS if enabled.get(key)]
    if enabled_ag:
        data, file_age = snapshot(antigravity_usage.RAW, now)
        state = antigravity_usage.load_state()
        for vendor_key in enabled_ag:
            rows.extend(_antigravity_rows(vendor_key, data, file_age, state, now))
    timestamp = now.strftime("%Y-%m-%d %H:%M")
    return "用量 · 北京时间 " + timestamp + "\n" + ("\n".join(rows) if rows else "没有启用的用量来源")


if __name__ == "__main__":
    print(summary())
