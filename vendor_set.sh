#!/bin/bash
# SwiftBar menu action: toggle one provider by its configuration key.
DIR="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$DIR/vendor_config.py" "$1"
