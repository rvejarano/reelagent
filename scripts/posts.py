"""Turn a listing's clips into a photo carousel and story frames, from the same edit.json.

Usage:
  python posts.py <project_dir>     -> <project>/Previews/posts/carousel_NN.jpg, story_NN.jpg, _overview_*.jpg

Stills are the sharpest frame in each clip window, graded like the Reel. Text is Montserrat in the
listing's accent colour. Reads the optional "posts" block of edit.json; without it, every Reel shot
becomes a clean slide and the cover/stories need their text filled in (see SKILL.md).
"""
import sys, os, json, glob, re, subprocess
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
proj = os.path.abspath(sys.argv[1])
cfg = json.load(open(os.path.join(proj, "edit.json")))
pc = cfg.get("posts", {})
ACC = tuple(cfg.get("accent", [255, 200, 40]))
WHITE = (255, 255, 255)
work = os.path.join(proj, "_work")
out = os.path.join(proj, "Previews", "posts")
os.makedirs(os.path.join(work, "sdr"), exist_ok=True)
os.makedirs(out, exist_ok=True)

def P(*a):
    return os.path.join(*a)

def run(cmd):
    subprocess.run(cmd, shell=True, check=True)

# ---------- graded 1080x1920 sources (same cache names as build.py, so a built Reel is reused) ----------
GRADE = {"phone": {"vibrance": 0.2, "saturation": 1.0, "contrast": 0.97, "brightness": 0.03, "gamma": 1.15},
         "drone": {"vibrance": 0.2, "saturation": 1.05, "contrast": 1.03}}
GRADE.update(cfg.get("grade", {}))

def grade_tag(kind):
    g = GRADE.get(kind) or {}
    return "_g" + "-".join(f"{g.get(k, 0)}" for k in ("vibrance", "saturation", "contrast", "brightness", "gamma"))

def grade_vf(kind):
    g = GRADE.get(kind)
    if not g:
        return ""
    return (f",vibrance=intensity={g.get('vibrance', 0)},"
            f"eq=saturation={g.get('saturation', 1)}:contrast={g.get('contrast', 1)}"
            f":brightness={g.get('brightness', 0)}:gamma={g.get('gamma', 1)}")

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

def phone_src(clip):
    raw = P(work, "sdr", clip_key(clip) + ".mp4")
    if not os.path.exists(raw):
        src = find_clip(cfg.get("phone_dir", "Phone Shots"), clip)
        run(f'avconvert --preset Preset1920x1080 --source "{src}" --output "{raw}" --replace >/dev/null')
    graded = raw.replace(".mp4", grade_tag("phone") + ".mp4")
    if not os.path.exists(graded):
        run(f'ffmpeg -v error -y -i "{raw}" -an -vf "format=yuv420p{grade_vf("phone")}" '
            f'-c:v libx264 -crf 14 -preset fast "{graded}"')
    return graded

def drone_src(clip):
    graded = P(work, clip_key(clip) + "_1080" + grade_tag("drone") + ".mp4")
    if not os.path.exists(graded):
        run(f'ffmpeg -v error -y -i "{find_clip(cfg.get("drone_dir", "Drone Clips"), clip)}" -an '
            f'-vf "scale=1080:1920:flags=lanczos{grade_vf("drone")},format=yuv420p" -c:v libx264 -crf 14 -preset fast "{graded}"')
    return graded

def window(src):
    """Clip path and the time window to search, for "opener", "closing", a drone file or a phone clip."""
    if src == "opener":
        return drone_src(cfg["opener"]["clip"]), 0, 1e9
    if src == "closing":
        c = cfg["closing"]
        drone = is_drone(c["clip"])
        path = drone_src(c["clip"]) if drone else phone_src(c["clip"])   # phone-only listings close on an iPhone shot
        return path, c.get("start", 0), c.get("start", 0) + c.get("dur", 1e9)
    if is_drone(src):
        return drone_src(src), 0, 1e9
    for s in cfg.get("shots", []):
        if s["clip"] == src:
            a = s.get("start", 0.3)
            return phone_src(src), a - 0.4, a + s.get("dur", 1.2) + 0.4
    return phone_src(src), 0, 1e9

def is_photo(src):
    return src.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))

_cache = {}
def still(spec):
    """Sharpest frame (variance of the Laplacian, sampled every 0.1 s) unless "t" pins the time.
    A photo path (e.g. "Photos/03.jpg") is used as is."""
    key = (spec["src"], spec.get("t"))
    if key in _cache:
        return _cache[key].copy()
    if is_photo(spec["src"]):
        _cache[key] = Image.open(P(proj, spec["src"])).convert("RGB")
        return _cache[key].copy()
    path, a, b = window(spec["src"])
    cap = cv2.VideoCapture(path)
    dur = cap.get(cv2.CAP_PROP_FRAME_COUNT) / (cap.get(cv2.CAP_PROP_FPS) or 30)
    times = [spec["t"]] if "t" in spec else [t / 10 for t in range(int(max(0, a) * 10), int(min(dur - 0.05, b) * 10) + 1)]
    best = (-1, None)
    for t in times:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, f = cap.read()
        if ok:
            s = cv2.Laplacian(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()
            if s > best[0]:
                best = (s, f)
    im = Image.fromarray(cv2.cvtColor(best[1], cv2.COLOR_BGR2RGB))
    _cache[key] = im
    return im.copy()

def cover_fit(im, w, h, fx=0.5, fy=0.5):
    """Scale to fill w x h, then crop; fx/fy (0-1) choose which part of the overflow is kept."""
    s = max(w / im.width, h / im.height)
    im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    x0, y0 = round((im.width - w) * fx), round((im.height - h) * fy)
    return im.crop((x0, y0, x0 + w, y0 + h))

def slide_img(spec):
    """4:5 slide. Clip frames: "y" is the crop top on the 1080x1920 frame (default centred).
    Photos (usually landscape MLS shots): filled and cropped, "x" (0-1) picks the part kept."""
    if is_photo(spec["src"]):
        im = still(spec)
        if spec.get("fit"):                            # whole photo full-width over a blurred copy (wide fronts)
            bg = cover_fit(im, 1080, 1350).filter(ImageFilter.GaussianBlur(40))
            bg = Image.blend(bg, Image.new("RGB", bg.size, (0, 0, 0)), 0.35)
            fg = im.resize((1080, round(im.height * 1080 / im.width)), Image.LANCZOS)
            bg.paste(fg, (0, round((1350 - fg.height) * spec.get("fy", 0.15))))
            return bg
        return cover_fit(im, 1080, 1350, spec.get("x", 0.5), spec.get("fy", 0.5))
    y = spec.get("y", 285)
    return still(spec).crop((0, y, 1080, y + 1350))

# ---------- type ----------
def font_path():
    for p in glob.glob(P(SKILL, "assets", "fonts", "Montserrat*.ttf")) + [
            os.path.expanduser("~/Library/Fonts/Montserrat-VariableFont_wght.ttf"),
            "/Library/Fonts/Montserrat-VariableFont_wght.ttf"]:
        if os.path.exists(p):
            return p
    sys.exit("Montserrat not found: install it from Google Fonts or put the .ttf in assets/fonts/")
FONT = font_path()

def font(size, wght):
    f = ImageFont.truetype(FONT, size)
    try:
        f.set_variation_by_axes([wght])
    except (OSError, AttributeError):
        pass                                           # static font file: weight is fixed
    return f

def fit(line, size, wght, track=0, maxw=960):
    """Largest font up to `size` that keeps a one-line headline inside maxw (longer city names etc.)."""
    d = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    while size > 24:
        f = font(size, wght)
        if d.textlength(line, font=f) + track * max(0, len(line) - 1) <= maxw:
            return f
        size -= 4
    return font(size, wght)

def scrim(im, top, strength, up=False):
    """Darken from `top` to the bottom edge (or, with up=True, from `top` to the top edge)."""
    w, h = im.size
    col = Image.new("L", (1, h), 0)
    for y in range(h):
        u = (top - y) / top if up else (y - top) / (h - top)
        col.putpixel((0, y), int(strength * max(0.0, u) ** 1.2))
    return Image.composite(Image.new("RGB", im.size, (0, 0, 0)), im, col.resize(im.size))

def wrap(text, f, maxw):
    d = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    lines, cur = [], ""
    for word in text.split():
        t = (cur + " " + word).strip()
        if d.textlength(t, font=f) <= maxw:
            cur = t
        else:
            lines.append(cur)
            cur = word
    return lines + [cur]

def text(im, lines, y, f, fill, x=None, track=0, spacing=1.18):
    """Lines centred (or left-aligned at x), letter-spaced by `track`, with a soft shadow. Returns (im, next_y)."""
    lay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d, ds = ImageDraw.Draw(lay), ImageDraw.Draw(sh)
    lh = int(f.size * spacing)
    for i, ln in enumerate(lines):
        w = d.textlength(ln, font=f) + track * max(0, len(ln) - 1)
        cx = (im.width - w) / 2 if x is None else x
        for ch in ln:
            ds.text((cx + 3, y + i * lh + 4), ch, font=f, fill=(0, 0, 0, 150))
            d.text((cx, y + i * lh), ch, font=f, fill=fill)
            cx += d.textlength(ch, font=f) + track
    base = Image.alpha_composite(im.convert("RGBA"), sh.filter(ImageFilter.GaussianBlur(8)))
    return Image.alpha_composite(base, lay).convert("RGB"), y + len(lines) * lh

# ---------- CTA from the Reel's closing ----------
def cta_lines():
    c = cfg.get("closing", {}).get("cta") or []
    return ["".join(p[0] for p in line) for line in c]

def keyword():
    if pc.get("keyword"):
        return pc["keyword"]
    m = re.search(r'"([^"]+)"', " ".join(cta_lines()))
    return m.group(1) if m else None

# ---------- carousel ----------
def cover(c):
    im = slide_img(c)
    if c.get("style", "day") == "dusk":                # city title on top, area name, CTA at the bottom
        im = scrim(scrim(im, 420, 150, up=True), 1150, 150)
        im, y = text(im, [c["city"].upper()], c.get("text_y", 90), fit(c["city"].upper(), 128, 900, 3), ACC, track=3)
        if c.get("area"):
            im, _ = text(im, [c["area"]], y - 10, font(66, 600), WHITE)
        cta = c.get("cta") or (f'COMMENT "{keyword()}" FOR INFO' if keyword() else None)
        if cta:
            im, _ = text(im, [cta.upper()], 1350 - 110, font(36, 700), ACC, track=6)
        return im
    if c.get("text_at") == "top":                     # day: buyer headline + one-sentence hook, top or lower third
        im = scrim(im, 560, 190, up=True)
        y0 = c.get("text_y", 80)
    else:
        im = scrim(im, 760, 190)
        y0 = c.get("text_y", 975)
    im, y = text(im, [c["headline"].upper()], y0, fit(c["headline"].upper(), 54, 900, 2), ACC, track=2)
    hf = font(48, 600)
    im, _ = text(im, wrap(c["hook"], hf, 920), y + 8, hf, WHITE)
    return im

def busy(im, y0, y1):
    """Edge density of a horizontal band (middle 80 % of the width): higher = more clutter behind text."""
    g = cv2.cvtColor(np.array(im.crop((108, y0, 972, y1))), cv2.COLOR_RGB2GRAY)
    return float(cv2.Canny(g, 60, 160).mean())

def feature(s):
    """Caption centred at the bottom, or at the top when the bottom band is clearly busier
    ("place": "top" / "bottom" forces it). Returns the image and where the caption went."""
    im = slide_img(s)
    if not s.get("caption"):
        return im, None
    place = s.get("place", "auto")
    if place == "auto":
        top, bottom = busy(im, 60, 260), busy(im, 1350 - 290, 1350 - 70)
        place = "top" if bottom > top * 1.25 + 1 else "bottom"
    f = fit(s["caption"], 54, 700, 1, 900)
    if place == "top":
        im = scrim(im, 380, 130, up=True)
        im, _ = text(im, [s["caption"]], s.get("text_y", 110), f, WHITE, track=1)
    else:
        im = scrim(im, 1000, 130)
        im, _ = text(im, [s["caption"]], 1350 - 160, f, WHITE, track=1)
    return im, place

def end_slide(e):
    if e.get("text_at") == "bottom":
        im = scrim(slide_img(e), 850, 210)
        y = e.get("text_y", 1040 if not e.get("big") else 900)
    else:
        im = scrim(slide_img(e), 900, 210, up=True)    # text sits in the sky / top of the aerial
        y = e.get("text_y", 110)
    if e.get("big"):
        im, y = text(im, [e["big"].upper()], y, fit(e["big"].upper(), 120, 900, 4), ACC, track=4)
    lines = e.get("cta") or cta_lines()
    for i, ln in enumerate(lines):
        if i == 0:
            im, y = text(im, [ln.upper()], y + 30, fit(ln.upper(), 58, 800, 1), WHITE, track=1)
        else:
            im, y = text(im, [ln.upper()], y + 18, fit(ln.upper(), 40, 700, 6), ACC, track=6)
    return im

def full(spec):
    """1080x1920 story background. A landscape photo sits full-width over a blurred, darkened copy
    of itself ("fy" 0-1 moves it up or down) instead of being cropped to a sliver."""
    im = still(spec)
    if not is_photo(spec["src"]):
        return im
    if im.width / im.height <= 0.75:
        return cover_fit(im, 1080, 1920)
    bg = cover_fit(im, 1080, 1920).filter(ImageFilter.GaussianBlur(40))
    bg = Image.blend(bg, Image.new("RGB", bg.size, (0, 0, 0)), 0.35)
    fg = im.resize((1080, round(im.height * 1080 / im.width)), Image.LANCZOS)
    bg.paste(fg, (0, round((1920 - fg.height) * spec.get("fy", 0.3))))   # high, so story text sits below it
    return bg

# ---------- stories (1080x1920) ----------
def story(s):
    k = s["kind"]
    if k == "poll":
        s = {"fy": 0.6, **s}                           # photo low, question in the blur above it
    im = full(s)
    if k == "listed":
        im = scrim(im, 1000, 200)
        title = s.get("title", "JUST LISTED").upper()
        im, y = text(im, [title], 1240, fit(title, 110, 900, 4), ACC, track=4)
        if s.get("facts"):
            im, y = text(im, [s["facts"]], y + 20, font(50, 600), WHITE)
        if s.get("sub"):
            im, y = text(im, [s["sub"]], y + 6, font(42, 500), WHITE)
    elif k == "poll":                                  # leave the middle clear for Instagram's poll sticker
        q = s.get("question", ["WOULD YOU", "LIVE HERE?"])
        im, y = text(im, [q[0].upper()], 260, fit(q[0].upper(), 96, 900, 3), WHITE, track=3)
        for ln in q[1:]:
            im, y = text(im, [ln.upper()], y - 10, fit(ln.upper(), 96, 900, 3), ACC, track=3)
    elif k == "cta":
        im = scrim(im, 900, 200)
        im, y = text(im, ["WANT A"], 1260, font(70, 800), WHITE, track=2)
        im, y = text(im, ["PRIVATE TOUR?"], y - 6, font(96, 900), ACC, track=3)
        reply = s.get("reply") or (f'Reply "{keyword()}" for the address' if keyword() else None)
        if reply:
            im, _ = text(im, [reply], y + 24, font(46, 600), WHITE)
    return im

def default_slides():
    used = {pc.get("cover", {}).get("src"), (pc.get("end") or {}).get("src")}   # don't repeat cover/end frames
    if cfg.get("shots"):
        return [{"src": s["clip"]} for s in cfg["shots"] if s["clip"] not in used]
    return [{"src": r} for r in (os.path.relpath(f, proj) for f in sorted(glob.glob(P(proj, "Photos", "*"))))
            if is_photo(r) and r not in used]

def save(im, name):
    im.save(P(out, name), quality=94)

for f in glob.glob(P(out, "carousel_*.jpg")) + glob.glob(P(out, "story_*.jpg")):
    os.remove(f)                                       # a shorter run must not leave old slides behind

slides = []
if "cover" in pc:
    slides.append(cover(pc["cover"]))
for s in pc.get("slides", default_slides()):
    im, where = feature(s)
    slides.append(im)
    if where:
        print(f"  slide {len(slides)}: caption at {where} ({s['caption']})")
end = pc.get("end", {})
if end is not None and (cfg.get("closing") or "src" in end):
    slides.append(end_slide({"src": "closing", **end}))
if len(slides) > 20:
    print(f"note: {len(slides)} slides, Instagram allows 20; only the first 20 are kept")
    slides = slides[:20]
for i, im in enumerate(slides, 1):
    save(im, f"carousel_{i:02d}.jpg")

stories = pc.get("stories", [])
for i, s in enumerate(stories, 1):
    save(story(s), f"story_{i:02d}.jpg")

run(f'ffmpeg -v error -y -pattern_type glob -i "{P(out, "carousel_*.jpg")}" '
    f'-vf "scale=270:338,tile=6x{(len(slides) + 5) // 6}:padding=6" -frames:v 1 "{P(out, "_overview_carousel.jpg")}"')
if stories:
    run(f'ffmpeg -v error -y -pattern_type glob -i "{P(out, "story_*.jpg")}" '
        f'-vf "scale=300:533,tile={len(stories)}x1:padding=6" -frames:v 1 "{P(out, "_overview_stories.jpg")}"')
print(f"{len(slides)} carousel slides, {len(stories)} stories -> {out}")
