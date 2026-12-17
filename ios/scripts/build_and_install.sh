#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IOS_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
PROJECT_PATH="$IOS_DIR/UsageWidget.xcodeproj"
SCHEME="UsageWidgetApp"
DEVELOPMENT_TEAM="${DEVELOPMENT_TEAM:-CYVBAW2826}"
DERIVED_DATA_SIM="$IOS_DIR/DerivedData/Sim"
DERIVED_DATA_DEVICE="$IOS_DIR/DerivedData/Device"

usage() {
  cat <<'EOF'
Usage: build_and_install.sh <command> [options]

Commands:
  test [--simulator <name|UDID>]
      Run xcodegen generate and execute full xcodebuild test (UsageWidgetTests)
      on an available iPhone Simulator (CODE_SIGNING_ALLOWED=NO).

  build-device [--configuration <Debug|Release>]
      Run xcodegen generate and build a signed device .app bundle using
      DEVELOPMENT_TEAM=CYVBAW2826.

  install [--device <UDID>] [--configuration <Debug|Release>]
      Build the device .app bundle and install it onto a connected iPhone via
      xcrun devicectl device install app. Auto-detects the first connected
      iPhone if --device is omitted.

Options:
  -h, --help      Show this help message and exit.

Environment overrides:
  DEVELOPMENT_TEAM   Apple Developer Team ID (default: CYVBAW2826)
  SIMULATOR_UDID     Explicit iOS Simulator UDID for `test`
  SIMULATOR_NAME     Explicit iOS Simulator name for `test`

Examples:
  ./ios/scripts/build_and_install.sh test
  ./ios/scripts/build_and_install.sh build-device
  ./ios/scripts/build_and_install.sh install
  ./ios/scripts/build_and_install.sh install --device <iPhone-UDID>
EOF
}

require_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "Error: required command '$1' not found in PATH." >&2
    exit 1
  fi
}

generate_project() {
  require_cmd xcodegen
  echo "==> Generating UsageWidget.xcodeproj via xcodegen..."
  (cd "$IOS_DIR" && xcodegen generate)
}

resolve_simulator_destination() {
  local requested="${1:-}"
  if [[ -n "$requested" ]]; then
    if [[ "$requested" =~ ^[0-9A-Fa-f-]{36}$ ]]; then
      echo "platform=iOS Simulator,id=$requested"
    else
      echo "platform=iOS Simulator,name=$requested"
    fi
    return
  fi

  if [[ -n "${SIMULATOR_UDID:-}" ]]; then
    echo "platform=iOS Simulator,id=$SIMULATOR_UDID"
    return
  fi

  if [[ -n "${SIMULATOR_NAME:-}" ]]; then
    echo "platform=iOS Simulator,name=$SIMULATOR_NAME"
    return
  fi

  local udid
  udid="$(python3 - <<'PY'
import json, subprocess, sys

raw = subprocess.check_output(
    ["xcrun", "simctl", "list", "devices", "available", "--json"],
    text=True,
)
data = json.loads(raw)
devices = data.get("devices", {})

def runtime_version(key: str):
    parts = key.split("iOS-")
    if len(parts) != 2:
        return ()
    return tuple(int(p) for p in parts[1].split("-") if p.isdigit())

candidates = []
for runtime, dev_list in devices.items():
    if "iOS-" not in runtime:
        continue
    ver = runtime_version(runtime)
    for dev in dev_list:
        if not dev.get("isAvailable", False):
            continue
        name = dev.get("name", "")
        if "iPhone" not in name:
            continue
        booted_rank = 1 if dev.get("state") == "Booted" else 0
        candidates.append((booted_rank, ver, name, dev["udid"]))

if not candidates:
    sys.exit(1)

candidates.sort(reverse=True)
print(candidates[0][3])
PY
)" || {
    echo "Error: no available iPhone Simulator found." >&2
    exit 1
  }

  echo "platform=iOS Simulator,id=$udid"
}

discover_connected_iphone() {
  local tmp_json
  tmp_json="$(mktemp "${TMPDIR:-/tmp}/devicectl-devices.XXXXXX.json")"
  trap 'rm -f "$tmp_json"' RETURN

  xcrun devicectl list devices --json-output "$tmp_json" >/dev/null 2>&1 || true

  python3 - "$tmp_json" <<'PY'
import json, sys

path = sys.argv[1]
try:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
except Exception:
    sys.exit(1)

devices = data.get("result", {}).get("devices", [])
for dev in devices:
    hw = dev.get("hardwareProperties", {})
    conn = dev.get("connectionProperties", {})
    platform = (hw.get("platform") or "").lower()
    device_type = (hw.get("deviceType") or "").lower()
    transport = conn.get("transportType") or ""
    tunnel = (conn.get("tunnelState") or "").lower()
    if platform == "ios" or device_type == "iphone":
        if transport or tunnel in ("connected", "available"):
            udid = dev.get("identifier") or hw.get("udid")
            if udid:
                print(udid)
                sys.exit(0)
sys.exit(1)
PY
}

cmd_test() {
  local simulator_arg=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --simulator)
        simulator_arg="${2:-}"
        shift 2
        ;;
      -h|--help)
        usage
        exit 0
        ;;
      *)
        echo "Unknown option for test: $1" >&2
        exit 2
        ;;
    esac
  done

  require_cmd xcodebuild
  require_cmd xcrun
  generate_project

  local destination
  destination="$(resolve_simulator_destination "$simulator_arg")"
  echo "==> Running xcodebuild test on destination: $destination"

  xcodebuild test \
    -project "$PROJECT_PATH" \
    -scheme "$SCHEME" \
    -destination "$destination" \
    -derivedDataPath "$DERIVED_DATA_SIM" \
    CODE_SIGNING_ALLOWED=NO
}

cmd_build_device() {
  local configuration="Release"
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --configuration)
        configuration="${2:-Release}"
        shift 2
        ;;
      -h|--help)
        usage
        exit 0
        ;;
      *)
        echo "Unknown option for build-device: $1" >&2
        exit 2
        ;;
    esac
  done

  require_cmd xcodebuild
  generate_project

  echo "==> Building signed iOS device app ($configuration, team=$DEVELOPMENT_TEAM)..."
  xcodebuild build \
    -project "$PROJECT_PATH" \
    -scheme "$SCHEME" \
    -configuration "$configuration" \
    -destination "generic/platform=iOS" \
    -derivedDataPath "$DERIVED_DATA_DEVICE" \
    -allowProvisioningUpdates \
    DEVELOPMENT_TEAM="$DEVELOPMENT_TEAM"

  local app_path="$DERIVED_DATA_DEVICE/Build/Products/${configuration}-iphoneos/UsageWidgetApp.app"
  if [[ ! -d "$app_path" ]]; then
    echo "Error: expected built app not found at $app_path" >&2
    exit 1
  fi
  echo "==> Built device app: $app_path"
}

cmd_install() {
  local device_udid=""
  local configuration="Release"
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --device)
        device_udid="${2:-}"
        shift 2
        ;;
      --configuration)
        configuration="${2:-Release}"
        shift 2
        ;;
      -h|--help)
        usage
        exit 0
        ;;
      *)
        echo "Unknown option for install: $1" >&2
        exit 2
        ;;
    esac
  done

  require_cmd xcrun
  cmd_build_device --configuration "$configuration"

  if [[ -z "$device_udid" ]]; then
    echo "==> Discovering connected iPhone via xcrun devicectl..."
    if ! device_udid="$(discover_connected_iphone)"; then
      echo "Error: no connected iPhone detected. Connect via USB/Wi-Fi or pass --device <UDID>." >&2
      exit 1
    fi
  fi

  local app_path="$DERIVED_DATA_DEVICE/Build/Products/${configuration}-iphoneos/UsageWidgetApp.app"
  echo "==> Installing $app_path to device $device_udid..."
  xcrun devicectl device install app --device "$device_udid" "$app_path"
  echo "==> Installed UsageWidgetApp successfully."
}

main() {
  if [[ $# -eq 0 ]]; then
    usage
    exit 1
  fi

  local subcommand="$1"
  shift

  case "$subcommand" in
    -h|--help|help)
      usage
      ;;
    test)
      cmd_test "$@"
      ;;
    build-device)
      cmd_build_device "$@"
      ;;
    install)
      cmd_install "$@"
      ;;
    *)
      echo "Unknown command: $subcommand" >&2
      usage >&2
      exit 2
      ;;
  esac
}

main "$@"
