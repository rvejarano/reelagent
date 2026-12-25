"""Build a listing Reel from a project's edit.json.

Usage:
  python build.py <project_dir>                  full render -> <project>/<title> - FINAL.mp4
  python build.py <project_dir> --outline-still  only the lot-outline check still -> Previews/lot-outline.jpg

<project_dir> holds edit.json, "Phone Shots/" and optionally "Drone Clips/". Intermediates go to <project>/_work.
Shots default to the house trim: 0.3 s into the clip, 1.25 s long.
"""
import sys, os, json, shutil, subprocess
import cv2
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import (W, H, FPS, ease_out_back, line_layer, boxed, paste, read_frames, write_video,
                    run, pointer_tag, ground_text, draw_captions)

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SFX_DIR = os.path.join(SKILL, "assets", "sfx")

proj = os.path.abspath(sys.argv[1])
still_only = "--outline-still" in sys.argv
cfg = json.load(open(os.path.join(proj, "edit.json")))
accent = tuple(cfg.get("accent", [255, 200, 40]))
work = os.path.join(proj, "_work")
prev = os.path.join(proj, "Previews")
os.makedirs(work, exist_ok=True)
os.makedirs(prev, exist_ok=True)
sfx_cues = []                                  # (time_s, file, volume)

def P(*a):
    return os.path.join(*a)

TRIM_START, TRIM_DUR = 0.3, 1.2               # skip the handheld start, keep the next beat

def find_clip(folder, clip):
    """Path of a clip in <project>/<folder>, given with or without its extension."""
    d = P(proj, folder)
    if os.path.exists(P(d, clip)):
        return P(d, clip)
    for ext in (".MOV", ".mov", ".MP4", ".mp4", ".M4V", ".m4v"):
        if os.path.exists(P(d, clip + ext)):
            return P(d, clip + ext)
    return None

def clip_key(clip):
    return os.path.splitext(clip)[0].replace(" ", "_")

def is_drone(clip):
    return find_clip(cfg.get("drone_dir", "Drone Clips"), clip) is not None

def source(clip):
    return find_clip(cfg.get("drone_dir", "Drone Clips"), clip) or find_clip(cfg.get("phone_dir", "Phone Shots"), clip)

def trim(s, avail):
    """Start and length for a shot: the house trim unless set; short clips start earlier."""
    start, dur = s.get("start", TRIM_START), s.get("dur", TRIM_DUR)
    if start + dur > avail:
        start = max(0.0, avail - dur)
        if start + dur > avail:
            dur = avail - start
        print(f"note: {s['clip']} is short ({avail:.2f}s); using {start:.2f}-{start + dur:.2f}s")
    return start, dur

# ---------- talk-over: room shots over the agent's voice ----------
def expand_over(shots):
    """A talking shot with "over": [{"clip", "at", "dur"}, ...] (times within the line) becomes picture
    cuts (agent, room, agent...) while the whole line's voice plays from the talking clip, unbroken.
    Captions ("words") follow the cuts. Shots without "over" pass through."""
    out = []
    fr = lambda x: round(x * FPS) / FPS
    for s in shots:
        if not s.get("over"):
            out.append(s)
            continue
        start = fr(s["start"])
        dur = fr(min(s["dur"], duration(source(s["clip"])) - 0.05 - start))   # the take's tail can pass the clip end
        voice = {"clip": s["clip"], "start": start, "dur": dur}
        pieces, t = [], 0.0
        for o in sorted(s["over"], key=lambda o: o["at"]):
            at = fr(max(t, o["at"]))
            d = fr(min(o.get("dur", TRIM_DUR), dur - at))
            if dur - (at + d) < 0.1:                 # don't leave a sliver of the agent at the end
                d = fr(dur - at)
            if d <= 0:
                continue
            if at - t > 0.5 / FPS:                    # float-safe: skip zero-length agent pieces
                pieces.append(({"clip": s["clip"], "start": round(start + t, 3), "dur": round(at - t, 3)}, t))
            pieces.append(({"clip": o["clip"], "start": o.get("start", TRIM_START), "dur": d}, at))
            t = fr(at + d)
        if dur - t > 0.5 / FPS:
            pieces.append(({"clip": s["clip"], "start": round(start + t, 3), "dur": round(dur - t, 3)}, t))
        for k, (p, t0) in enumerate(pieces):
            p["words"] = [{"w": w["w"], "start": round(w["start"] - t0, 2), "end": round(w["end"] - t0, 2)}
                          for w in s.get("words", []) if t0 - 0.05 <= w["start"] < t0 + p["dur"] - 0.05]
            if k == 0:
                p["audio"], p["voice"] = True, voice
            out.append(p)
    return out


# Colour grade, applied to footage before any text/tags so the accent colour stays exact.
# iPhone HDR->SDR footage comes out grey: vibrance lifts the dullest colours most, saturation
# and contrast add a little on top. Drone footage is already richer, so it gets less.
GRADE = {"phone": {"vibrance": 0.2, "saturation": 1.0, "contrast": 0.97, "brightness": 0.03, "gamma": 1.15},
         "drone": {"vibrance": 0.2, "saturation": 1.05, "contrast": 1.03}}
GRADE.update(cfg.get("grade", {}))
# Talking-head videos (talkinghead.py sets "style") export raw: the house grade turns skin red.
RAW = cfg.get("style") == "talkinghead"
if RAW:
    GRADE["phone"] = {}

def grade_tag(kind):
    """Cache-file suffix that changes whenever the grade values change."""
    g = GRADE.get(kind) or {}
    return "_g" + "-".join(f"{g.get(k, 0)}" for k in ("vibrance", "saturation", "contrast", "brightness", "gamma"))

def grade_vf(kind):
    g = GRADE.get(kind)
    if not g:
        return ""
    return (f",vibrance=intensity={g.get('vibrance', 0)},"
            f"eq=saturation={g.get('saturation', 1)}:contrast={g.get('contrast', 1)}"
            f":brightness={g.get('brightness', 0)}:gamma={g.get('gamma', 1)}")

def duration(path):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                          "-of", "csv=p=0", path]).strip())

# ---------- phone clips: HDR (HLG) -> 1080x1920 SDR via macOS avconvert ----------
def sdr(clip):
    os.makedirs(P(work, "sdr"), exist_ok=True)
    out = P(work, "sdr", clip_key(clip) + ".mp4")
    if not os.path.exists(out):
        src = find_clip(cfg.get("phone_dir", "Phone Shots"), clip)
        if not src:
            raise SystemExit(f"clip not found in Phone Shots: {clip}")
        run(f'avconvert --preset Preset1920x1080 --source "{src}" --output "{out}" --replace >/dev/null')
    graded = out.replace(".mp4", grade_tag("phone") + ".mp4")
    if not os.path.exists(graded):
        run(f'ffmpeg -v error -y -i "{out}" -an -vf "format=yuv420p{grade_vf("phone")}" '
            f'-c:v libx264 -crf 14 -preset fast "{graded}"')
    return graded

# ---------- drone opener: optional reverse, hold, speed ramp, landing; tracked lot outline ----------
def drone_1080(clip):
    out = P(work, clip_key(clip) + "_1080" + grade_tag("drone") + ".mp4")
    if not os.path.exists(out):
        run(f'ffmpeg -v error -y -i "{find_clip(cfg.get("drone_dir", "Drone Clips"), clip)}" -an '
            f'-vf "scale={W}:{H}:flags=lanczos{grade_vf("drone")},format=yuv420p" -c:v libx264 -crf 14 -preset fast -g 1 "{out}"')
    return out

def hermite(u, T, D):
    """Distance covered at fraction u of a ramp of output length T over source span D, 1x at both ends."""
    return (u**3 - 2*u**2 + u) * T + (-2*u**3 + 3*u**2) * D + (u**3 - u**2) * T

def build_opener(o):
    cap = cv2.VideoCapture(drone_1080(o["clip"]))
    N = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    SFPS = cap.get(cv2.CAP_PROP_FPS)
    DUR = N / SFPS
    hold, ramp, land = o["hold"], o["ramp"], o["land"]
    end_src = DUR - o.get("end_margin", 0.2)            # stop short of where the drone parked
    b0, b1 = hold, end_src - land
    total = hold + ramp + land
    rev = o.get("reverse", False)

    def disp_at(t):                                     # display-time position at output time t
        if t <= hold:
            return t
        if t <= hold + ramp:
            return b0 + hermite((t - hold) / ramp, ramp, b1 - b0)
        return b1 + (t - hold - ramp)

    def src_index(d):
        i = int(round(d * SFPS))
        return N - 1 - i if rev else i

    n_out = int(round(total * FPS))
    if still_only:
        n_out = int(round(min(o.get("draw_end", 1.15) + 0.1, hold) * FPS)) + 1
    groups = []
    for k in range(n_out):                              # 180-degree shutter: blend the source frames swept
        a, b = src_index(disp_at(k / FPS)), src_index(disp_at((k + 0.5) / FPS))
        lo, hi = sorted((max(0, min(N - 1, a)), max(0, min(N - 1, b))))
        groups.append(range(lo, hi + 1))
    need = {}
    for k, g in enumerate(groups):
        for f in g:
            need.setdefault(f, []).append(k)

    ref = src_index(0)
    span = int(round((hold + 0.3) * SFPS))
    has_outline = bool(o.get("outline"))
    if not has_outline:
        tracked = range(0)
    else:
        tracked = range(ref - span, ref + 1) if rev else range(ref, ref + span + 1)
        corners = np.float32(o["outline"]["corners"])

    feat = cv2.ORB_create(3000)
    bm = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
    H_next, prev_kp, prev_des = {}, None, None
    acc, out = {}, {}
    last_needed = max(need)
    for f in range(N):
        if f > last_needed and (not has_outline or f > tracked[-1]):
            break
        ok, img = cap.read()
        if not ok:
            break
        if f in tracked:
            g = cv2.cvtColor(cv2.resize(img, (540, 960)), cv2.COLOR_BGR2GRAY)
            g[:200] = 0
            kp, des = feat.detectAndCompute(g, None)
            if prev_des is not None:
                m = bm.match(prev_des, des)
                a = np.float32([prev_kp[x.queryIdx].pt for x in m]) * 2
                b = np.float32([kp[x.trainIdx].pt for x in m]) * 2
                H_next[f - 1] = cv2.findHomography(a, b, cv2.RANSAC, 3.0)[0]
            prev_kp, prev_des = kp, des
        for k in need.get(f, []):
            acc.setdefault(k, [np.zeros(img.shape, np.float32), 0])
            acc[k][0] += img
            acc[k][1] += 1
            if acc[k][1] == len(groups[k]):
                out[k] = (acc.pop(k)[0] / len(groups[k])).astype(np.uint8)

    H_ref = {ref: np.eye(3)} if has_outline else {}     # reference (display frame 0) -> each tracked frame
    if not has_outline:
        pass
    elif rev:
        for f in range(ref - 1, tracked[0] - 1, -1):
            H_ref[f] = np.linalg.inv(H_next[f]) @ H_ref[f + 1]
    else:
        for f in range(ref + 1, tracked[-1] + 1):
            H_ref[f] = H_next[f - 1] @ H_ref[f - 1]

    bgr = tuple(int(c) for c in accent[::-1])
    draw0, draw1 = o.get("draw_start", 0.15), o.get("draw_end", 1.15)
    frames = []
    for k in range(n_out):
        img, t = out[k], k / FPS
        f = groups[k][len(groups[k]) // 2]
        if draw0 <= t < hold + 0.2 and f in H_ref:
            prog = 1 - (1 - min(1.0, (t - draw0) / (draw1 - draw0))) ** 3
            alpha = 1.0 if t < hold else 1 - (t - hold) / 0.2
            pts = cv2.perspectiveTransform(corners.reshape(-1, 1, 2), H_ref[f]).reshape(-1, 2)
            path = np.vstack([pts, pts[:1]])
            seg = np.linalg.norm(np.diff(path, axis=0), axis=1)
            left, poly = seg.sum() * prog, [path[0]]
            for i, L in enumerate(seg):
                if left <= 0:
                    break
                step = min(L, left)
                poly.append(path[i] + (path[i + 1] - path[i]) * (step / L))
                left -= step
            poly = np.int32(poly).reshape(-1, 1, 2)
            glow = np.zeros_like(img)
            cv2.polylines(glow, [poly], False, bgr, 22, cv2.LINE_AA)
            glow = cv2.GaussianBlur(glow, (0, 0), 14)
            line = img.copy()
            core = tuple(min(255, c + 40) for c in bgr)
            cv2.polylines(line, [poly], False, core, 8, cv2.LINE_AA)
            drawn = cv2.addWeighted(line, 1, glow, 0.95, 0)
            img = cv2.addWeighted(drawn, alpha, img, 1 - alpha, 0)
        frames.append(img)
    return frames, hold, ramp

def opener_segment():
    o = cfg["opener"]
    frames, hold, ramp = build_opener(o)
    if still_only:
        path = P(prev, "lot-outline.jpg")
        cv2.imwrite(path, frames[-1], [cv2.IMWRITE_JPEG_QUALITY, 92])
        print("outline still:", path)
        sys.exit(0)
    n = len(frames)
    for tg in o.get("tags", []):
        ref_k = 0 if tg.get("ref", "first") == "first" else n - 1
        start = int(round(tg["start"] * FPS))
        end = fade = None
        if tg.get("until") == "outline":
            fade = int(round(hold * FPS))
            end = fade + 6
        pk = pointer_tag(frames, ref_k, tuple(tg["at"]), tg["text"], accent, start, end,
                         lead=tg.get("lead", 230), fade_k=fade)
        sfx_cues.append((pk / FPS, "pop.mp3", 0.55))
    sfx_cues.append((hold + 0.05, "whoosh.mp3", 0.7))                 # the speed ramp
    path = P(work, "seg_00_opener.mp4")
    write_video(frames, path, P(work, "tmp"))
    return path

# ---------- phone shots ----------
def ramp_clip(src_path, s0, s1, slow_in, fast, slow_out):
    frames = read_frames(src_path)
    SFPS = cv2.VideoCapture(src_path).get(cv2.CAP_PROP_FPS)
    m0, m1 = s0 + slow_in, s1 - slow_out
    def src_at(t):
        if t <= slow_in:
            return s0 + t
        if t <= slow_in + fast:
            return m0 + hermite((t - slow_in) / fast, fast, m1 - m0)
        return m1 + (t - slow_in - fast)
    out = []
    for k in range(int(round((slow_in + fast + slow_out) * FPS))):
        a = int(round(src_at(k / FPS) * SFPS))
        b = int(round(src_at((k + 0.5) / FPS) * SFPS))
        idx = range(min(a, len(frames) - 1), min(max(a, b), len(frames) - 1) + 1)
        out.append(np.mean([frames[i].astype(np.float32) for i in idx], axis=0).astype(np.uint8))
    return out

def shot_segment(i, s):
    path = P(work, f"seg_{i:02d}_{clip_key(s['clip'])}.mp4")
    src = drone_1080(s["clip"]) if is_drone(s["clip"]) else sdr(s["clip"])
    cues = []
    if "ramp" in s:
        s0, s1, slow_in, fast, slow_out = s["ramp"]
        frames = ramp_clip(src, s0, s1, slow_in, fast, slow_out)
        cues.append((slow_in, "whoosh.mp3", 0.6))
    else:
        start, dur = trim(s, duration(src) - 0.05)
        cues += voice_cue(i, s, start, dur)
        tmp = P(work, "tmp_cut.mp4")
        # "speed" (e.g. 0.9) plays the same source span slower: on screen it lasts dur / speed.
        # framerate= blends neighbouring frames instead of repeating every Nth one (no judder).
        sp = float(s.get("speed", 1))
        slow = f"setpts=PTS/{sp},framerate=fps={FPS}," if sp != 1 else ""
        run(f'ffmpeg -v error -y -ss {start} -t {dur} -i "{src}" -an '
            f'-vf "scale={W}:{H},{slow}fps={FPS},format=yuv420p" -c:v libx264 -crf 16 -preset fast "{tmp}"')
        frames = read_frames(tmp)
    for tg in s.get("tags", []):
        pk = pointer_tag(frames, int(round(tg.get("ref_t", 0) * FPS)), tuple(tg["at"]), tg["text"], accent,
                         int(round(tg.get("start", 0.25) * FPS)), lead=tg.get("lead", 230))
        cues.append((pk / FPS, "pop.mp3", 0.55))
    if s.get("ground_text"):
        g = s["ground_text"]
        start = int(round(g.get("start", 0.15) * FPS))
        ground_text(frames, int(round(g.get("ref_t", 0.5) * FPS)), tuple(g["base"][0]), tuple(g["base"][1]),
                    g["lines"], accent, start_k=start)
        cues.append((start / FPS, "pop.mp3", 0.55))
    if cfg.get("captions") in ("pop", "single") and s.get("words"):
        draw_captions(frames, s["words"], cfg["captions"], accent)
    write_video(frames, path, P(work, "tmp"))
    return path, cues

def voice_cue(i, s, start, dur):
    """Talking shot: the agent's voice from the original clip, as an audio cue at the shot start."""
    if not s.get("audio"):
        return []
    v = s.get("voice") or {"clip": s["clip"], "start": start, "dur": dur}   # talk-over: the whole line
    wav = P(work, f"voice_{i:02d}.wav")
    # 12 ms fades so back-to-back cuts of the same voice (talking-head jump cuts) don't click
    fade = f'afade=t=in:d=0.012,afade=t=out:st={max(0.0, float(v["dur"]) - 0.012):.3f}:d=0.012'
    run(f'ffmpeg -v error -y -ss {v["start"]} -t {v["dur"]} -i "{source(v["clip"])}" -vn -ac 2 -ar 48000 -af "{fade}" "{wav}"')
    return [(0.0, wav, 1.0)]

# ---------- HDR path: Apple's engine cuts, joins and grades in one pass ----------
# iPhone footage is HDR (HLG + Dolby Vision). ffmpeg can't write the Dolby Vision metadata the phone
# uses to show it bright, so no-text edits go through bin/assemble (scripts/assemble.swift, compiled
# by setup.sh). Text, tags, captions, speed changes, a CTA/banner and the drone opener are drawn in
# 8-bit, so edits that use them take the SDR path above instead. Speed ramps stay HDR (hdr_ramp).
# Every clip must be HLG: footage that came in as SDR can't be made HDR. "hdr": false forces SDR.
ASSEMBLE = P(SKILL, "bin", "assemble")
# Two graded looks, both exported every time: "natural" is matched to the reference finals,
# "vivid" pushes colour further. (saturation, vibrance, exposure in stops)
LOOKS = {"natural": (1.4, 0.25, 0.2), "vivid": (1.6, 0.35, 0.25)}
if cfg.get("hdr_look"):
    LOOKS["natural"] = tuple(cfg["hdr_look"])
LOOKS.update({k: tuple(v) for k, v in cfg.get("looks", {}).items()})
if RAW:
    LOOKS = {"natural": (1.0, 0.0, 0.0)}          # untouched, one version

def is_hlg(path):
    tr = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                         "stream=color_transfer", "-of", "csv=p=0", path], capture_output=True, text=True).stdout
    return "arib-std-b67" in tr

def hdr_shots():
    """Shots in play order for the HDR path. A closing with no words is just the last shot."""
    c = cfg.get("closing")
    return cfg["shots"] + ([c] if c and not (c.get("cta") or c.get("banner")) else [])

def hdr_ramp(src, s0, s1, slow_in, fast, slow_out, out):
    """Speed ramp kept in HDR: same timing and frame blending as ramp_clip, but on the 10-bit HLG
    pixels (no tone mapping), written as an HEVC 10-bit HLG clip that assemble then cuts like any other."""
    info = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                           "stream=width,height,r_frame_rate:stream_side_data=rotation", "-of", "json", src],
                          capture_output=True, text=True).stdout
    st = json.loads(info)["streams"][0]
    w, h = st["width"], st["height"]
    if any(abs(int(sd.get("rotation", 0))) == 90 for sd in st.get("side_data_list", [])):
        w, h = h, w                                            # ffmpeg auto-rotates on decode
    n, d = st["r_frame_rate"].split("/")
    SFPS = float(n) / float(d)
    m0, m1 = s0 + slow_in, s1 - slow_out
    def src_at(t):
        if t <= slow_in:
            return s0 + t
        if t <= slow_in + fast:
            return m0 + hermite((t - slow_in) / fast, fast, m1 - m0)
        return m1 + (t - slow_in - fast)
    plan = []
    for k in range(int(round((slow_in + fast + slow_out) * FPS))):
        a = int(round(src_at(k / FPS) * SFPS))
        b = int(round(src_at((k + 0.5) / FPS) * SFPS))
        plan.append(range(a, max(a, b) + 1))
    fsize = w * h * 3                                          # yuv420p10le: 1.5 samples/px, 2 bytes each
    dec = subprocess.Popen(["ffmpeg", "-v", "error", "-i", src, "-an", "-f", "rawvideo",
                            "-pix_fmt", "yuv420p10le", "-"], stdout=subprocess.PIPE)
    enc = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "yuv420p10le",
                            "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-", "-c:v", "hevc_videotoolbox",
                            "-profile:v", "main10", "-b:v", "80M", "-tag:v", "hvc1",
                            # videotoolbox drops the colour tags: write HLG / BT.2020 into the stream itself
                            "-bsf:v", "hevc_metadata=colour_primaries=9:transfer_characteristics=18:"
                                      "matrix_coefficients=9:video_full_range_flag=0",
                            "-color_primaries", "bt2020", "-color_trc", "arib-std-b67", "-colorspace", "bt2020nc",
                            "-color_range", "tv", out], stdin=subprocess.PIPE)
    cache, idx, last = {}, -1, None
    for want in plan:
        while idx < want[-1]:                                  # read forward to the last frame needed
            buf = dec.stdout.read(fsize)
            if len(buf) < fsize:
                break
            idx += 1
            cache[idx] = np.frombuffer(buf, np.uint16)
            last = cache[idx]
        for k in [k for k in cache if k < want[0]]:
            del cache[k]
        got = [cache[i] for i in want if i in cache] or [last]
        frame = got[0] if len(got) == 1 else np.mean(np.stack(got).astype(np.float32), axis=0).round().astype(np.uint16)
        enc.stdin.write(frame.tobytes())
    enc.stdin.close(); enc.wait()
    dec.stdout.close(); dec.kill(); dec.wait()
    return len(plan) / FPS

def hdr_plan(shots):
    """Shot list for bin/assemble ("path|start|dur", whole frames) and the voice cues on its timeline."""
    lines, cues, t = [], [], 0.0
    for i, s in enumerate(shots, start=1):
        src = source(s["clip"])
        if not src:
            raise SystemExit(f"clip not found: {s['clip']}")
        if "ramp" in s:
            os.makedirs(P(work, "hdr_ramps"), exist_ok=True)
            out = P(work, "hdr_ramps", f"{i:02d}_{clip_key(s['clip'])}.mov")
            dur = hdr_ramp(src, *s["ramp"], out) - 1 / FPS
            lines.append(f"{out}|0|{dur:.4f}")
            t += dur
            continue
        start, dur = trim(s, duration(src) - 0.05)
        dur = round(dur * FPS) / FPS
        lines.append(f"{src}|{start}|{dur}")
        cues += [(t + ct, f, v) for ct, f, v in voice_cue(i, s, start, dur)]
        t += dur
    return lines, cues

# ---------- closing: banner then call to action ----------
def closing_segment():
    c = cfg["closing"]
    raw = P(work, "closing_raw.mp4")
    drone = find_clip(cfg.get("drone_dir", "Drone Clips"), c["clip"])
    if drone:
        src, vf = drone, f"scale={W}:{H}:flags=lanczos,fps={FPS}{grade_vf('drone')}"
    else:                                               # phone-only listing: close on an iPhone exterior
        src, vf = sdr(c["clip"]), f"scale={W}:{H},fps={FPS}"
    run(f'ffmpeg -v error -y -ss {c["start"]} -t {c["dur"]} -i "{src}" '
        f'-an -vf "{vf}" -c:v libx264 -crf 14 -preset fast "{raw}"')
    frames = read_frames(raw)
    cues = []
    banner = boxed(line_layer(c["banner"], c.get("banner_size", 44), accent), accent) if c.get("banner") else None
    cta = [line_layer(p, c.get("cta_size", 54), accent) for p in c.get("cta", [])]
    b_t, c_t = 0.2, (1.1 if banner else 0.25)
    if banner:
        cues.append((b_t, "pop.mp3", 0.5))
    for j in range(len(cta)):
        cues.append((c_t + 0.18 * j, "click-soft.mp3", 0.7))
    if c.get("scrim"):                                  # soft dark band behind the CTA so white text reads on bright sky
        cy = c.get("cta_y", 545) + 46 * max(0, len(cta) - 1)
        rows = np.arange(H, dtype=np.float32)
        a = float(c["scrim"]) * np.clip(1 - np.abs(rows - cy) / 330, 0, 1) ** 1.5
        keep = (1 - a)[:, None, None]
    for k, f in enumerate(frames):
        t = k / FPS
        if c.get("scrim"):
            f[:] = (f * keep).astype(np.uint8)
        if banner:
            u = min(1.0, max(0.0, (t - b_t) / 0.35))
            if u > 0:
                paste(f, banner, W / 2, c.get("banner_y", 360), scale=ease_out_back(u), alpha=min(1.0, u * 3))
        for j, layer in enumerate(cta):
            u = min(1.0, max(0.0, (t - c_t - 0.18 * j) / 0.4))
            if u > 0:
                e = ease_out_back(u)
                paste(f, layer, W / 2, c.get("cta_y", 545) + j * 92 + (1 - e) * 60, alpha=min(1.0, u * 2))
    path = P(work, "seg_99_closing.mp4")
    write_video(frames, path, P(work, "tmp"))
    return path, cues

# ---------- assemble ----------
voice = lambda f: os.path.isabs(f)                       # talking-shot audio vs bundled sound effect

def finish(video, final, cues, hdr):
    """Lay the audio cues under the video and write the final file (video stream copied as is)."""
    total = duration(video)
    if not cfg.get("sfx", False) or not os.path.isdir(SFX_DIR):
        cues = [c for c in cues if voice(c[1])]
    # -strict unofficial: lets the mp4 keep its Dolby Vision box when the stream is copied
    vopts = "-tag:v hvc1 -strict unofficial" if hdr else ""
    if cues:
        inputs = "".join(f' -i "{f if voice(f) else P(SFX_DIR, f)}"' for _, f, _ in cues)
        chains = "".join(f"[{i + 1}:a]volume={v},adelay={int(ts * 1000)}|{int(ts * 1000)}[s{i}];"
                         for i, (ts, _, v) in enumerate(cues))
        mix = "".join(f"[s{i}]" for i in range(len(cues)))
        graph = (f"{chains}{mix}amix=inputs={len(cues)}:normalize=0:duration=longest,"
                 f"aformat=sample_rates=48000:channel_layouts=stereo,apad,atrim=0:{total:.3f},alimiter=limit=0.9[a]")
        run(f'ffmpeg -v error -y -i "{video}"{inputs} -filter_complex "{graph}" -map 0:v -map "[a]" '
            f'-c:v copy {vopts} -c:a aac -b:a 192k -movflags +faststart "{final}"')
    else:
        run(f'ffmpeg -v error -y -i "{video}" -c copy {vopts} -movflags +faststart "{final}"')
    return total, cues

cfg["shots"] = expand_over(cfg["shots"])
_c = cfg.get("closing") or {}
overlays = bool(cfg.get("opener") or _c.get("cta") or _c.get("banner") or cfg.get("captions") in ("pop", "single") or
                any(s.get("tags") or s.get("ground_text") or float(s.get("speed", 1)) != 1 for s in cfg["shots"]))
HDR = cfg.get("hdr", True) and not overlays and not still_only
if HDR and not os.path.exists(ASSEMBLE):
    print("note: bin/assemble is missing (run scripts/setup.sh), so this exports in SDR")
    HDR = False
elif cfg.get("hdr", True) and overlays:
    print("note: captions, text, tags, a speed change or a drone opener are in this edit, so it exports in SDR")
if HDR:
    not_hdr = [s["clip"] for s in hdr_shots() if source(s["clip"]) and not is_hlg(source(s["clip"]))]
    if not_hdr:
        print(f"note: {', '.join(not_hdr)} came in as SDR (not iPhone HDR), so this exports in SDR")
        HDR = False

finals = []
if HDR:
    lines, cues = hdr_plan(hdr_shots())
    shots_txt = P(work, "shots.txt")
    with open(shots_txt, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    for name, (sat, vib, ev) in LOOKS.items():
        parts = P(work, f"parts_{name}")
        run(f'"{ASSEMBLE}" "{shots_txt}" "{parts}" {sat} {vib} {ev} >/dev/null')
        video = P(parts, "joined.mp4")
        if not os.path.exists(video):
            # mixed sources: assemble left one graded file per shot. Join by copying, rewrapping each
            # at timescale 600 first (the concat demuxer mis-scales 1/600 vs 1/90000). Known issue:
            # Apple players can blink at these cuts, since each shot keeps its own encoder settings.
            listing = P(work, f"parts_{name}.txt")
            with open(listing, "w") as fh:
                for k in range(1, len(lines) + 1):
                    src, norm = P(parts, f"{k:02d}.mp4"), P(parts, f"{k:02d}_600.mp4")
                    run(f'ffmpeg -v error -y -i "{src}" -c copy -strict unofficial -tag:v hvc1 '
                        f'-video_track_timescale 600 "{norm}"')
                    fh.write(f"file '{norm}'\n")
            video = P(work, f"video_{name}.mp4")
            run(f'ffmpeg -v error -y -f concat -safe 0 -i "{listing}" -c copy -strict unofficial -tag:v hvc1 "{video}"')
        suffix = "" if name == "natural" else f" ({name})"
        final = P(proj, f'{cfg["title"]} - FINAL{suffix}.mp4')
        total, used = finish(video, final, cues, True)
        finals.append((final, name))
    n_shots = len(lines)
    stale = P(proj, f'{cfg["title"]} - FINAL (vivid).mp4')   # left by an earlier two-look build
    if "vivid" not in LOOKS and os.path.exists(stale):
        os.remove(stale)
else:
    segments = [opener_segment()] if cfg.get("opener") else []   # no drone: the first shot is the hero
    t = duration(segments[0]) if segments else 0.0
    for i, s in enumerate(cfg["shots"], start=1):
        path, cues = shot_segment(i, s)
        sfx_cues += [(t + ct, f, v) for ct, f, v in cues]
        segments.append(path)
        t += duration(path)
    if cfg.get("closing"):
        path, cues = closing_segment()
        sfx_cues += [(t + ct, f, v) for ct, f, v in cues]
        segments.append(path)
        t += duration(path)
    with open(P(work, "concat.txt"), "w") as fh:
        fh.writelines(f"file '{s}'\n" for s in segments)
    video = P(work, "video.mp4")
    run(f'ffmpeg -v error -y -f concat -safe 0 -i "{P(work, "concat.txt")}" -c:v libx264 -crf 17 -preset medium '
        f'-pix_fmt yuv420p "{video}"')
    final = P(proj, f'{cfg["title"]} - FINAL.mp4')
    stale = P(proj, f'{cfg["title"]} - FINAL (vivid).mp4')   # left by an earlier HDR build
    if os.path.exists(stale):
        os.remove(stale)
    total, used = finish(video, final, sfx_cues, False)
    finals.append((final, "SDR"))
    n_shots = len(segments)

for final, name in finals:
    print(f"final: {final}  ({total:.1f}s, {n_shots} shots, {'HDR ' + name if HDR else 'SDR'}, {len(used)} audio cues)")
if not RAW and (not 19 <= total <= 22.5 or not 15 <= n_shots <= 18):   # talking heads have no house format
    print("note: outside the house format (20-21 s, 16-17 shots); fine only if the agent asked for it")
for ts, f, _ in sorted(used):
    print(f"  {ts:6.2f}s  {os.path.basename(f)}")

# What Claude used for this listing so far (read from the session logs; list price, included in the plan).
# Best-effort: a problem here never fails the build.
try:
    import cost
    cost.main([proj])
except Exception as e:
    print(f"cost: skipped ({e})")
