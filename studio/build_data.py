"""Reads the Listings folder for the studio: one record per listing, built fresh on every request.

  python3 -I studio/build_data.py      also writes data.json (handy for a quick look; the server doesn't need it)

Each listing's studio state lives in <Listing>/studio.json, written only by the studio:
  {"status": "editing" | "review" | "approved" | "posted",
   "approved": "<video file name>", "planned": "2026-12-18T18:30", "posted": "2026-12-20", "updated": "..."}
Without studio.json the status is guessed from the files: edit.json or EDITS but no FINAL -> editing,
any finished video -> review. Costs come from cost.json (RV Studio's cost log). Videos are only read.
"""
import datetime as dt
import json
import os
import re
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import config  # noqa: E402

POSTERS = os.path.join(HERE, "posters")
# Folders RV Studio keeps inside Listings that aren't listings.
SKIP = {"Previews", "Photos", "node_modules"}
STATUSES = ("editing", "review", "approved", "posted")
# Camera originals (iPhone, DJI, Canon, Sony, GoPro) are footage, not versions of the video.
RAW = re.compile(r"^(IMG|DJI|MVI|PXL|GOPR|GX|DSC|C\d{4}|VID)[_-]?\d", re.I)
LOCK = threading.Lock()


def videos(folder):
    """Finished videos in the folder, newest first (camera originals left out)."""
    out = []
    for f in os.listdir(folder):
        if f.lower().endswith((".mp4", ".mov", ".m4v")) and not f.startswith(".") and not RAW.match(f):
            out.append((os.path.getmtime(os.path.join(folder, f)), f))
    return sorted(out, reverse=True)


def poster(folder, name, video):
    """A small frame 1.5 s in, cached in posters/ and remade when the video is newer."""
    os.makedirs(POSTERS, exist_ok=True)
    dst = os.path.join(POSTERS, f"{name}--{video}".replace("/", "-") + ".jpg")
    src = os.path.join(folder, video)
    if not os.path.exists(dst) or os.path.getmtime(dst) < os.path.getmtime(src):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "1.5", "-i", src, "-frames:v", "1",
                        "-vf", "scale=360:-2", "-q:v", "4", dst], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "posters/" + os.path.basename(dst) if os.path.exists(dst) else None


def read_state(folder):
    try:
        with open(os.path.join(folder, "studio.json")) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def write_state(name, change):
    """Merge `change` into <Listing>/studio.json. A None value removes that key."""
    folder = listing_dir(name)
    with LOCK:
        st = read_state(folder)
        for k, v in change.items():
            if k not in ("status", "approved", "planned", "posted"):
                raise ValueError(f"unknown field {k}")
            if k == "status" and v not in STATUSES:
                raise ValueError(f"unknown status {v}")
            if k == "approved" and v is not None and not os.path.isfile(os.path.join(folder, v)):
                raise ValueError("no such video in this listing")
            if v is None:
                st.pop(k, None)
            else:
                st[k] = v
        if change.get("status") == "posted" and "posted" not in st:
            st["posted"] = dt.date.today().isoformat()
        st["updated"] = dt.datetime.now().isoformat(timespec="seconds")
        tmp = os.path.join(folder, ".studio.json.tmp")
        with open(tmp, "w") as fh:
            json.dump(st, fh, indent=1)
        os.replace(tmp, os.path.join(folder, "studio.json"))
    return st


def listing_dir(name):
    root = config.listings_dir()
    folder = os.path.realpath(os.path.join(root, name))
    if os.path.dirname(folder) != root or not os.path.isdir(folder):
        raise ValueError("no such listing")
    return folder


def listing(name):
    folder = os.path.join(config.listings_dir(), name)
    vids = videos(folder)
    names = [f for _, f in vids]
    finals = [f for f in names if "FINAL" in f]
    edits = [f for f in names if "EDITS" in f]
    state = read_state(folder)
    if state.get("status") in STATUSES:
        status = state["status"]
    elif (edits or os.path.exists(os.path.join(folder, "edit.json"))) and not finals:
        status = "editing"
    elif names:
        status = "review"
    else:
        status = "footage"
    approved = state.get("approved") if state.get("approved") in names else None
    main = approved or (finals or edits or names or [None])[0]
    # The newest file can be unreadable (an upload copy still being written): fall back to older ones.
    pic = None
    for cand in ([main] if main else []) + [f for f in names if f != main]:
        pic = poster(folder, name, cand)
        if pic:
            if cand != main and not approved:
                main = cand
            break
    cost = None
    try:
        with open(os.path.join(folder, "cost.json")) as fh:
            c = json.load(fh)
        cost = {"usd": c.get("claude_usd"), "minutes": c.get("working_minutes"), "asks": c.get("your_requests")}
    except (OSError, ValueError):
        pass
    changed = max([t for t, _ in vids] or [os.path.getmtime(folder)])
    return {
        "name": name, "status": status, "guessed": "status" not in state,
        "main": main, "approved": approved, "planned": state.get("planned"), "posted": state.get("posted"),
        "videos": names, "versions": len(finals) or len(edits) or len(names),
        "poster": pic, "cost": cost,
        "changed": dt.datetime.fromtimestamp(changed).isoformat(timespec="minutes"),
    }


def build():
    rows = []
    root = config.listings_dir()
    names = sorted(os.listdir(root)) if os.path.isdir(root) else []
    for name in names:
        folder = os.path.join(root, name)
        if os.path.isdir(folder) and not name.startswith((".", "_")) and name not in SKIP:
            rows.append(listing(name))
    rows.sort(key=lambda r: r["changed"], reverse=True)
    return {"built": dt.datetime.now().isoformat(timespec="seconds"), "listings": rows}


if __name__ == "__main__":
    d = build()
    with open(os.path.join(HERE, "data.json"), "w") as fh:
        json.dump(d, fh, indent=1)
    print(f"{len(d['listings'])} listings -> data.json")
