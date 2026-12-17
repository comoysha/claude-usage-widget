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
SCHEMA_VERSION = 1
TIMEZONE_NAME = "Asia/Shanghai"
ROOT = Path(__file__).resolve().parent
RAW = ROOT / "last_fetch.json"
CODEX_RAW = ROOT / "codex_last_fetch.json"
KIMI_RAW = ROOT / "kimi_last_fetch.json"
CURSOR_RAW = ROOT / "cursor_last_fetch.json"

ITEM_SPECS = (
    ("claude_5h", "C5h", "claude", "5小时"),
    ("claude_7d", "C7d", "claude", "7天"),
    ("codex_5h", "X5h", "codex", "5小时"),
    ("codex_7d", "X7d", "codex", "7天"),
    ("kimi_5h", "K5h", "kimi", "5小时"),
    ("kimi_30d", "K30d", "kimi", "订阅周期"),
    ("grok_7d", "G7d", "grok", "7天"),
    ("ag_gemini_5h", "A5h", "antigravity_gemini", "5小时"),
    ("ag_gemini_7d", "A7d", "antigravity_gemini", "7天"),
    ("ag_claude_5h", "AC5h", "antigravity_claude", "5小时"),
    ("ag_claude_7d", "AC7d", "antigravity_claude", "7天"),
)


def _normalize_now(now):
    if now is None:
        return datetime.now(SHANGHAI)
    if now.tzinfo is None:
        return now.replace(tzinfo=SHANGHAI)
    return now.astimezone(SHANGHAI)


def parse_time(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return value / 1000 if value > 1e12 else float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _extract_window(data, names):
    if not isinstance(data, dict):
        return None, None, None
    block = next((data[name] for name in names if isinstance(data.get(name), dict)), None)
    if block is None:
        return None, None, None
    used = next((block[key] for key in
                 ("utilization", "used_pct", "usedPercent", "percent_used", "usage")
                 if key in block), None)
    try:
        used = max(0.0, min(100.0, float(used))) if used is not None else None
    except (TypeError, ValueError):
        used = None
    reset = next((block[key] for key in
                  ("resets_at", "resetsAt", "reset_at", "resetAt") if key in block), None)
    start = block.get("starts_at") or block.get("startsAt")
    return used, parse_time(reset), parse_time(start)


def find_window(data, names):
    used, reset, _ = _extract_window(data, names)
    return used, reset


def pace_level(used, time_pct):
    """Map usage-vs-time gap to ok / ahead / hot / unknown (matches imggen.pace_color)."""
    if used is None or time_pct is None:
        return "unknown"
    d = used - time_pct
    if d > 15:
        return "hot"
    if d > 5:
        return "ahead"
    return "ok"


def _window_metrics(used, reset, now, span_seconds, start=None):
    """Compute structured usage, elapsed time, pace, and reset metrics for a window."""
    if used is None:
        return None
    used_pct = float(used)
    if reset and reset > 0:
        now_ts = now.timestamp()
        begin = start if start is not None and start < reset else reset - span_seconds
        elapsed = max(0.0, min(100.0, (now_ts - begin) / (reset - begin) * 100))
        resets_at = datetime.fromtimestamp(reset, SHANGHAI)
        remaining_seconds = int(round(max(0.0, reset - now_ts)))
    else:
        elapsed = None
        resets_at = None
        remaining_seconds = None
    return {
        "used_pct": used_pct,
        "time_pct": elapsed,
        "pace_level": pace_level(used_pct, elapsed),
        "resets_at": resets_at,
        "remaining_seconds": remaining_seconds,
    }


def _window_metrics_from_data(data, names, now, span_seconds):
    used, reset, start = _extract_window(data, names)
    return _window_metrics(used, reset, now, span_seconds, start)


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


def _snapshot_timestamp(data, path):
    if isinstance(data, dict):
        for key in ("fetched_at", "observed_at"):
            ts = parse_time(data.get(key))
            if ts is not None:
                return ts
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _read_snapshot(path, now):
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None, None, False
    updated_ts = _snapshot_timestamp(data, path)
    if updated_ts is None:
        return data, None, False
    age = max(0.0, now.timestamp() - updated_ts)
    return data, updated_ts, age > STALE_SECONDS


def fmt_usage(label, used, reset, now, span_seconds, start=None):
    metrics = _window_metrics(used, reset, now, span_seconds, start)
    if metrics is None:
        return None
    text = f"{label}：用量 {metrics['used_pct']:.0f}%"
    if metrics["resets_at"] is not None:
        stamp = metrics["resets_at"].strftime("%m-%d %H:%M")
        text += f" / 时间 {metrics['time_pct']:.0f}%（{stamp} 重置）"
    else:
        text += " / 时间暂无数据"
    return text


def fmt_window(label, data, names, now, span_seconds):
    used, reset, start = _extract_window(data, names)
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


def _error_status(data):
    err = str(data.get("error", "")) if isinstance(data, dict) else ""
    return "auth_failed" if "认证失效" in err else "no_data"


def _read_vendor_snapshot(path, now):
    data, updated_ts, stale = _read_snapshot(path, now)
    if not isinstance(data, dict):
        return None, updated_ts, stale, "no_data"
    if data.get("error"):
        return None, updated_ts, stale, _error_status(data)
    return data, updated_ts, stale, "no_data"


def _antigravity_slot_metrics(data, now):
    """Select Antigravity Gemini and Claude/GPT window metrics matching render.py."""
    non_claude = []
    claude_groups = []
    for index, (name, buckets) in enumerate(antigravity_usage.quota_groups(data)):
        windows = {}
        for window, (_, span) in antigravity_usage.WINDOWS.items():
            metrics = _window_metrics_from_data(buckets, (window,), now, span)
            if metrics is not None:
                windows[window] = metrics
        if not windows:
            continue
        if antigravity_usage.is_claude_gpt_group(name):
            claude_groups.append((index, name, windows))
        else:
            non_claude.append((index, name, windows))

    slots = {
        "ag_gemini_5h": None,
        "ag_gemini_7d": None,
        "ag_claude_5h": None,
        "ag_claude_7d": None,
    }
    if non_claude:
        def non_claude_rank(item):
            index, name, windows = item
            all_open = 0 if all(m["used_pct"] < 100 for m in windows.values()) else 1
            any_open = 0 if any(m["used_pct"] < 100 for m in windows.values()) else 1
            not_gemini = 0 if "gemini" in name.lower() else 1
            peak_used = max(m["used_pct"] for m in windows.values())
            return (all_open, any_open, not_gemini, peak_used, index)

        _, _, chosen = min(non_claude, key=non_claude_rank)
        slots["ag_gemini_5h"] = chosen.get("5h")
        slots["ag_gemini_7d"] = chosen.get("weekly")

    if claude_groups:
        for window, slot_id in (("5h", "ag_claude_5h"), ("weekly", "ag_claude_7d")):
            slots[slot_id] = max(
                (windows[window] for _, _, windows in claude_groups if window in windows),
                key=lambda m: m["used_pct"],
                default=None,
            )

    return slots


def _build_item(item_id, code, vendor_key, window_label, mac_enabled,
                metrics=None, *, updated_ts=None, stale=False, fallback_status="no_data"):
    if metrics is not None:
        status = "ok"
        used_pct = metrics["used_pct"]
        time_pct = metrics["time_pct"]
        pace = metrics["pace_level"]
        resets_at = metrics["resets_at"].isoformat() if metrics["resets_at"] is not None else None
        remaining_seconds = metrics["remaining_seconds"]
    else:
        status = fallback_status
        used_pct = None
        time_pct = None
        pace = "unknown"
        resets_at = None
        remaining_seconds = None
    updated_at = (
        datetime.fromtimestamp(updated_ts, SHANGHAI).isoformat()
        if updated_ts is not None else None
    )
    return {
        "id": item_id,
        "code": code,
        "vendor_key": vendor_key,
        "vendor_label": VENDORS[vendor_key],
        "window_label": window_label,
        "mac_enabled": bool(mac_enabled),
        "used_pct": used_pct,
        "time_pct": time_pct,
        "pace_level": pace,
        "resets_at": resets_at,
        "remaining_seconds": remaining_seconds,
        "updated_at": updated_at,
        "stale": bool(stale),
        "status": status,
    }


def summary_payload(now=None):
    """Build the full 11-object structured usage JSON payload."""
    now = _normalize_now(now)
    enabled = load_vendors()

    slot_data = {}

    claude_data, claude_ts, claude_stale, claude_fb = _read_vendor_snapshot(RAW, now)
    slot_data["claude_5h"] = (
        _window_metrics_from_data(claude_data, ("five_hour", "fiveHour"), now, 5 * 3600),
        claude_ts, claude_stale, claude_fb,
    )
    slot_data["claude_7d"] = (
        _window_metrics_from_data(claude_data, ("seven_day", "sevenDay"), now, 7 * 86400),
        claude_ts, claude_stale, claude_fb,
    )

    codex_data, codex_ts, codex_stale, codex_fb = _read_vendor_snapshot(CODEX_RAW, now)
    limits = codex_data.get("rate_limits") if codex_data else None
    if isinstance(limits, dict) and str(limits.get("plan_type", "")).lower() == "free":
        slot_data["codex_5h"] = (None, codex_ts, codex_stale, "free_plan")
        slot_data["codex_7d"] = (None, codex_ts, codex_stale, "free_plan")
    else:
        windows = codex_windows(codex_data) if codex_data else {}
        c5 = windows.get(300)
        c7 = windows.get(10080)
        slot_data["codex_5h"] = (
            _window_metrics(c5[0], c5[1], now, c5[2]) if c5 else None,
            codex_ts, codex_stale, codex_fb,
        )
        slot_data["codex_7d"] = (
            _window_metrics(c7[0], c7[1], now, c7[2]) if c7 else None,
            codex_ts, codex_stale, codex_fb,
        )

    kimi_data, kimi_ts, kimi_stale, kimi_fb = _read_vendor_snapshot(KIMI_RAW, now)
    slot_data["kimi_5h"] = (
        _window_metrics_from_data(kimi_data, ("five_hour", "fiveHour"), now, 5 * 3600),
        kimi_ts, kimi_stale, kimi_fb,
    )
    slot_data["kimi_30d"] = (
        _window_metrics_from_data(kimi_data, ("cycle",), now, 30 * 86400),
        kimi_ts, kimi_stale, kimi_fb,
    )

    grok_data, grok_ts, grok_stale, grok_fb = _read_vendor_snapshot(CURSOR_RAW, now)
    slot_data["grok_7d"] = (
        _window_metrics_from_data(grok_data, ("seven_day", "sevenDay"), now, 7 * 86400),
        grok_ts, grok_stale, grok_fb,
    )

    ag_data, ag_ts, ag_stale = _read_snapshot(antigravity_usage.RAW, now)
    ag_state = antigravity_usage.load_state()
    ag_auth_failed = bool(ag_state.get("auth_failed")) or (
        isinstance(ag_data, dict) and "认证失效" in str(ag_data.get("error", ""))
    )
    ag_fb = "auth_failed" if ag_auth_failed else "no_data"
    ag_slots = _antigravity_slot_metrics(ag_data, now)
    for slot_id, metrics in ag_slots.items():
        slot_data[slot_id] = (metrics, ag_ts, ag_stale, ag_fb)

    items = []
    for item_id, code, vendor_key, window_label in ITEM_SPECS:
        metrics, updated_ts, stale, fallback_status = slot_data[item_id]
        items.append(_build_item(
            item_id,
            code,
            vendor_key,
            window_label,
            enabled.get(vendor_key, True),
            metrics,
            updated_ts=updated_ts,
            stale=stale,
            fallback_status=fallback_status,
        ))

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now.isoformat(),
        "timezone": TIMEZONE_NAME,
        "stale_after_seconds": STALE_SECONDS,
        "items": items,
    }


if __name__ == "__main__":
    print(summary())
