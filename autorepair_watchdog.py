"""轻量独立 Watchdog：监控 .autorepair/heartbeat.json 是否超时，停摆时发一次飞书告警。"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import feishu_notify

DEFAULT_HEARTBEAT = Path(".autorepair/heartbeat.json")
DEFAULT_STATE = Path(".autorepair/watchdog.json")
DEFAULT_STALE_AFTER = 5400  # 90 分钟，适配每小时巡检


def _parse_iso_timestamp(value: Any) -> Optional[float]:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def read_heartbeat_timestamp(heartbeat_path: Path) -> Optional[float]:
    """读取心跳时间戳（优先 JSON updated_at，回退文件 mtime；缺失返回 None）。"""
    if not heartbeat_path.exists():
        return None
    try:
        data = json.loads(heartbeat_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            ts = _parse_iso_timestamp(data.get("updated_at"))
            if ts is not None:
                return ts
    except (OSError, ValueError):
        pass
    try:
        return heartbeat_path.stat().st_mtime
    except OSError:
        return None


def load_state(state_path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {"alerting": False}


def save_state(state_path: Path, state: Dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(state_path)


def check_once(
    *,
    heartbeat_path: Path = DEFAULT_HEARTBEAT,
    state_path: Path = DEFAULT_STATE,
    stale_after_sec: int = DEFAULT_STALE_AFTER,
    dry_run: bool = False,
    now_ts: Optional[float] = None,
) -> int:
    """执行一次心跳检查。返回进程退出码（0）。"""
    now = now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp()
    hb_ts = read_heartbeat_timestamp(heartbeat_path)
    state = load_state(state_path)
    was_alerting = bool(state.get("alerting", False))

    is_stale = hb_ts is None or (now - hb_ts) > stale_after_sec
    now_iso = datetime.fromtimestamp(now, tz=timezone.utc).isoformat()

    if is_stale:
        if was_alerting:
            return 0
        reason = (
            f"心跳文件缺失：`{heartbeat_path}`"
            if hb_ts is None
            else f"距上次心跳已过去 {int(now - hb_ts)} 秒（阈值 {stale_after_sec} 秒）"
        )
        if dry_run:
            print(f"[dry-run] 将发送停摆告警：{reason}")
            return 0
        ok = feishu_notify.notify_card(
            "用量自愈巡检停摆",
            f"**状态**：巡检心跳超时\n**详情**：{reason}\n**时间**：{now_iso}",
            level="error",
            note="请检查 Orca automations 与本机任务状态。",
        )
        if ok:
            state["alerting"] = True
            state["last_alert_at"] = now_iso
            save_state(state_path, state)
        return 0

    # 心跳正常
    if was_alerting:
        if dry_run:
            print("[dry-run] 将发送恢复通知并重置告警状态")
            return 0
        ok = feishu_notify.notify_card(
            "用量自愈巡检恢复",
            f"**状态**：巡检心跳已恢复正常\n**时间**：{now_iso}",
            level="success",
        )
        if ok:
            state["alerting"] = False
            state["last_recovery_at"] = now_iso
            save_state(state_path, state)
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="用量自愈巡检 Watchdog")
    parser.add_argument("--heartbeat", type=Path, default=DEFAULT_HEARTBEAT, help="心跳文件路径")
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE, help="Watchdog 状态文件路径")
    parser.add_argument("--stale-after", type=int, default=DEFAULT_STALE_AFTER, help="超时阈值（秒）")
    parser.add_argument("--dry-run", action="store_true", help="仅打印动作，不发飞书也不写状态")
    args = parser.parse_args(argv)
    return check_once(
        heartbeat_path=args.heartbeat,
        state_path=args.state,
        stale_after_sec=args.stale_after,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    sys.exit(main())
