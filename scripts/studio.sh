#!/bin/bash
# ReelAgent Studio: every listing on one page (status, versions, notes, calendar, costs, the ask box).
#   bash scripts/studio.sh               start it if it isn't running, then open http://localhost:5285
#   bash scripts/studio.sh --no-browser  start it only (Claude opens the page in its own browser pane)
#   bash scripts/studio.sh restart       restart it (after an update)
#   bash scripts/studio.sh stop          stop it
#   bash scripts/studio.sh always-on     keep it running: starts at login, restarts if it stops
#   bash scripts/studio.sh always-on off back to starting it only when asked
# It only listens on this Mac. Log: /tmp/reelagent-studio.log (or studio/server.log when always on).
set -e
SKILL="$(cd "$(dirname "$0")/.." && pwd)"
PORT=5285
URL="http://localhost:$PORT"
LABEL=com.reelagent.app
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PY="$(command -v python3)"

running() { curl -s -m 2 "$URL/api/ping" 2>/dev/null | grep -q '"reelagent-studio"'; }
start() {
  if running; then return 0; fi
  # a subshell + nohup detaches it from this shell, so it keeps running after the Claude session ends
  (cd "$SKILL" && PATH="$HOME/.local/bin:$PATH" nohup "$PY" -I studio/server.py "$PORT" > /tmp/reelagent-studio.log 2>&1 &)
  for _ in $(seq 1 20); do running && return 0; sleep 0.5; done
  echo "The studio didn't start. Log:"; tail -5 /tmp/reelagent-studio.log; exit 1
}

case "$1" in
  stop)
    if [ -f "$PLIST" ]; then
      echo "The studio is set to always on. To stop it for good: bash scripts/studio.sh always-on off"
      exit 0
    fi
    pkill -f "studio/server.py $PORT" 2>/dev/null && echo "Studio stopped." || echo "The studio wasn't running."
    exit 0 ;;
  restart)
    if [ -f "$PLIST" ]; then
      launchctl kickstart -k "gui/$(id -u)/$LABEL"
    else
      pkill -f "studio/server.py $PORT" 2>/dev/null || true
      sleep 1
      start
    fi
    for _ in $(seq 1 20); do running && break; sleep 0.5; done
    echo "Studio restarted: $URL"
    exit 0 ;;
  always-on)
    launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
    if [ "$2" = off ]; then
      rm -f "$PLIST"
      echo "The studio no longer runs all the time. Say \"open my studio\" in Claude to start it."
      exit 0
    fi
    pkill -f "studio/server.py $PORT" 2>/dev/null || true
    mkdir -p "$HOME/Library/LaunchAgents"
    cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>-I</string><string>$SKILL/studio/server.py</string><string>$PORT</string>
  </array>
  <key>WorkingDirectory</key><string>$SKILL</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>$SKILL/studio/server.log</string>
  <key>StandardErrorPath</key><string>$SKILL/studio/server.log</string>
</dict></plist>
PL
    launchctl bootstrap "gui/$(id -u)" "$PLIST"
    for _ in $(seq 1 20); do running && break; sleep 0.5; done
    running && echo "The studio is now always on: $URL" || { echo "The studio didn't start. Log:"; tail -5 "$SKILL/studio/server.log"; exit 1; }
    exit 0 ;;
esac

start
if [ "$1" = "--no-browser" ]; then
  echo "The studio is running at $URL"
else
  open "$URL" 2>/dev/null || true
  echo "The studio is open at $URL"
fi
