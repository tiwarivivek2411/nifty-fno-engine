#!/usr/bin/env bash
set -euo pipefail

LABEL="com.nifty.fnoengine"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEMPLATE_PATH="${SCRIPT_DIR}/com.nifty.fnoengine.plist.template"
TARGET_DIR="${HOME}/Library/LaunchAgents"
PLIST_PATH="${TARGET_DIR}/${LABEL}.plist"
LOG_DIR="${SCRIPT_DIR}/data/logs"

DRY_RUN=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        -h|--help)
            echo "Usage: $(basename "$0") [--dry-run]"
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            exit 1
            ;;
    esac
done

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "Error: install_schedule.sh is for macOS only." >&2
    exit 1
fi

if [[ "${EUID}" -eq 0 ]]; then
    echo "Error: Do not run this script with sudo." >&2
    exit 1
fi

if [[ -x "${SCRIPT_DIR}/.venv/bin/python3" ]]; then
    PYTHON_BIN="${SCRIPT_DIR}/.venv/bin/python3"
elif command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python3)"
else
    echo "Error: python3 not found." >&2
    exit 1
fi

mkdir -p "${TARGET_DIR}" "${LOG_DIR}"

render_plist() {
    local dest="$1"
    "${PYTHON_BIN}" - "${TEMPLATE_PATH}" "${dest}" "${PYTHON_BIN}" "${SCRIPT_DIR}" "${LOG_DIR}" <<'PY'
import sys
from pathlib import Path
from xml.sax.saxutils import escape

template_path, dest_path, py_bin, work_dir, log_dir = sys.argv[1:]
content = Path(template_path).read_text(encoding="utf-8")
for key, val in {
    "__PYTHON_BIN__": escape(py_bin),
    "__WORK_DIR__": escape(work_dir),
    "__LOG_DIR__": escape(log_dir),
}.items():
    content = content.replace(key, val)
Path(dest_path).write_text(content, encoding="utf-8")
PY
}

if [[ "${DRY_RUN}" -eq 1 ]]; then
    TMP_PLIST="$(mktemp)"
    trap 'rm -f "${TMP_PLIST}"' EXIT
    render_plist "${TMP_PLIST}"
    plutil -lint "${TMP_PLIST}"
    cat "${TMP_PLIST}"
    exit 0
fi

render_plist "${PLIST_PATH}"
plutil -lint "${PLIST_PATH}"

USER_DOMAIN="gui/$(id -u)"
launchctl bootout "${USER_DOMAIN}/${LABEL}" >/dev/null 2>&1 || true
launchctl bootstrap "${USER_DOMAIN}" "${PLIST_PATH}"
launchctl enable "${USER_DOMAIN}/${LABEL}" >/dev/null 2>&1 || true

echo "Installed and loaded ${LABEL} -> ${PLIST_PATH}"
echo "Schedule: Mon-Fri 08:00 AM (using existing pmset wake schedule)"
echo "Logs: ${LOG_DIR}/launchd_stdout.log and ${LOG_DIR}/launchd_stderr.log"
