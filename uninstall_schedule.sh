#!/usr/bin/env bash
set -euo pipefail

LABEL="com.nifty.fnoengine"
PLIST_PATH="${HOME}/Library/LaunchAgents/${LABEL}.plist"
USER_DOMAIN="gui/$(id -u)"

launchctl bootout "${USER_DOMAIN}/${LABEL}" >/dev/null 2>&1 || true
rm -f "${PLIST_PATH}"
echo "Unloaded and removed ${PLIST_PATH}"
