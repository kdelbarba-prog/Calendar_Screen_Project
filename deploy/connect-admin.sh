#!/usr/bin/env bash
# Open the calendar admin page from a Mac or Linux computer.
#
#   deploy/connect-admin.sh user@pi-address [minutes]
#
# It starts a timed admin session on the Pi, sets up the SSH tunnel and opens your
# browser. Close this terminal (or press Ctrl+C) to stop; the session also stops on
# its own after the time limit. Optional environment variables:
#   CALENDAR_PI_HOST   default for the first argument
#   CALENDAR_ADMIN_PORT  local and remote port (default 8081)
#   CALENDAR_APP_DIR     install folder on the Pi (default /opt/calendar-screen)
#   CALENDAR_RUN_AS      account that owns the app files (default wallcalendar)
set -euo pipefail

HOST="${1:-${CALENDAR_PI_HOST:-}}"
MINUTES="${2:-30}"
PORT="${CALENDAR_ADMIN_PORT:-8081}"
APP_DIR="${CALENDAR_APP_DIR:-/opt/calendar-screen}"
RUN_AS="${CALENDAR_RUN_AS:-wallcalendar}"

if [[ -z "$HOST" ]]; then
  echo "Usage: $0 user@pi-address [minutes]" >&2
  exit 2
fi
if ! [[ "$MINUTES" =~ ^[0-9]+$ && "$PORT" =~ ^[0-9]+$ ]]; then
  echo "minutes and port must be numbers." >&2
  exit 2
fi

# Files must be written by the account that runs the dashboard.
SUDO="sudo -n -u $RUN_AS"
[[ "$HOST" == "$RUN_AS@"* ]] && SUDO=""
REMOTE="cd '$APP_DIR' && $SUDO .venv/bin/python -m dashboard admin --minutes $MINUTES --port $PORT --exit-on-stdin-eof"

# On Linux "open" can be an unrelated command (openvt), so choose by operating system.
if [[ "$(uname -s)" == "Darwin" ]]; then OPENER=open
elif command -v xdg-open >/dev/null 2>&1; then OPENER=xdg-open
else OPENER=""; fi

ssh -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 \
    -L "${PORT}:127.0.0.1:${PORT}" "$HOST" "$REMOTE" |
while IFS= read -r line; do
  if [[ "$line" == ADMIN_URL=* ]]; then
    url="${line#ADMIN_URL=}"
    if [[ -n "$OPENER" ]]; then
      echo "Opening the admin page in your browser. Press Ctrl+C here to stop."
      "$OPENER" "$url" >/dev/null 2>&1 || echo "Could not open a browser; open this link yourself: $url"
    else
      echo "Open this link in your browser: $url"
    fi
  else
    printf '%s\n' "$line"
  fi
done
