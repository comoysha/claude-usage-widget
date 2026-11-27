"""Supply the same visibility choices to the widget and its mobile summary."""

import json
import sys
from pathlib import Path


VENDORS = {
    "claude": "Claude",
    "codex": "Codex",
    "kimi": "Kimi",
    "grok": "Grok",
    "antigravity": "Google Antigravity",
}
VENDOR_STATE = Path(__file__).resolve().with_name("vendor_state.json")


def load_vendors(path=VENDOR_STATE):
    """Missing entries are enabled, including for older configuration files."""
    try:
        saved = json.loads(path.read_text())
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    return {key: bool(saved.get(key, True)) for key in VENDORS}


if __name__ == "__main__":
    key = sys.argv[1] if len(sys.argv) > 1 else ""
    if key in VENDORS:
        state = load_vendors()
        state[key] = not state[key]
        temporary = VENDOR_STATE.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2))
        temporary.replace(VENDOR_STATE)
