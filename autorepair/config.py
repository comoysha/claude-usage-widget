"""Configuration loader and atomic JSON persistence helpers for autorepair."""

from __future__ import annotations

import copy
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
STATE_DIR_NAME = ".autorepair"

DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "auto_merge": False,
    "required_checks": ["tests"],
    "max_attempts": 2,
    "grace_sec": 300,
    "stale_after_sec": 7200,
    "notify_cooldown_sec": 86400,
    "vendor_files": {
        "claude": ["fetch_usage.py", "README.md"],
        "codex": ["fetch_codex_usage.py", "README.md"],
        "kimi": ["fetch_kimi_usage.py", "README.md"],
        "grok": ["fetch_cursor_usage.py", "README.md"],
        "antigravity": ["antigravity_usage.py", "README.md"],
    },
}


def state_dir(repo_root: Optional[Path] = None) -> Path:
    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    return root / STATE_DIR_NAME


def _merge_config(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if key == "vendor_files" and isinstance(value, dict) and isinstance(merged.get(key), dict):
            vf = copy.deepcopy(merged[key])
            for vendor, files in value.items():
                if isinstance(files, list):
                    vf[vendor] = list(files)
            merged[key] = vf
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def load_config(
    path: Optional[Path] = None,
    *,
    repo_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Load default config and merge local .autorepair/config.json if present."""
    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    cfg = copy.deepcopy(DEFAULT_CONFIG)

    example_path = root / "config" / "autorepair.example.json"
    if example_path.is_file():
        try:
            example_data = json.loads(example_path.read_text(encoding="utf-8"))
            if isinstance(example_data, dict):
                cfg = _merge_config(cfg, example_data)
        except (OSError, ValueError):
            pass

    cfg_path = Path(path) if path is not None else state_dir(root) / "config.json"
    if cfg_path.is_file():
        try:
            user_data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(user_data, dict):
                cfg = _merge_config(cfg, user_data)
        except (OSError, ValueError):
            pass

    return cfg


def atomic_write_json(path: Path, data: Any) -> None:
    """Atomically write JSON to path using a temp file in the same directory."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
