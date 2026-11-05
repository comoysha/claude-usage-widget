#!/bin/bash
# SwiftBar 菜单动作：切换供应商显隐（多选，默认全选）。param1 = claude | codex | kimi | grok
DIR="$(cd "$(dirname "$0")" && pwd)"
case "$1" in
  claude|codex|kimi|grok)
    python3 - "$DIR" "$1" <<'EOF'
import json, pathlib, sys

d = pathlib.Path(sys.argv[1])
key = sys.argv[2]
state = {"claude": True, "codex": True, "kimi": True, "grok": True}
f = d / "vendor_state.json"
try:
    saved = json.loads(f.read_text())
    if isinstance(saved, dict):
        for k in state:
            if k in saved:
                state[k] = bool(saved[k])
except Exception:
    pass
state[key] = not state[key]
tmp = d / "vendor_state.json.tmp"
tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2))
tmp.rename(f)
EOF
    ;;
esac
