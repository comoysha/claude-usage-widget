"""Incident state machine, circuit breaker, and Feishu notification outbox."""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .config import REPO_ROOT, atomic_write_json, load_config, state_dir

VALID_STATES = (
    "discovered",
    "repairing",
    "reviewing",
    "awaiting_merge",
    "done",
    "needs_attention",
)

CardSender = Callable[..., bool]


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def incident_path(vendor: str, repo_root: Optional[Path] = None) -> Path:
    return state_dir(repo_root) / "incidents" / f"{vendor}.json"


def outbox_path(repo_root: Optional[Path] = None) -> Path:
    return state_dir(repo_root) / "outbox.json"


def load_incident(vendor: str, repo_root: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    path = incident_path(vendor, repo_root)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def save_incident(vendor: str, incident: Dict[str, Any], repo_root: Optional[Path] = None) -> None:
    atomic_write_json(incident_path(vendor, repo_root), incident)


def open_or_get_incident(
    vendor: str,
    reason: str,
    *,
    repo_root: Optional[Path] = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Return existing open incident or create a new 'discovered' incident."""
    ts = now if now is not None else time.time()
    existing = load_incident(vendor, repo_root)
    if existing and existing.get("state") != "done":
        existing["last_seen_at"] = _iso(ts)
        if reason:
            existing["reason"] = reason
        save_incident(vendor, existing, repo_root)
        return existing

    incident: Dict[str, Any] = {
        "vendor": vendor,
        "state": "discovered",
        "reason": reason,
        "attempts": 0,
        "created_at": _iso(ts),
        "updated_at": _iso(ts),
        "last_seen_at": _iso(ts),
        "last_notified": {},
        "history": [{"state": "discovered", "at": _iso(ts), "note": reason}],
    }
    save_incident(vendor, incident, repo_root)
    return incident


def transition_incident(
    vendor: str,
    new_state: str,
    *,
    repo_root: Optional[Path] = None,
    now: Optional[float] = None,
    note: str = "",
) -> Dict[str, Any]:
    """Transition an incident to a valid state and persist atomically."""
    if new_state not in VALID_STATES:
        raise ValueError(f"invalid state: {new_state!r}")
    ts = now if now is not None else time.time()
    incident = load_incident(vendor, repo_root)
    if incident is None:
        incident = open_or_get_incident(vendor, note or "created", repo_root=repo_root, now=ts)

    incident["state"] = new_state
    incident["updated_at"] = _iso(ts)
    incident.setdefault("history", []).append({"state": new_state, "at": _iso(ts), "note": note})
    save_incident(vendor, incident, repo_root)
    return incident


def record_attempt(
    vendor: str,
    *,
    repo_root: Optional[Path] = None,
    cfg: Optional[Dict[str, Any]] = None,
    now: Optional[float] = None,
    note: str = "",
) -> Dict[str, Any]:
    """Record a repair attempt; trip circuit breaker to needs_attention if > max_attempts."""
    ts = now if now is not None else time.time()
    config = cfg if cfg is not None else load_config(repo_root=repo_root)
    max_attempts = int(config.get("max_attempts", 2))

    incident = load_incident(vendor, repo_root)
    if incident is None or incident.get("state") == "done":
        incident = open_or_get_incident(vendor, note or "repair_attempt", repo_root=repo_root, now=ts)

    attempts = int(incident.get("attempts", 0)) + 1
    incident["attempts"] = attempts
    if attempts > max_attempts:
        new_state = "needs_attention"
        entry_note = note or f"exceeded max_attempts ({max_attempts})"
    else:
        new_state = "repairing"
        entry_note = note or f"attempt {attempts}/{max_attempts}"

    incident["state"] = new_state
    incident["updated_at"] = _iso(ts)
    incident.setdefault("history", []).append({"state": new_state, "at": _iso(ts), "note": entry_note})
    save_incident(vendor, incident, repo_root)
    return incident


def _default_sender(repo_root: Path) -> CardSender:
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    import feishu_notify  # noqa: PLC0415

    return getattr(feishu_notify, "send_card", None) or feishu_notify.notify_card


def _load_outbox(repo_root: Optional[Path] = None) -> List[Dict[str, Any]]:
    path = outbox_path(repo_root)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save_outbox(items: List[Dict[str, Any]], repo_root: Optional[Path] = None) -> None:
    atomic_write_json(outbox_path(repo_root), items)


def notify_with_cooldown(
    vendor: str,
    alert_kind: str,
    title: str,
    markdown: str,
    *,
    level: str = "warning",
    note: str = "",
    repo_root: Optional[Path] = None,
    cfg: Optional[Dict[str, Any]] = None,
    now: Optional[float] = None,
    sender: Optional[CardSender] = None,
) -> Dict[str, Any]:
    """Send a Feishu card with per-kind cooldown deduplication and outbox fallback."""
    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    ts = now if now is not None else time.time()
    config = cfg if cfg is not None else load_config(repo_root=root)
    cooldown = float(config.get("notify_cooldown_sec", 86400))

    incident = load_incident(vendor, root)
    if incident is None:
        incident = open_or_get_incident(vendor, alert_kind, repo_root=root, now=ts)

    last_notified = incident.setdefault("last_notified", {})
    prev_ts = last_notified.get(alert_kind)
    if isinstance(prev_ts, (int, float)) and (ts - float(prev_ts)) < cooldown:
        return {"sent": False, "skipped": "cooldown"}

    send_fn = sender or _default_sender(root)
    try:
        ok = bool(send_fn(title, markdown, level=level, note=note))
    except Exception:  # noqa: BLE001
        ok = False

    if ok:
        last_notified[alert_kind] = ts
        incident["updated_at"] = _iso(ts)
        save_incident(vendor, incident, root)
        return {"sent": True}

    outbox = _load_outbox(root)
    outbox.append(
        {
            "vendor": vendor,
            "alert_kind": alert_kind,
            "title": title,
            "markdown": markdown,
            "level": level,
            "note": note,
            "queued_at": _iso(ts),
        }
    )
    _save_outbox(outbox, root)
    return {"sent": False, "queued": True}


def flush_outbox(
    *,
    repo_root: Optional[Path] = None,
    sender: Optional[CardSender] = None,
    now: Optional[float] = None,
) -> Dict[str, int]:
    """Retry queued notifications in .autorepair/outbox.json."""
    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    ts = now if now is not None else time.time()
    outbox = _load_outbox(root)
    if not outbox:
        return {"sent": 0, "remaining": 0}

    send_fn = sender or _default_sender(root)
    remaining: List[Dict[str, Any]] = []
    sent = 0
    for item in outbox:
        try:
            ok = bool(
                send_fn(
                    item["title"],
                    item["markdown"],
                    level=item.get("level", "warning"),
                    note=item.get("note", ""),
                )
            )
        except Exception:  # noqa: BLE001
            ok = False

        if ok:
            sent += 1
            vendor = item.get("vendor")
            alert_kind = item.get("alert_kind")
            if vendor and alert_kind:
                incident = load_incident(vendor, root)
                if incident is not None:
                    incident.setdefault("last_notified", {})[alert_kind] = ts
                    incident["updated_at"] = _iso(ts)
                    save_incident(vendor, incident, root)
        else:
            remaining.append(item)

    _save_outbox(remaining, root)
    return {"sent": sent, "remaining": len(remaining)}
