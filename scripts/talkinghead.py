"""Talking-head editor: one take of the agent talking to camera -> a tight Reel.

Usage:
  python talkinghead.py <folder> <clip>                 -> prints the numbered transcript, with flags
  python talkinghead.py <folder> <clip> plan.json       -> writes <folder>/edit.json, then run build.py

The first run prints every word with its number and time, and flags:
  ~  a word that runs long (a pause or an "um" is hiding after it; it gets trimmed automatically)
  ?  a likely restart (the same words said twice close together)
Read it, then write plan.json:
  {"title": "Market update", "drop": [[101, 105]], "captions": "pop"}
  "drop": word ranges to leave out (inclusive): restarts (drop the FIRST try, keep the last),
          off-camera talk, and the end chatter ("all right, that was good", "okay got it").
  Optional "keep": [first, last] word numbers of the take, if there's extra talk before or after.
  Optional "spell": {"wrong": "right"} for captions, same as talk-through tours.

What it does on its own: cuts every "um"/"uh" (found with a filler-prompted Whisper pass, snapped
to the quiet gaps around it), trims dead air at the start and end, cuts every pause longer than
PAUSE, trims the stretched tail Whisper gives a word when an "um" or a pause follows it, and
leaves a short breath around each cut so it doesn't sound clipped. Each kept stretch becomes
a shot with "audio": true, so build.py cuts the picture and the voice together (HDR kept).
"""
import json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from transcribe import transcribe

PAUSE = 0.30          # word gaps longer than this split the take into separate stretches
BREATH = 0.06         # breath kept before the first word / after the last word of each stretch
GAP = 0.15            # any quiet run longer than this (even mid-sentence) is cut down...
KEEP_QUIET = 0.04     # ...leaving this much quiet on each side (~0.08 s between words)
GAP_KEEP = 0.12       # what a cut pause shrinks to (half on each side)
MIN_SHOT = 0.35       # shorter stretches are merged into the next one

FILLERS = {"um", "umm", "uh", "uhm", "uhh", "er", "erm", "ah", "hmm", "mm", "eh", "este"}

def loudness(clip):
    """RMS per 20 ms of the clip's audio, for finding the quiet edges of an "um"."""
    import struct, subprocess, math
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", clip, "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    n = len(raw) // 2
    smp = struct.unpack("<%dh" % n, raw)
    w = 320
    return [math.sqrt(sum(x * x for x in smp[i:i + w]) / w) for i in range(0, n - w, w)]

def quietest(rms, a, b):
    lo, hi = max(0, int(a / 0.02)), min(len(rms) - 1, int(b / 0.02))
    if hi <= lo:
        return a
    k = min(range(lo, hi + 1), key=lambda i: rms[i])
    return k * 0.02

def filler_cuts(folder, clip, lang):
    """Spans to cut for each um/uh. Whisper only writes fillers when prompted, and it can tuck an
    "um" into the start of the next word, so: find them with a filler-prompted pass, then snap each
    span to the quiet gaps around it using the audio's loudness."""
    cache = os.path.join(folder, "_work", "words", os.path.splitext(os.path.basename(clip))[0] + "_fillers.json")
    if not os.path.exists(cache):
        json.dump(transcribe(clip, lang, fillers=True), open(cache, "w"), ensure_ascii=False)
    ws = json.load(open(cache))["words"]
    spans = [(w["start"], w["end"]) for w in ws if norm(w["w"]) in FILLERS]
    if not spans:
        return []
    rms = loudness(clip)
    cuts = []
    for s0, e0 in spans:
        a = quietest(rms, s0 - 0.35, s0 + 0.1)
        b = quietest(rms, e0 - 0.1, e0 + 0.25)
        if b - a > 0.15:
            cuts.append((round(a, 2), round(b, 2)))
    return cuts

def silence_cuts(rms, shots):
    """Quiet runs longer than GAP inside the kept audio, as spans to cut (talk back to back)."""
    loud = sorted(rms)
    thr = 0.2 * loud[int(len(loud) * 0.75)] if loud else 0
    cuts = []
    for a, d, _ in shots:
        lo, hi = int(a / 0.02), min(len(rms), int((a + d) / 0.02))
        run = None
        for i in range(lo, hi + 1):
            quiet = i < hi and rms[i] < thr
            if quiet and run is None:
                run = i
            elif not quiet and run is not None:
                t0, t1 = run * 0.02, i * 0.02
                if t1 - t0 > GAP and t0 > a + 0.02 and t1 < a + d - 0.02:      # inside, not at the edges
                    cuts.append((round(t0 + KEEP_QUIET, 2), round(t1 - KEEP_QUIET, 2)))
                run = None
    return cuts

def trim_edges(rms, shots, lead=0.04, tail=0.06):
    """Trim quiet at the start and end of each piece so joins don't stack two pauses."""
    loud = sorted(rms)
    thr = 0.2 * loud[int(len(loud) * 0.75)] if loud else 0
    out = []
    for a, d, ws in shots:
        lo, hi = int(a / 0.02), min(len(rms) - 1, int((a + d) / 0.02))
        on = [i for i in range(lo, hi + 1) if rms[i] >= thr]
        if not on:
            continue
        na = max(a, on[0] * 0.02 - lead)
        nb = min(a + d, (on[-1] + 1) * 0.02 + tail)
        sh = na - a
        nws = [{"w": w["w"], "start": round(max(0.0, w["start"] - sh), 2), "end": round(max(0.05, min(nb - na, w["end"] - sh)), 2)} for w in ws]
        out.append((round(na, 2), round(nb - na, 2), nws))
    return out

def subtract(shots, cuts):
    """Split shots around filler cuts; words that fall inside a cut move to just after it."""
    out = []
    for a, d, ws in shots:
        pieces, cur = [], a
        inside = sorted((max(c0, a), min(c1, a + d)) for c0, c1 in cuts if c0 < a + d and c1 > a)
        for c0, c1 in inside:
            if c0 - cur > 0.05:
                pieces.append((cur, c0))
            cur = c1
        if a + d - cur > 0.05:
            pieces.append((cur, a + d))
        for p0, p1 in pieces:
            pw = []
            for w in ws:
                t = a + w["start"]
                for c0, c1 in inside:
                    if c0 <= t < c1:
                        t = c1
                if p0 - 0.01 <= t < p1:
                    pw.append({"w": w["w"], "start": round(max(0.0, t - p0), 2),
                               "end": round(min(p1, a + w["end"]) - p0, 2) if a + w["end"] > t else round(t - p0 + 0.2, 2)})
            out.append((round(p0, 2), round(p1 - p0, 2), pw))
    return out

def norm(w):
    return re.sub(r"[^a-z0-9áéíóúñü']", "", w.lower())

def max_len(w):
    """How long a word can plausibly take to say; Whisper stretches a word over a following um/pause."""
    return 0.22 + 0.075 * len(norm(w)) + (0.25 if re.search(r"[.,!?]$", w) else 0.0)

def words_for(folder, clip, lang):
    cache = os.path.join(folder, "_work", "words")
    os.makedirs(cache, exist_ok=True)
    out = os.path.join(cache, os.path.splitext(os.path.basename(clip))[0] + ".json")
    if not os.path.exists(out):
        json.dump(transcribe(clip, lang), open(out, "w"), ensure_ascii=False)
    return json.load(open(out))["words"]

def restarts(words):
    """Indexes where 2-4 words repeat within a few seconds: a likely restart."""
    flags = set()
    n = [norm(w["w"]) for w in words]
    for k in (4, 3, 2):
        for i in range(len(words) - k):
            for j in range(i + 1, min(len(words) - k + 1, i + 25)):
                if n[i:i + k] == n[j:j + k] and words[j]["start"] - words[i]["start"] < 12 and all(n[i:i + k]):
                    flags.update(range(i, i + k))
    return flags

def show(words):
    rs = restarts(words)
    for i, w in enumerate(words):
        long = (w["end"] - w["start"]) > max_len(w["w"])
        print(f'{i:>3} {w["start"]:6.2f}  {w["w"]}{"  ~" if long else ""}{"  ?" if i in rs else ""}')

def stretches(words, keep, drop):
    """Kept words -> [(start, end, [words])], cutting pauses, stretched tails and dropped ranges."""
    lo, hi = keep or (0, len(words) - 1)
    dropped = {i for a, b in drop for i in range(a, b + 1)}
    kept = [(i, w) for i, w in enumerate(words) if lo <= i <= hi and i not in dropped]
    out, cur, last_i = [], [], None
    for i, w in kept:
        start = w["start"]
        end = min(w["end"], w["start"] + max_len(w["w"]))
        if cur and (i != last_i + 1 or start - cur[-1]["e"] > PAUSE):
            out.append(cur)
            cur = []
        cur.append({"w": w["w"], "s": start, "e": end})
        last_i = i
    if cur:
        out.append(cur)
    # merge tiny stretches forward so the Reel isn't a flicker of cuts
    merged = []
    for st in out:
        if merged and (merged[-1][-1]["e"] - merged[-1][0]["s"]) < MIN_SHOT:
            merged[-1] = merged[-1] + st
        else:
            merged.append(st)
    shots = []
    for st in merged:
        a = max(0.0, st[0]["s"] - BREATH)
        b = st[-1]["e"] + BREATH
        ws = [{"w": x["w"], "start": round(x["s"] - a, 2), "end": round(x["e"] - a, 2)} for x in st]
        shots.append((round(a, 2), round(b - a, 2), ws))
    return shots

def respell(words, fixes):
    if not fixes:
        return words
    from talkthrough import respell as rs
    return rs(words, fixes)

def main():
    folder, clip = os.path.abspath(sys.argv[1]), sys.argv[2]
    path = clip if os.path.isabs(clip) else next(
        (os.path.join(d, f) for d in (folder, os.path.join(folder, "Phone Shots")) if os.path.isdir(d)
         for f in os.listdir(d) if os.path.splitext(f)[0] == os.path.splitext(clip)[0]), None)
    if not path:
        sys.exit(f"clip not found: {clip}")
    plan = json.load(open(sys.argv[3])) if len(sys.argv) > 3 else None
    words = words_for(folder, path, (plan or {}).get("lang", "en"))
    if not plan:
        show(words)
        return
    shots = stretches(words, plan.get("keep"), plan.get("drop", []))
    cuts = [] if plan.get("keep_fillers") else filler_cuts(folder, path, plan.get("lang", "en"))
    if not plan.get("keep_pauses"):
        quiet = silence_cuts(loudness(path), shots)
        print(f"tightened {len(quiet)} pauses (saved {sum(b - a for a, b in quiet):.1f}s)")
        cuts = sorted(cuts + quiet)
    if cuts:
        shots = subtract(shots, cuts)
    if not plan.get("keep_pauses"):
        shots = trim_edges(loudness(path), shots)
        print(f"cut {len(cuts)} um/uh: " + ", ".join(f"{c0:.2f}-{c1:.2f}" for c0, c1 in cuts))
    settings = os.path.join(os.path.dirname(HERE), "settings.json")
    spell = dict(json.load(open(settings)).get("spell", {})) if os.path.exists(settings) else {}
    spell.update(plan.get("spell", {}))
    rel = os.path.relpath(path, folder)
    clip_name = os.path.splitext(os.path.basename(path))[0]
    edit = {"title": plan.get("title", os.path.basename(folder)), "style": "talkinghead",   # build.py: no grade
            "accent": plan.get("accent", [255, 200, 40]),
            "phone_dir": os.path.dirname(rel) or ".",
            "shots": [{"clip": clip_name, "start": a, "dur": d, "audio": True, "words": respell(ws, spell)}
                      for a, d, ws in shots]}
    if plan.get("captions") in ("pop", "single"):
        edit["captions"] = plan["captions"]
    json.dump(edit, open(os.path.join(folder, "edit.json"), "w"), indent=2, ensure_ascii=False)
    raw = words[-1]["end"] - words[0]["start"]
    total = sum(d for _, d, _ in shots)
    print(f"{len(shots)} cuts, {total:.1f}s (was {raw:.1f}s of talking) -> {folder}/edit.json")
    for a, d, ws in shots:
        print(f"  {a:6.2f} +{d:4.2f}  {' '.join(w['w'] for w in ws)}")

if __name__ == "__main__":
    main()
