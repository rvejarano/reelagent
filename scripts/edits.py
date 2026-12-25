"""Finish a ReelAgent Reel in Instagram's Edits app for Mac: song + hook text, then export.

Edits (Mac) has a local automation server: Edits > Settings > Automation. This script talks to it.

  python3 scripts/edits.py connect "<the line copied from Settings > Automation>"
  python3 scripts/edits.py check
  python3 scripts/edits.py songs --saved | --trending | --foryou | --search "words"  [--limit N]
  python3 scripts/edits.py styles
  python3 scripts/edits.py finish "<Listing>" --song <id> --hook "YOU PROBABLY DRIVE PAST THIS"
        [--start <seconds into the song>] [--style "Strictly business"] [--look natural|vivid]
        [--hook-seconds 3] [--y 0.28] [--song-volume 1.0]

Only uses the Python standard library. The connection (address + access token) is saved outside the
skill folder, in ~/Library/Application Support/ReelAgent/edits.json, so it is never shared with the code.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

CONF = Path.home() / "Library/Application Support/ReelAgent/edits.json"
DEFAULT_STYLE = "Strictly business"

HOW_TO_TURN_ON = (
    "Edits isn't answering. Ask the agent to: open the Edits app, press Command + comma for "
    "Settings, click the Automation tab and make sure it's switched on. If it is, copy the line "
    "shown there and paste it to me (it changes if they turn it off and on)."
)


class EditsError(Exception):
    pass


# ---------- connection ----------

def load_conf():
    if not CONF.exists():
        raise EditsError("Not connected to Edits yet. " + HOW_TO_TURN_ON)
    return json.loads(CONF.read_text())


def rpc(method, params=None, conf=None, timeout=120):
    conf = conf or load_conf()
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode()
    req = urllib.request.Request(conf["url"], data=body, headers={
        "Authorization": "Bearer " + conf["token"],
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2025-06-18",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise EditsError("Edits refused the access token (it changes when Automation is turned "
                             "off and on). Ask for the line from Edits > Settings > Automation again.")
        raise EditsError(f"Edits answered with an error ({e.code}). " + HOW_TO_TURN_ON)
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
        raise EditsError(HOW_TO_TURN_ON)
    if "error" in out:
        raise EditsError(f"Edits error: {out['error']}")
    return out.get("result", {})


def call(name, args=None, quiet_fail=False):
    res = rpc("tools/call", {"name": name, "arguments": args or {}})
    data, images = {}, []
    for c in res.get("content", []):
        if c.get("type") == "text":
            try:
                data = json.loads(c["text"])
            except ValueError:
                data = {"text": c["text"]}
        elif c.get("type") == "image":
            images.append(c["data"])
    if not isinstance(data, dict):
        data = {"value": data}
    if images:
        data["_images"] = images
    if isinstance(data, dict) and data.get("ok") is False and not quiet_fail:
        raise EditsError(f"Edits couldn't do {name}: {data.get('error')}")
    return data


def cmd_connect(line):
    url = re.search(r"https?://(?:127\.0\.0\.1|localhost):\d+/mcp", line)
    tok = re.search(r"Bearer\s+([A-Za-z0-9._~+/=-]+)", line)
    if not tok:  # they pasted only the token
        bare = line.strip().strip('"').strip("'")
        if re.fullmatch(r"[A-Za-z0-9._~+/=-]{20,}", bare):
            tok = bare
    else:
        tok = tok.group(1)
    if not tok:
        raise EditsError("I couldn't find the access token in that. Copy the whole line from "
                         "Edits > Settings > Automation and paste it again.")
    conf = {"url": url.group(0) if url else "http://127.0.0.1:19501/mcp", "token": tok}
    rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "reelagent", "version": "1"}}, conf=conf, timeout=10)
    CONF.parent.mkdir(parents=True, exist_ok=True)
    CONF.write_text(json.dumps(conf))
    os.chmod(CONF, 0o600)
    print("Connected to Edits. Saved for next time.")


def cmd_check():
    st = call("appState")
    print(f"Edits is connected (screen: {st.get('screen')}).")


# ---------- music ----------

def track_row(t):
    lic = t.get("license") or {}
    hl = t.get("highlights") or []
    return {
        "id": t.get("audioAssetId") or t.get("id"),
        "title": t.get("title"),
        "artist": t.get("artistName"),
        "best_start": hl[0] if hl else 0,
        "length": round(t.get("durationSeconds") or t.get("duration") or 0),
        "kind": "royalty-free" if lic.get("isRoyaltyFree") else lic.get("type", "unknown"),
    }


def find_track(title):
    res = call("listMusicTracks", {"query": title})
    tracks = res.get("tracks") or []
    for t in tracks:
        if (t.get("title") or "").strip().lower() == title.strip().lower():
            return t
    return tracks[0] if tracks else None


def cmd_songs(a):
    rows = []
    if a.saved:
        saved = call("getSavedTracks").get("tracks") or []
        for s in saved:
            title = s.get("title") or ""
            if not title or title.lower() == "original audio":
                continue  # original audio can't be found by name
            t = find_track(title)
            if t:
                rows.append(track_row(t))
            if len(rows) >= a.limit:
                break
    elif a.search:
        rows = [track_row(t) for t in (call("listMusicTracks", {"query": a.search}).get("tracks") or [])]
    else:
        tab = "Trending" if a.trending else "For You"
        rows = [track_row(t) for t in (call("getMusicTrackList", {"tab": tab}).get("tracks") or [])]
    rows = [r for r in rows if r["title"] and r["title"].lower() != "original audio"][: a.limit]
    if not rows:
        print("No songs found.")
    for r in rows:
        print(f"{r['title']} | {r['artist'] or '?'} | id {r['id']} | best part starts {r['best_start']}s"
              f" | {r['length']}s | {r['kind']}")


def cmd_styles():
    res = call("listTextPresets")
    names = [p["name"] for p in res.get("presets", []) if p.get("category") == "text" and p["name"] != "None"]
    print("Text styles: " + ", ".join(names))


# ---------- finish ----------

def wait_screen(want, secs=30):
    for _ in range(secs * 2):
        if call("appState").get("screen") == want:
            return
        time.sleep(0.5)
    raise EditsError(f"Edits didn't reach the {want} screen.")


def pick_final(listing, look):
    finals = sorted(listing.glob("* - FINAL*.mp4"))
    if not finals:
        raise EditsError(f"No '- FINAL' video in {listing.name} yet: build the Reel first.")
    def is_plain(p):
        return p.name.endswith(" - FINAL.mp4")
    if look == "vivid":
        v = [p for p in finals if p.name.endswith(" - FINAL (vivid).mp4")]
        if v:
            return v[0]
    plain = [p for p in finals if is_plain(p)]
    return plain[0] if plain else finals[0]


def speech_ranges(listing, length):
    """Where someone talks in the Reel, from the listing's edit.json: shots with "audio": true
    (a talking intro), plus talk-through tours (every shot keeps its voice)."""
    ej = listing / "edit.json"
    if not ej.exists():
        return []
    try:
        edit = json.loads(ej.read_text())
    except ValueError:
        return []
    if edit.get("talkthrough") or edit.get("style") == "talkthrough":
        return [(0.0, length)]
    ranges, t = [], 0.0
    for s in edit.get("shots", []):
        d = float(s.get("dur", 1.2))
        if s.get("audio"):
            ranges.append((t, min(t + d, length)))
        t += d
    return ranges


def cmd_finish(a):
    listing = Path(a.listing).expanduser().resolve()
    if not listing.is_dir():
        raise EditsError(f"No listing folder at {listing}")
    src = pick_final(listing, a.look)
    title = src.name.split(" - FINAL")[0]
    out = listing / f"{title} - EDITS.mp4"
    hdr = "arib" in os.popen(f'ffprobe -v error -select_streams v:0 -show_entries stream=color_transfer '
                             f'-of csv=p=0 "{src}" 2>/dev/null').read()

    # fresh project
    if call("appState").get("screen") == "editor":
        call("saveProject", quiet_fail=True)
        call("closeProject")
        wait_screen("home")
    # a rerun replaces this listing's earlier ReelAgent project instead of piling up copies
    for pr in call("projects").get("projects") or []:
        if pr.get("name") == f"{title} (ReelAgent)":
            call("deleteProject", {"id": pr["id"]}, quiet_fail=True)
    call("newProject")
    wait_screen("editor")
    call("setTitle", {"name": f"{title} (ReelAgent)"}, quiet_fail=True)

    # the Reel
    call("importMedia", {"path": str(src)})
    for _ in range(120):
        st = call("state")
        if st.get("clipCount", 0) >= 1 and st.get("duration", 0) > 0:
            break
        time.sleep(0.5)
    else:
        raise EditsError("Edits didn't take the video.")
    length = float(st["duration"])
    call("setCanvas", {"aspect": "9:16", "frameRate": 30}, quiet_fail=True)
    if hdr:
        call("setProjectDynamicRange", {"range": "HDR"}, quiet_fail=True)

    # the song, from its best part (or --start)
    song = call("addSongToComposition", {"audioAssetId": str(a.song)})
    song_id = song["id"]
    start = a.start
    if start is None:
        info = call("getMusicTrackDetails", {"track": str(a.song)}, quiet_fail=True)
        hl = info.get("highlights") or []
        start = float(hl[0]) if hl else 0.0
    if start:
        call("slipClip", {"id": song_id, "deltaSeconds": float(start)})
    if a.song_volume != 1.0:
        call("setVolume", {"id": song_id, "volume": a.song_volume}, quiet_fail=True)
    # Real ducking. Edits for Mac accepts setDucking but doesn't apply it on export, and it has no
    # volume keyframes, so the song is cut into pieces: low under speech, full elsewhere.
    speech = speech_ranges(listing, length) if a.duck_until is None else [(0.0, a.duck_until)]
    call("setFade", {"id": song_id, "fadeIn": 0.0, "fadeOut": 1.0}, quiet_fail=True)
    if speech:
        cuts = sorted({round(t, 2) for s, e in speech for t in (s, e) if 0.2 < t < length - 0.2})
        if cuts:
            call("splitAt", {"id": song_id, "times": cuts}, quiet_fail=True)
        pieces = sorted([e for e in call("elements").get("elements", []) if e.get("trackType") == "audio"],
                        key=lambda e: e["startTime"])
        for p in pieces:
            mid = p["startTime"] + p["duration"] / 2
            low = any(s <= mid <= e for s, e in speech)
            call("setVolume", {"id": p["id"], "volume": a.duck * a.song_volume if low else a.song_volume})
            call("setFade", {"id": p["id"], "fadeIn": 0.3, "fadeOut": 0.3}, quiet_fail=True)
        if pieces:
            call("setFade", {"id": pieces[0]["id"], "fadeIn": 0.0, "fadeOut": 0.3}, quiet_fail=True)
            call("setFade", {"id": pieces[-1]["id"], "fadeIn": 0.3, "fadeOut": 1.0}, quiet_fail=True)
        song_id = pieces[0]["id"] if pieces else song_id

    # the hook
    txt = call("addText", {"text": a.hook, "atSeconds": 0, "duration": min(a.hook_seconds, length)})
    text_id = txt["id"]
    call("selectById", {"id": text_id})
    call("selectTool", {"tool": "textPresets"})
    call("applyTextPreset", {"name": a.style, "id": text_id})
    call("dismissTool", quiet_fail=True)
    call("setTextPosition", {"id": text_id, "x": 0.5, "y": a.y})
    call("clearSelection", quiet_fail=True)
    call("saveProject")

    # preview frame for checking
    prev = listing / "Previews"
    prev.mkdir(exist_ok=True)
    fr = call("captureFrame", {"atSeconds": max(0.5, min(a.hook_seconds, length) - 0.4), "maxWidth": 720},
              quiet_fail=True)
    if fr.get("_images"):
        import base64
        (prev / "edits_hook.jpg").write_bytes(base64.b64decode(fr["_images"][0]))

    # export
    if out.exists():
        out.unlink()
    width = os.popen(f'ffprobe -v error -select_streams v:0 -show_entries stream=width '
                     f'-of csv=p=0 "{src}" 2>/dev/null').read().strip()
    res_type = "4K" if width.isdigit() and int(width) >= 2000 else "HD"
    call("setExportSettings", {"resolutionType": res_type, "aspectRatio": "nineBySixteen",
                               "frameRate": 30, "quality": "high",
                               "dynamicRange": "HDR" if hdr else "SDR"})
    call("export", {"path": str(out)})
    t0 = time.time()
    started = False
    while time.time() - t0 < 600:
        s = call("exportStatus")
        state = s.get("state")
        if state not in ("complete", "idle", None):
            started = True
        # the status can still say "complete" from an earlier export for a moment
        if state == "complete" and (started or (out.exists() and time.time() - t0 > 4)):
            break
        if state in ("failed", "error", "cancelled"):
            raise EditsError(f"Edits export {state}: {s}")
        time.sleep(2)
    else:
        raise EditsError("Export took over 10 minutes; check Edits.")
    last = -1
    for _ in range(60):  # wait until the file stops growing
        size = out.stat().st_size if out.exists() else 0
        if size > 0 and size == last:
            break
        last = size
        time.sleep(1)
    print(json.dumps({
        "video": str(out),
        "preview": str(prev / "edits_hook.jpg"),
        "song": song.get("title"),
        "song_starts_at": start,
        "hook": a.hook,
        "style": a.style,
        "from": src.name,
        "edits_project": f"{title} (ReelAgent)",
    }, indent=1))


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("connect"); c.add_argument("line")
    sub.add_parser("check")
    s = sub.add_parser("songs")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--saved", action="store_true")
    g.add_argument("--trending", action="store_true")
    g.add_argument("--foryou", action="store_true")
    g.add_argument("--search")
    s.add_argument("--limit", type=int, default=15)
    sub.add_parser("styles")
    f = sub.add_parser("finish")
    f.add_argument("listing")
    f.add_argument("--song", required=True, help="song id from `songs`")
    f.add_argument("--hook", required=True)
    f.add_argument("--start", type=float, help="seconds into the song (default: its best part)")
    f.add_argument("--style", default=DEFAULT_STYLE)
    f.add_argument("--look", choices=["natural", "vivid"], default="natural")
    f.add_argument("--hook-seconds", type=float, default=3.0)
    f.add_argument("--y", type=float, default=0.28, help="hook height, 0 = top, 1 = bottom")
    f.add_argument("--song-volume", type=float, default=1.0)
    f.add_argument("--duck", type=float, default=0.1, help="song level while someone talks (0-1)")
    f.add_argument("--duck-until", type=float, help="duck from 0 to this many seconds instead of reading edit.json")
    a = p.parse_args()
    try:
        if a.cmd == "connect":
            cmd_connect(a.line)
        elif a.cmd == "check":
            cmd_check()
        elif a.cmd == "songs":
            cmd_songs(a)
        elif a.cmd == "styles":
            cmd_styles()
        elif a.cmd == "finish":
            cmd_finish(a)
    except EditsError as e:
        print("EDITS: " + str(e), file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
