#!/usr/bin/env bash
set -euo pipefail

# Copy this script into the target project and only edit the config block below.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

SERVICE_LABEL="${SERVICE_LABEL:-com.xiayue.claude-usage-mobile}"
PLIST_BASENAME="${PLIST_BASENAME:-${SERVICE_LABEL}.plist}"
PLIST_SOURCE="${PLIST_SOURCE:-${PROJECT_ROOT}/launchd/${PLIST_BASENAME}}"
PLIST_DEST="${PLIST_DEST:-${HOME}/Library/LaunchAgents/${PLIST_BASENAME}}"
LOG_DIR="${LOG_DIR:-${PROJECT_ROOT}/logs}"

export TZ="Asia/Shanghai"

mkdir -p "${HOME}/Library/LaunchAgents"
mkdir -p "${LOG_DIR}"

if [[ ! -f "${PLIST_SOURCE}" ]]; then
  echo "LaunchAgent plist not found: ${PLIST_SOURCE}" >&2
  exit 1
fi

launchctl bootout "gui/$(id -u)/${SERVICE_LABEL}" >/dev/null 2>&1 || true
cp "${PLIST_SOURCE}" "${PLIST_DEST}"
chmod 644 "${PLIST_DEST}"
launchctl bootstrap "gui/$(id -u)" "${PLIST_DEST}"
launchctl enable "gui/$(id -u)/${SERVICE_LABEL}" >/dev/null 2>&1 || true
launchctl kickstart -k "gui/$(id -u)/${SERVICE_LABEL}"

echo "Installed and started ${SERVICE_LABEL} at $(TZ=Asia/Shanghai date '+%Y-%m-%d %H:%M:%S %Z')"
launchctl print "gui/$(id -u)/${SERVICE_LABEL}" | sed -n '1,60p'
