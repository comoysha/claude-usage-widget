"""Supply the same visibility choices to the widget and its mobile summary."""

import json
import sys
from pathlib import Path


ANTIGRAVITY_VENDORS = ("antigravity_gemini", "antigravity_claude")
VENDORS = {
    "claude": "Claude",
    "codex": "Codex",
    "kimi": "Kimi",
    "grok": "Grok",
    "antigravity_gemini": "Google Antigravity (Gemini)",
    "antigravity_claude": "Google Antigravity (Claude / GPT)",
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
    legacy_antigravity = saved.get("antigravity", True)
    state = {}
    for key in VENDORS:
        if key in saved:
            state[key] = bool(saved[key])
        elif key in ANTIGRAVITY_VENDORS:
            state[key] = bool(legacy_antigravity)
        else:
            state[key] = True
    return state


def antigravity_enabled(vendors):
    """Return True when any split Antigravity vendor or legacy key is enabled."""
    return bool(
        vendors.get("antigravity")
        or any(vendors.get(key) for key in ANTIGRAVITY_VENDORS)
    )


if __name__ == "__main__":
    key = sys.argv[1] if len(sys.argv) > 1 else ""
    if key in VENDORS:
        state = load_vendors()
        state[key] = not state[key]
        temporary = VENDOR_STATE.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2))
        temporary.replace(VENDOR_STATE)
