#!/usr/bin/env bash
set -euo pipefail

# Installs (or previews with --dry-run) a Mon-Fri macOS LaunchAgent wrapped with
# `caffeinate -i -s -u` (matching sahi-pnl-protect) and optionally configures
# `sudo pmset repeat wakeorpoweron` so the Mac wakes up automatically every weekday
# morning, pings your phone (Sinch WhatsApp/SMS, Telegram, ntfy, /totp), and waits
# for today's Angel One TOTP.

LABEL="com.nifty.fno.morning.totp"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PLIST_DIR="${HOME}/Library/LaunchAgents"
PLIST_PATH="${PLIST_DIR}/${LABEL}.plist"
LOG_DIR="${REPO_DIR}/data/logs"
PYTHON_BIN="${PYTHON_BIN:-$(command -v python3)}"

MODE="install"
HOUR="9"
MINUTE="0"
WAKE_TIME="08:59:30"
HOST="0.0.0.0"
PORT="5056"
SKIP_WAKE=0
RUN_LIVE=0
INTERVAL="all"

usage() {
  cat <<EOF
Usage: $(basename "$0") [OPTIONS]

Install the weekday morning LaunchAgent for NIFTY F&O Engine (wrapped with
/usr/bin/caffeinate -i -s -u) and configure macOS wake-from-sleep via pmset.

Options:
  --dry-run            Render and lint plist without installing or changing pmset
  --no-wake            Install LaunchAgent only; skip 'sudo pmset repeat wakeorpoweron'
  --run-live           Run full '--mode live --wait-for-totp --notify-totp' on wake
                       instead of standalone '--mode totp-listen'
  --interval SPEC      Timeframes when --run-live is used (default: all)
  --hour H             Start hour (default: 9)
  --minute M           Start minute (default: 0)
  --wake-time HH:MM:SS pmset repeat wakeorpoweron time (default: 08:59:30)
  --host HOST          HTTP bind host (default: 0.0.0.0)
  --port PORT          HTTP bind port (default: 5056)
  --uninstall          Unload and remove the LaunchAgent
  -h, --help           Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) MODE="dry-run"; shift ;;
    --uninstall) MODE="uninstall"; shift ;;
    --no-wake) SKIP_WAKE=1; shift ;;
    --run-live) RUN_LIVE=1; shift ;;
    --interval) INTERVAL="$2"; shift 2 ;;
    --hour) HOUR="$2"; shift 2 ;;
    --minute) MINUTE="$2"; shift 2 ;;
    --wake-time) WAKE_TIME="$2"; shift 2 ;;
    --host) HOST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
  esac
done

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Error: $(basename "$0") is for macOS only." >&2
  exit 1
fi

USER_DOMAIN="gui/$(id -u)"

if [[ "$MODE" == "uninstall" ]]; then
  launchctl bootout "${USER_DOMAIN}/${LABEL}" >/dev/null 2>&1 || \
    launchctl unload -w "$PLIST_PATH" >/dev/null 2>&1 || true
  rm -f "$PLIST_PATH"
  echo "Removed $PLIST_PATH"
  exit 0
fi

if [[ "${EUID}" -eq 0 ]]; then
  echo "Error: Do not run this script with sudo." >&2
  echo "Run as your normal user; it will ask for sudo only for pmset." >&2
  exit 1
fi

render_plist() {
  local mode_args=""
  if [[ "$RUN_LIVE" -eq 1 ]]; then
    mode_args=$(cat <<ARGS
    <string>--mode</string>
    <string>live</string>
    <string>--wait-for-totp</string>
    <string>--notify-totp</string>
    <string>--algo</string>
    <string>all</string>
    <string>--exec-mode</string>
    <string>all</string>
    <string>--sl-tp</string>
    <string>FIXED_15X</string>
    <string>--interval</string>
    <string>${INTERVAL}</string>
ARGS
)
  else
    mode_args=$(cat <<ARGS
    <string>--mode</string>
    <string>totp-listen</string>
    <string>--notify-totp</string>
ARGS
)
  fi

  cat <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>WorkingDirectory</key>
  <string>${REPO_DIR}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/caffeinate</string>
    <string>-i</string>
    <string>-s</string>
    <string>-u</string>
    <string>${PYTHON_BIN}</string>
    <string>${REPO_DIR}/main.py</string>
${mode_args}
    <string>--host</string>
    <string>${HOST}</string>
    <string>--port</string>
    <string>${PORT}</string>
    <string>--totp-timeout</string>
    <string>3600</string>
  </array>
  <key>StartCalendarInterval</key>
  <array>
    <dict><key>Weekday</key><integer>1</integer><key>Hour</key><integer>${HOUR}</integer><key>Minute</key><integer>${MINUTE}</integer></dict>
    <dict><key>Weekday</key><integer>2</integer><key>Hour</key><integer>${HOUR}</integer><key>Minute</key><integer>${MINUTE}</integer></dict>
    <dict><key>Weekday</key><integer>3</integer><key>Hour</key><integer>${HOUR}</integer><key>Minute</key><integer>${MINUTE}</integer></dict>
    <dict><key>Weekday</key><integer>4</integer><key>Hour</key><integer>${HOUR}</integer><key>Minute</key><integer>${MINUTE}</integer></dict>
    <dict><key>Weekday</key><integer>5</integer><key>Hour</key><integer>${HOUR}</integer><key>Minute</key><integer>${MINUTE}</integer></dict>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>PYTHONUNBUFFERED</key>
    <string>1</string>
  </dict>
  <key>StandardOutPath</key>
  <string>${LOG_DIR}/morning_totp.out.log</string>
  <key>StandardErrorPath</key>
  <string>${LOG_DIR}/morning_totp.err.log</string>
  <key>ProcessType</key>
  <string>Standard</string>
  <key>RunAtLoad</key>
  <false/>
</dict>
</plist>
EOF
}

if [[ "$MODE" == "dry-run" ]]; then
  TMP_PLIST="$(mktemp /tmp/${LABEL}.XXXXXX.plist)"
  trap 'rm -f "$TMP_PLIST"' EXIT
  render_plist > "$TMP_PLIST"
  plutil -lint "$TMP_PLIST"
  cat "$TMP_PLIST"
  exit 0
fi

mkdir -p "$PLIST_DIR" "$LOG_DIR"
render_plist > "$PLIST_PATH"
plutil -lint "$PLIST_PATH"

launchctl bootout "${USER_DOMAIN}/${LABEL}" >/dev/null 2>&1 || \
  launchctl unload -w "$PLIST_PATH" >/dev/null 2>&1 || true

if ! launchctl bootstrap "${USER_DOMAIN}" "$PLIST_PATH" 2>/dev/null; then
  launchctl load -w "$PLIST_PATH"
fi

echo "Installed and loaded LaunchAgent: $PLIST_PATH (Mon-Fri at ${HOUR}:$(printf '%02d' "$MINUTE"))"

if [[ "$SKIP_WAKE" -eq 0 ]]; then
  echo ""
  echo "Current scheduled power events:"
  pmset -g sched || true
  echo ""
  echo "Configuring macOS wake-from-sleep at ${WAKE_TIME} Mon-Fri (requires sudo)..."
  echo "Note: 'pmset repeat' replaces any existing repeating wake time (caffeinate keeps Mac awake past 09:15)."
  sudo pmset repeat wakeorpoweron MTWRF "$WAKE_TIME"
  pmset -g sched
else
  echo ""
  echo "Skipped pmset wake configuration (--no-wake)."
  echo "Current scheduled power events:"
  pmset -g sched || true
  echo "To wake before 09:00 AM (keeping Mac awake via caffeinate for 09:15 Sahi & F&O), run:"
  echo "  sudo pmset repeat wakeorpoweron MTWRF ${WAKE_TIME}"
fi
