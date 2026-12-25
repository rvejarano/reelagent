#!/bin/bash
# Open the Review Room: start its local server if it isn't running, then open the page in the browser.
#   bash scripts/review.sh            -> http://localhost:5280, videos from ~/Movies/Listings
#   bash scripts/review.sh --no-browser -> start the server only; Claude opens the page in its own
#                                         browser pane (the Claude app's built-in browser)
#   bash scripts/review.sh stop       -> stop the server
# The server keeps running after this script (and after the Claude session) ends; it only listens
# on this Mac and only serves files inside the Listings folder. Log: /tmp/rv-studio-review-room.log
set -e
SKILL="$(cd "$(dirname "$0")/.." && pwd)"
PORT=5280
# Listings folder: "listings" in settings.json, else $RV_STUDIO_LISTINGS, else ~/Movies/Listings
# (the same rule as the studio, so both pages show the same folder).
LISTINGS="$(python3 -I -c 'import json,os,sys
try: s=json.load(open(sys.argv[1]))
except Exception: s={}
p=(s.get("listings") if isinstance(s,dict) else None) or os.environ.get("RV_STUDIO_LISTINGS") or "~/Movies/Listings"
print(os.path.expanduser(str(p)))' "$SKILL/settings.json")"
URL="http://localhost:$PORT"
PY=$(command -v python3)

running() { curl -s -m 2 "$URL/api/ping" 2>/dev/null | grep -q '"ok"'; }

if [ "$1" = "stop" ]; then
  pkill -f "review-room/server.py $PORT" 2>/dev/null && echo "Review Room stopped." || echo "Review Room wasn't running."
  exit 0
fi
if ! running; then
  # a subshell + nohup detaches it from this shell, so it survives the end of the Claude session
  (cd "$SKILL" && nohup "$PY" -I review-room/server.py "$PORT" "$LISTINGS" > /tmp/rv-studio-review-room.log 2>&1 &)
  for _ in 1 2 3 4 5 6 7 8 9 10; do running && break; sleep 0.5; done
  running || { echo "The Review Room didn't start. Log:"; tail -5 /tmp/rv-studio-review-room.log; exit 1; }
fi
if [ "$1" = "--no-browser" ]; then
  echo "Review Room is running at $URL (videos from $LISTINGS)."
else
  open "$URL" 2>/dev/null || true
  echo "Review Room is open at $URL (videos from $LISTINGS)."
fi
