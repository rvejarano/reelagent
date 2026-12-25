"""Review Room: a local, Frame.io-style viewer for the agent's finished Reels.

Run:  python3 review-room/server.py [port] [listings folder]     (defaults: 5280, ~/Movies/Listings)
then open http://localhost:<port>.  scripts/review.sh does both.

- Lists every finished edit in the Listings folder ("<title> - FINAL.mp4", "<title> - FINAL (vivid).mp4",
  "<title> v2.mp4", ...), newest first, grouped by listing. Raw clips are never listed.
- Streams them with HTTP Range so the player can scrub frame by frame.
- Notes pinned to a timecode live in review-room/notes/<video path>.json, one list per video:
  {"id", "t" (seconds), "text", "status": "open"|"resolved", "thumb": data-URL, "created", "reply"}.
  Claude reads the open ones, makes the fix, re-renders, and marks them resolved with a short reply;
  the page shows replies within 3 seconds.
- Transcripts are made on request with the skill's whisper model and cached in review-room/transcripts/.
- Shots tab (a listing's current "<title> - FINAL.mp4"): swap a shot for another take of the room, trim,
  reorder, add or remove shots, then Rebuild renders "<title> v2" with scripts/build.py. Unrendered
  changes are kept in review-room/drafts/ until Rebuild or Reset.
Only answers requests from this Mac (127.0.0.1) and only for files inside the Listings folder.
"""
import contextlib, copy, fcntl, json, mimetypes, os, re, shutil, subprocess, sys, threading, time, uuid
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
ROOT = os.path.abspath(os.path.expanduser(sys.argv[2] if len(sys.argv) > 2 else "~/Movies/Listings"))
NOTES = os.path.join(HERE, "notes")
TRANSCRIPTS = os.path.join(HERE, "transcripts")
DRAFTS = os.path.join(HERE, "drafts")                 # unrendered Shots-tab changes, one file per video
SKIP = {"_work", "Previews", "Phone Shots", "Drone Clips", "Photos", "Carousel", "Stories", "node_modules", ".git"}
EXTS = (".mp4", ".mov", ".m4v")
# Only finished edits are reviewed: "<title> - FINAL.mp4", "<title> - FINAL (vivid).mp4", "<title> v2.mp4".
# The agent's raw iPhone clips sit in the same folder and must never show up here.
FINISHED = re.compile(r"( - FINAL| v\d+)( \([^)]*\))?\.(mp4|mov|m4v)$", re.I)
WHISPER_MODELS = [os.path.join(SKILL, "assets", "models", "ggml-small.bin")]
LOCK = threading.Lock()                               # page posts and Claude's edits can land at the same moment
TLOCK = threading.Lock()                              # one whisper run at a time
HOSTS = ("localhost", "127.0.0.1", "[::1]")

def safe(rel):
    """Absolute path for a Listings-relative path, refusing anything outside the Listings folder."""
    p = os.path.realpath(os.path.join(ROOT, rel))
    if not p.startswith(os.path.realpath(ROOT) + os.sep):
        raise ValueError("outside the Listings folder")
    return p

def store(folder, rel, ext):
    return os.path.join(folder, re.sub(r"[^A-Za-z0-9._-]+", "_", rel) + ext)

def videos():
    out = []
    for d, dirs, files in os.walk(ROOT):
        dirs[:] = [x for x in dirs if x not in SKIP and not x.startswith(".")]
        for f in files:
            if FINISHED.search(f) and f.lower().endswith(EXTS) and not f.startswith("."):
                p = os.path.join(d, f)
                rel = os.path.relpath(p, ROOT)
                notes = read_notes(rel)
                out.append({"path": rel, "name": f, "folder": os.path.dirname(rel) or ".",
                            "mtime": os.path.getmtime(p), "size": os.path.getsize(p),
                            "open": sum(n["status"] == "open" for n in notes)})
    return sorted(out, key=lambda v: -v["mtime"])

@contextlib.contextmanager
def file_lock():
    """The same lock file the Studio takes, so the two can't save over each other's notes."""
    os.makedirs(NOTES, exist_ok=True)
    with open(os.path.join(NOTES, ".lock"), "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)

def read_notes(rel):
    f = store(NOTES, rel, ".json")
    try:
        return json.load(open(f))
    except FileNotFoundError:
        return []

def write_notes(rel, notes):
    """Atomic: write a temp file and swap it in, so a reader never sees half a file."""
    os.makedirs(NOTES, exist_ok=True)
    f = store(NOTES, rel, ".json")
    json.dump(sorted(notes, key=lambda n: n["t"]), open(f + ".tmp", "w"), indent=2)
    os.replace(f + ".tmp", f)

def probe(rel):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=r_frame_rate,width,height:format=duration", "-of", "json", safe(rel)],
                       capture_output=True, text=True)
    j = json.loads(r.stdout or "{}")
    s = (j.get("streams") or [{}])[0]
    num, _, den = s.get("r_frame_rate", "30/1").partition("/")
    try:
        fps = round(float(num) / float(den or 1), 3)
    except (ValueError, ZeroDivisionError):           # a file still being rendered can report 0/0
        fps = 30.0
    return {"fps": fps or 30.0, "width": s.get("width"), "height": s.get("height"),
            "duration": float(j.get("format", {}).get("duration") or 0)}

def transcript(rel):
    cache = store(TRANSCRIPTS, rel, ".json")
    with TLOCK:
        if os.path.exists(cache) and os.path.getmtime(cache) >= os.path.getmtime(safe(rel)):
            return json.load(open(cache))
        model = next((m for m in WHISPER_MODELS if os.path.exists(m)), None)
        if not model:
            return {"error": "The speech model isn't installed yet (run scripts/setup.sh)."}
        os.makedirs(TRANSCRIPTS, exist_ok=True)
        base = cache[:-5] + ".raw"
        wav = base + ".wav"
        a = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", safe(rel), "-ar", "16000", "-ac", "1", wav],
                           capture_output=True, text=True)
        if a.returncode:
            return {"error": "This video has no audio track to transcribe."}
        r = subprocess.run(["whisper-cli", "-m", model, "-f", wav, "-np", "-oj", "-of", base, "-l", "auto"],
                           capture_output=True, text=True)
        os.remove(wav)
        try:
            raw = json.load(open(base + ".json"))
            os.remove(base + ".json")
        except (OSError, ValueError):
            return {"error": "Transcription failed: " + r.stderr[-300:]}
        segs = [{"t": s["offsets"]["from"] / 1000, "end": s["offsets"]["to"] / 1000, "text": s["text"].strip()}
                for s in raw.get("transcription", []) if s["text"].strip() and s["text"].strip() != "[BLANK_AUDIO]"]
        json.dump({"segments": segs}, open(cache, "w"), indent=1)
        return {"segments": segs}

# ---------- Shots tab: the listing's edit.json, its raw clips, and rebuilds ----------
# Only for a video that is the current render of its folder's edit.json ("<title> - FINAL.mp4").
# Rooms come from <Listing>/rooms.json ({"IMG_3661": "Front"}), written by Claude when it sorts the
# clips; without it every unused clip is offered. Rebuild runs this skill's own scripts/build.py.
CLIP_EXTS = (".mov", ".mp4", ".m4v")
TRIM_START, TRIM_DUR = 0.3, 1.2                       # build.py's house trim
FF = threading.Semaphore(4)                           # proxy/thumbnail ffmpeg runs at once
BUILDS = {}                                           # listing folder -> {"state", "video", "error"}

def stem(name):
    base, ext = os.path.splitext(name or "")
    return base if ext.lower() in CLIP_EXTS else (name or "")

def project_of(rel):
    """Folder (Listings-relative) and parsed edit.json for a video, or (folder, None)."""
    folder = os.path.dirname(rel)
    try:
        return folder, json.load(open(os.path.join(safe(folder), "edit.json")))
    except (OSError, ValueError):
        return folder, None

def phone_dir(folder, cfg):
    return os.path.join(safe(folder), (cfg or {}).get("phone_dir", "Phone Shots"))

def is_drone(folder, cfg, clip):
    d = os.path.join(safe(folder), (cfg or {}).get("drone_dir", "Drone Clips"))
    return os.path.isdir(d) and any(stem(f) == stem(clip) for f in os.listdir(d))

def clip_file(folder, cfg, name):
    """Raw phone clip path for a clip name ("IMG_3661" or "IMG_3661.MOV"); names never contain a path."""
    if not re.fullmatch(r"[^/\\]+", name) or name.startswith("."):
        raise ValueError("bad clip name")
    d = phone_dir(folder, cfg)
    for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if stem(f) == stem(name) and f.lower().endswith(CLIP_EXTS):
            return os.path.join(d, f)
    raise ValueError("no such clip")

def clip_list(folder, cfg):
    """Every raw phone clip with its length and room label (rooms.json: {"IMG_3661": "Front"})."""
    d = phone_dir(folder, cfg)
    cache_f = os.path.join(safe(folder), "_work", "review", "clips.json")
    try:
        cache = json.load(open(cache_f))
    except (OSError, ValueError):
        cache = {}
    try:
        rooms = {stem(k): v for k, v in json.load(open(os.path.join(safe(folder), "rooms.json"))).items()}
    except (OSError, ValueError, AttributeError):
        rooms = {}
    out, dirty = [], False
    for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if not f.lower().endswith(CLIP_EXTS) or f.startswith("."):
            continue
        name, m = stem(f), os.path.getmtime(os.path.join(d, f))
        c = cache.get(name)
        if not c or c.get("m") != m:
            r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                os.path.join(d, f)], capture_output=True, text=True)
            try:
                c = {"m": m, "dur": round(float(r.stdout.strip()), 3)}
            except ValueError:
                continue
            cache[name] = c
            dirty = True
        out.append({"name": name, "dur": c["dur"], "room": rooms.get(name)})
    if dirty:
        os.makedirs(os.path.dirname(cache_f), exist_ok=True)
        json.dump(cache, open(cache_f, "w"))
    return out

def fixed(s):
    """Shots the page can't change: speed ramps and talking shots (voice, talk-over, captions)."""
    return "ramp" in s or bool(s.get("audio") or s.get("over") or s.get("words"))

def seg_dur(s):
    if "ramp" in s:
        return round(sum(s["ramp"][2:5]), 3)
    return round(float(s.get("dur", TRIM_DUR)) / float(s.get("speed", 1)), 3)   # a 0.9x shot runs longer on screen

def edit_info(rel):
    """The edit behind a video as a flat list of segments, if this video is the current render of it."""
    folder, cfg = project_of(rel)
    b = BUILDS.get(folder) or {}
    build = {k: b.get(k) for k in ("state", "video", "error")} if b else None
    if not cfg or not cfg.get("shots") or os.path.basename(rel) != f'{cfg.get("title")} - FINAL.mp4':
        return {"edit": None, "older": bool(cfg), "build": build}      # an older version: view and notes only
    segs = []
    def add(lst, i, s):
        segs.append({"id": f"{lst}:{i}", "list": lst, "clip": stem(s.get("clip")),
                     "start": s.get("start", TRIM_START), "dur": seg_dur(s), "ramp": fixed(s),
                     "phone": not is_drone(folder, cfg, s.get("clip")),
                     "text": bool(s.get("tags") or s.get("ground_text") or s.get("cta") or s.get("banner"))})
    o = cfg.get("opener")
    if o:
        segs.append({"id": "opener", "list": "opener", "clip": o.get("clip"), "start": 0, "phone": False,
                     "dur": round(o.get("hold", 0) + o.get("ramp", 0) + o.get("land", 0), 3), "ramp": True, "text": False})
    for i, s in enumerate(cfg.get("shots", [])):
        add("shots", i, s)
    if cfg.get("closing"):
        add("closing", 0, cfg["closing"])
    d = read_draft(rel)
    if d and d.get("title") != cfg.get("title"):
        d = None                                              # saved against an edit that has changed since
    return {"edit": {"title": cfg.get("title"), "segments": segs}, "clips": clip_list(folder, cfg), "build": build,
            "draft": d and d.get("segments"), "draft_saved": d and d.get("saved")}

def proxy(folder, cfg, name):
    """Small H.264 copy of a raw clip for the browser (raw clips are 4K, some HEVC HDR)."""
    src = clip_file(folder, cfg, name)
    out = os.path.join(safe(folder), "_work", "review", "proxy", stem(name).replace(" ", "_") + ".mp4")
    if not os.path.exists(out) or os.path.getmtime(out) < os.path.getmtime(src):
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with FF:
            if not os.path.exists(out) or os.path.getmtime(out) < os.path.getmtime(src):
                tmp = out + f".{uuid.uuid4().hex[:6]}.tmp.mp4"
                r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-an", "-vf", "scale=-2:640,format=yuv420p",
                                    "-c:v", "libx264", "-crf", "27", "-preset", "veryfast", "-g", "15",
                                    "-movflags", "+faststart", tmp], capture_output=True, text=True)
                if r.returncode:
                    raise ValueError("could not read clip: " + r.stderr[-200:])
                os.replace(tmp, out)
    return out

def clip_thumb(folder, cfg, name, t):
    out = os.path.join(safe(folder), "_work", "review", "thumb", f'{stem(name).replace(" ", "_")}_{t:.1f}.jpg')
    if not os.path.exists(out):
        src = proxy(folder, cfg, name)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with FF:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", src, "-frames:v", "1",
                            "-vf", "scale=180:-2", "-q:v", "4", out], capture_output=True)
        if not os.path.exists(out):
            raise ValueError("no frame at that time")
    return out

def apply_edit(folder, cfg, segments):
    """New edit.json content from the page's segment list: reorder / swap / trim / add / remove shots.
    A shot that keeps its clip keeps its tags; a swapped shot loses tags and ground text (they were
    placed on the old picture). Ramps, talking shots and the drone opener are never changed here."""
    lens = {c["name"]: c["dur"] for c in clip_list(folder, cfg)}
    new = copy.deepcopy(cfg)
    def fit(clip, start, dur):
        L = lens.get(stem(clip))
        if L is None:
            raise ValueError(f"no such clip: {clip}")
        dur = max(0.4, min(float(dur), L - 0.05))
        start = max(0.0, min(float(start), L - dur - 0.02))
        return round(start, 2), round(dur, 2)
    def one(seg, lst):
        src = None
        if seg.get("id"):
            l, _, i = seg["id"].partition(":")
            if l != lst:
                raise ValueError("shots can only move within the main run")
            src = (cfg[l] if l != "closing" else [cfg["closing"]])[int(i)]
        if src is not None and stem(src.get("clip")) == stem(seg["clip"]):
            s = copy.deepcopy(src)
            if not fixed(s) and not is_drone(folder, cfg, s["clip"]):
                sp = float(s.get("speed", 1))                 # the page works in on-screen seconds
                s["start"], s["dur"] = fit(s["clip"], seg["start"], float(seg["dur"]) * sp)
            return s
        if src is not None and (fixed(src) or is_drone(folder, cfg, src.get("clip"))):
            raise ValueError("that shot can't be swapped here")
        s = copy.deepcopy(src) if (src is not None and lst == "closing") else {}
        for k in ("tags", "ground_text", "speed"):           # a different take starts at normal speed
            s.pop(k, None)
        s["clip"] = stem(seg["clip"])
        s["start"], s["dur"] = fit(seg["clip"], seg["start"], seg["dur"])
        return s
    by = {}
    for seg in segments:
        by.setdefault(seg["list"], []).append(seg)
    new["shots"] = [one(s, "shots") for s in by.get("shots", [])]
    if not new["shots"]:
        raise ValueError("an edit needs at least one shot")
    if cfg.get("closing") and by.get("closing"):
        new["closing"] = one(by["closing"][0], "closing")
    return new

def read_draft(rel):
    try:
        return json.load(open(store(DRAFTS, rel, ".json")))
    except (OSError, ValueError):
        return None

def write_draft(rel, d):
    f = store(DRAFTS, rel, ".json")
    if d is None:
        try:
            os.remove(f)
        except FileNotFoundError:
            pass
        return
    os.makedirs(DRAFTS, exist_ok=True)
    json.dump(d, open(f + ".tmp", "w"))
    os.replace(f + ".tmp", f)

def start_build(rel, segments):
    """Save the changed edit as the next version (<title> v2) and render it in the background."""
    folder, cfg = project_of(rel)
    if not cfg:
        raise ValueError("this video has no edit.json")
    if (BUILDS.get(folder) or {}).get("state") == "running":
        raise ValueError("a rebuild is already running")
    py = os.path.join(SKILL, ".venv", "bin", "python")
    if not os.path.exists(py):
        raise ValueError("RV Studio isn't set up yet (run scripts/setup.sh)")
    new = apply_edit(folder, cfg, segments)
    m = re.match(r"(.*?)(?: v(\d+))?$", cfg["title"])
    n = int(m.group(2) or 1)
    base = safe(folder)
    while os.path.exists(os.path.join(base, f"{m.group(1)} v{n + 1} - FINAL.mp4")):
        n += 1
    new["title"] = f"{m.group(1)} v{n + 1}"
    ej, snap = os.path.join(base, "edit.json"), os.path.join(base, f"edit.v{int(m.group(2) or 1)}.json")
    if not os.path.exists(snap):
        shutil.copy2(ej, snap)                                # the edit behind the version they reviewed
    old = open(ej).read()
    json.dump(new, open(ej + ".tmp", "w"), indent=1)
    os.replace(ej + ".tmp", ej)
    video = os.path.join(folder, new["title"] + " - FINAL.mp4")
    BUILDS[folder] = {"state": "running", "video": video, "error": None}
    def work():
        r = subprocess.run([py, "-I", os.path.join(SKILL, "scripts", "build.py"), base],
                           capture_output=True, text=True)
        if r.returncode or not os.path.exists(safe(video)):
            open(ej, "w").write(old)                          # put the edit back so the page still matches a real video
            BUILDS[folder] = {"state": "error", "video": None, "error": (r.stderr or r.stdout)[-400:]}
        else:
            BUILDS[folder] = {"state": "done", "video": video, "error": None}
            write_draft(rel, None)                            # the changes are in the new version now
    threading.Thread(target=work, daemon=True).start()
    return {"state": "running", "video": video}

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def local(self):
        """Only answer requests addressed to this machine by name (blocks DNS-rebinding pages)."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        if host in HOSTS:
            return True
        self.send_json({"error": "forbidden"}, 403)
        return False

    def do_GET(self):
        if not self.local():
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path in ("/", "/index.html"):
                b = open(os.path.join(HERE, "index.html"), "rb").read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
            elif u.path == "/api/videos":
                self.send_json(videos())
            elif u.path == "/api/info":
                self.send_json(probe(q["video"]))
            elif u.path == "/api/notes":
                self.send_json(read_notes(q["video"]))
            elif u.path == "/api/transcript":
                self.send_json(transcript(q["video"]))
            elif u.path == "/media":
                self.media(safe(q["video"]))
            elif u.path == "/api/edit":
                self.send_json(edit_info(q["video"]))
            elif u.path == "/clip":                            # raw-clip proxy for the Shots tab
                folder, cfg = project_of(q["video"])
                self.media(proxy(folder, cfg, q["clip"]))
            elif u.path == "/clipthumb":
                folder, cfg = project_of(q["video"])
                self.media(clip_thumb(folder, cfg, q["clip"], float(q.get("t", 0))), cache=True)
            elif u.path == "/api/ping":
                self.send_json({"ok": True, "root": ROOT})
            else:
                self.send_json({"error": "not found"}, 404)
        except (KeyError, ValueError, IndexError, TypeError) as e:
            self.send_json({"error": str(e)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def media(self, p, cache=False):
        size = os.path.getsize(p)
        start, end = 0, size - 1
        m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", ""))
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:                                          # suffix range: last N bytes
                start = max(0, size - int(m.group(2)))
            end = min(end, size - 1)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        else:
            m = None
        self.send_response(206 if m else 200)
        self.send_header("Content-Type", mimetypes.guess_type(p)[0] or "video/mp4")
        self.send_header("Cache-Control", "max-age=3600" if cache else "no-cache")   # a re-render under the same name must not show stale
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if m:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with open(p, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(1 << 20, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def do_POST(self):
        if not self.local():
            return
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self.send_json({"error": "expected JSON"}, 415)   # forces a CORS preflight for other sites
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            rel = q["video"]
            safe(rel)
            b = self.body()
            with LOCK, file_lock():
                if u.path == "/api/edit/rebuild":
                    return self.send_json(start_build(rel, b["segments"]))
                if u.path == "/api/edit/draft":               # {segments, title} saves, {clear: true} drops
                    if b.get("clear"):
                        write_draft(rel, None)
                    else:
                        if not isinstance(b.get("segments"), list):
                            raise ValueError("segments missing")
                        write_draft(rel, {"title": b.get("title"), "segments": b["segments"],
                                          "saved": time.strftime("%H:%M")})
                    return self.send_json({"ok": True})
                return self.change(u.path, rel, b)
        except (KeyError, ValueError, StopIteration, IndexError, TypeError) as e:
            self.send_json({"error": str(e)}, 400)

    def change(self, path, rel, b):
        notes = read_notes(rel)
        if path == "/api/notes":                           # add
            if not str(b.get("text", "")).strip():
                return self.send_json({"error": "empty note"}, 400)
            notes.append({"id": uuid.uuid4().hex[:8], "t": float(b["t"]), "text": b["text"].strip(),
                          "status": "open", "thumb": b.get("thumb"), "created": time.strftime("%Y-%m-%d %H:%M")})
        elif path == "/api/notes/update":                  # status / text / reply / delete
            n = next(x for x in notes if x["id"] == b["id"])
            if b.get("delete"):
                notes.remove(n)
            for k in ("status", "text", "reply"):
                if k in b:
                    n[k] = b[k]
        else:
            return self.send_json({"error": "not found"}, 404)
        write_notes(rel, notes)
        self.send_json(read_notes(rel))

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 5280
    if not os.path.isdir(ROOT):
        sys.exit(f"Listings folder not found: {ROOT}")
    print(f"Review Room: http://localhost:{port}  (videos from {ROOT})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
