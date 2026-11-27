#!/usr/bin/env bash
set -euo pipefail

# Copy this script into the target project and set a narrow PROCESS_MATCH if needed.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

SERVICE_LABEL="${SERVICE_LABEL:-com.xiayue.claude-usage-mobile}"
PLIST_BASENAME="${PLIST_BASENAME:-${SERVICE_LABEL}.plist}"
PLIST_DEST="${PLIST_DEST:-${HOME}/Library/LaunchAgents/${PLIST_BASENAME}}"
PID_FILE="${PID_FILE:-}"
PROCESS_MATCH="${PROCESS_MATCH:-}"
REMOVE_LOGS="${REMOVE_LOGS:-0}"
LOG_DIR="${LOG_DIR:-${PROJECT_ROOT}/logs}"

export TZ="Asia/Shanghai"

launchctl bootout "gui/$(id -u)/${SERVICE_LABEL}" >/dev/null 2>&1 || true
launchctl disable "gui/$(id -u)/${SERVICE_LABEL}" >/dev/null 2>&1 || true
rm -f "${PLIST_DEST}"

if [[ -n "${PID_FILE}" && -f "${PID_FILE}" ]]; then
  PID="$(tr -d '[:space:]' < "${PID_FILE}")"
  if [[ -n "${PID}" ]] && kill -0 "${PID}" >/dev/null 2>&1; then
    kill "${PID}" >/dev/null 2>&1 || true
  fi
  rm -f "${PID_FILE}"
fi

if [[ -n "${PROCESS_MATCH}" ]]; then
  pkill -f "${PROCESS_MATCH}" >/dev/null 2>&1 || true
fi

if [[ "${REMOVE_LOGS}" == "1" ]]; then
  rm -f "${LOG_DIR}/${SERVICE_LABEL}.stdout.log" "${LOG_DIR}/${SERVICE_LABEL}.stderr.log"
fi

echo "Uninstalled and stopped ${SERVICE_LABEL} at $(TZ=Asia/Shanghai date '+%Y-%m-%d %H:%M:%S %Z')"
