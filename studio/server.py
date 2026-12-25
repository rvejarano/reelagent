"""ReelAgent Studio: every listing on one page. The page, the listing videos and a small JSON API.
Runs on this Mac only (127.0.0.1); scripts/studio.sh starts and stops it.

  python3 -I studio/server.py [port]      default 5285

What it reads:  the Listings folder (videos, cost.json), settings.json, custom-looks/.
What it writes: <Listing>/studio.json (status, approved version, planned date), the Review Room's notes
files (review-room/notes/<video>.json, same format, so "apply my notes" in Claude works on notes left
here), and "studio_look" in settings.json. It never changes or deletes a video.

API
  GET  /api/data                         every listing, built fresh
  GET  /api/settings                     name, city, looks, whether the claude command is there
  POST /api/look                         {"look"}: save the studio look in settings.json
  POST /api/state?listing=<name>         {"status"?, "approved"?, "planned"?, "posted"?}  (null clears)
  GET  /api/notes?video=<rel>            notes for a video (rel = path inside Listings)
  POST /api/notes/add?video=<rel>        {"t", "text", "thumb"?}
  POST /api/notes/update?video=<rel>     {"id", "status"? | "text"? | "delete": true}
  POST /api/reviewroom                   start the Review Room (port 5280) if needed
  GET  /api/jobs                         recent Claude jobs (jobs.py runs them one at a time)
  POST /api/jobs                         {"kind": "ask", "prompt", "listing"?} or {"kind": "notes", "listing", "video"}
  POST /api/jobs/cancel                  {"id"}
  GET  /looks.css                        the agent's own looks, as CSS
"""
import contextlib
import fcntl
import http.server
import json
import os
import re
import subprocess
import sys
import threading
import urllib.parse
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)            # run with python3 -I: add only this folder
import build_data  # noqa: E402
import config  # noqa: E402
import jobs  # noqa: E402
import looks  # noqa: E402

NOTES = os.path.join(config.SKILL, "review-room", "notes")
HOSTS = {"localhost", "127.0.0.1", "[::1]"}
NLOCK = threading.Lock()
BOOT_PLACEHOLDER = '{"look":"night","saved":false,"bases":{}}'      # in index.html; replaced on serve


# ---------- notes: the Review Room's files ----------
def notes_file(rel):
    return os.path.join(NOTES, re.sub(r"[^A-Za-z0-9._-]+", "_", rel) + ".json")


def video_path(rel):
    root = config.listings_dir()
    p = os.path.realpath(os.path.join(root, rel))
    if not p.startswith(root + os.sep) or not os.path.isfile(p):
        raise ValueError("no such video")
    return p


@contextlib.contextmanager
def notes_lock():
    """The studio and the Review Room take the same lock file, so neither can save over the other's notes."""
    os.makedirs(NOTES, exist_ok=True)
    with NLOCK, open(os.path.join(NOTES, ".lock"), "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def read_notes(rel):
    try:
        with open(notes_file(rel)) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return []


def write_notes(rel, notes):
    os.makedirs(NOTES, exist_ok=True)
    f = notes_file(rel)
    with open(f + ".tmp", "w") as fh:
        json.dump(sorted(notes, key=lambda n: n["t"]), fh, indent=2)
    os.replace(f + ".tmp", f)


def studio_settings():
    root = config.listings_dir()
    return {**config.who(), **looks.boot(), "custom": looks.custom(), "claude": bool(config.claude_path()), "signed_in": config.claude_signed_in(),
            "skill": config.SKILL, "listings": root, "listings_found": os.path.isdir(root)}


def review_room():
    r = subprocess.run(["bash", os.path.join(config.SKILL, "scripts", "review.sh"), "--no-browser"],
                       capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise ValueError("The Review Room didn't start. Ask Claude to open the review room.")
    return {"url": "http://localhost:5280/"}


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=HERE, **k)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *a):
        pass

    def allowed(self):
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].lower()
        if host not in HOSTS:
            self.send_error(403)
            return False
        origin = self.headers.get("Origin")
        if self.command == "POST" and origin and urllib.parse.urlparse(origin).hostname not in {h.strip("[]") for h in HOSTS}:
            self.send_error(403)
            return False
        return True

    def send_bytes(self, b, kind):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def send_json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2_000_000:
            raise ValueError("too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        if not self.allowed():
            return
        u = urllib.parse.urlparse(self.path)
        path, q = urllib.parse.unquote(u.path), urllib.parse.parse_qs(u.query)
        try:
            if path == "/api/data":
                return self.send_json(build_data.build())
            if path == "/api/settings":
                return self.send_json(studio_settings())
            if path == "/api/notes":
                video_path(q["video"][0])
                return self.send_json(read_notes(q["video"][0]))
            if path == "/api/jobs":
                return self.send_json(jobs.listing_jobs())
            if path == "/api/ping":
                return self.send_json({"ok": True, "app": "reelagent-studio"})
            if path.startswith("/media/"):
                root = config.listings_dir()
                return self.stream(root, os.path.join(root, path[len("/media/"):]))
            if path == "/looks.css":
                return self.send_bytes(looks.css().encode(), "text/css; charset=utf-8")
            if path in ("/", "/index.html"):
                # The saved look goes into the page itself, so it never flashes another look first.
                with open(os.path.join(HERE, "index.html"), encoding="utf-8") as fh:
                    page = fh.read()
                boot = json.dumps(looks.boot(), separators=(",", ":")).replace("<", "\\u003c")
                return self.send_bytes(page.replace(BOOT_PLACEHOLDER, boot, 1).encode(), "text/html; charset=utf-8")
        except (KeyError, ValueError) as e:
            return self.send_json({"error": str(e)}, 400)
        # Only the page itself, its icons and the poster frames; never logs, jobs or code.
        # Each file is resolved to its real path and must sit inside its own folder, so
        # "/posters/../settings.json" can't slip through the way it could with the stock file server.
        if path in ("/app.js", "/manifest.webmanifest"):
            return self.safe_file(HERE, path[1:])
        for d in ("icons", "posters"):
            if path.startswith(f"/{d}/"):
                return self.safe_file(os.path.join(HERE, d), path[len(d) + 2:])
        return self.send_error(404)

    def do_HEAD(self):          # the stock HEAD skipped every check above; nothing here needs it
        self.send_error(405)

    def safe_file(self, root, rel):
        root = os.path.realpath(root)
        p = os.path.realpath(os.path.join(root, rel))
        if not p.startswith(root + os.sep) or not os.path.isfile(p):
            return self.send_error(404)
        with open(p, "rb") as fh:
            return self.send_bytes(fh.read(), self.guess_type(p))

    def do_POST(self):
        if not self.allowed():
            return
        u = urllib.parse.urlparse(self.path)
        path, q = u.path, urllib.parse.parse_qs(u.query)
        try:
            if path == "/api/jobs":
                b = self.body()
                return self.send_json(jobs.add(b.get("kind", "ask"), prompt=b.get("prompt"),
                                               listing=b.get("listing"), video=b.get("video")))
            if path == "/api/jobs/cancel":
                return self.send_json(jobs.cancel(self.body().get("id")))
            if path == "/api/look":
                return self.send_json(looks.choose(str(self.body().get("look", ""))))
            if path == "/api/reviewroom":
                return self.send_json(review_room())
            if path == "/api/state":
                return self.send_json(build_data.write_state(q["listing"][0], self.body()))
            if path in ("/api/notes/add", "/api/notes/update"):
                rel = q["video"][0]
                video_path(rel)
                b = self.body()
                with notes_lock():
                    notes = read_notes(rel)
                    if path.endswith("add"):
                        text = str(b.get("text", "")).strip()
                        if not text:
                            raise ValueError("empty note")
                        n = {"id": uuid.uuid4().hex[:8], "t": float(b.get("t", 0)), "text": text, "status": "open"}
                        if str(b.get("thumb", "")).startswith("data:image/jpeg;base64,"):
                            n["thumb"] = b["thumb"]
                        notes.append(n)
                    else:
                        hit = [n for n in notes if n["id"] == b.get("id")]
                        if not hit:
                            raise ValueError("no such note")
                        if b.get("delete"):
                            notes.remove(hit[0])
                        for k in ("status", "text"):
                            if k in b:
                                hit[0][k] = b[k]
                    write_notes(rel, notes)
                return self.send_json(notes)
        except (KeyError, ValueError, TypeError, OSError, subprocess.SubprocessError) as e:
            return self.send_json({"error": str(e)}, 400)
        self.send_error(404)

    def stream(self, root, full):
        """Serve a video under `root` with byte ranges, so the player can seek."""
        full = os.path.realpath(full)
        if not full.startswith(os.path.realpath(root) + os.sep) or not os.path.isfile(full):
            return self.send_error(404)
        size = os.path.getsize(full)
        start, end = 0, size - 1
        rng = self.headers.get("Range", "")
        if rng.startswith("bytes="):
            a, _, b = rng[6:].split(",")[0].partition("-")
            if a:
                start, end = int(a), int(b) if b else size - 1
            else:
                start = max(0, size - int(b))
            end = min(end, size - 1)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", "video/quicktime" if full.lower().endswith(".mov") else "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        with open(full, "rb") as fh:
            fh.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = fh.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 5285
    # Claim the port first: a second copy fails here, before it can touch the job files the first one owns.
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    jobs.start()
    print(f"ReelAgent Studio on http://127.0.0.1:{port}")
    srv.serve_forever()
