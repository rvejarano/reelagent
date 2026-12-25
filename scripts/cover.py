"""Reel cover: a 1080x1920 still the agent uploads as the Reel's cover in Instagram.

Usage:
  python cover.py <listing>            -> Previews/cover/<n>_<style>.jpg + _overview.jpg
  python cover.py <listing> --frame    -> Previews/cover/frame_<src>.jpg: the clean frame with a
                                          100 px grid, for picking outline and callout points

Reads the "cover" block of edit.json (see SKILL.md, "Reel cover"). Built-in styles: callouts,
hook, outline, price. Custom styles (copied from a thumbnail the agent likes) live in
settings.json "cover_styles" as {"base": <built-in>, ...overrides} and are used by name.
Everything is drawn locally (Pillow + OpenCV); no AI generation.
"""
import sys, os, json, glob, copy, subprocess
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W, H = 1080, 1920
SAFE_TOP, SAFE_BOT = 240, 1680             # Instagram's profile grid shows the middle 3:4 (1080x1440)
WHITE = (255, 255, 255)

proj = os.path.abspath(sys.argv[1])
frame_only = "--frame" in sys.argv
cfg = json.load(open(os.path.join(proj, "edit.json")))
settings_path = os.path.join(SKILL, "settings.json")
settings = json.load(open(settings_path)) if os.path.exists(settings_path) else {}
cv_ = cfg.get("cover")
if not cv_:
    sys.exit('edit.json has no "cover" block (see SKILL.md, "Reel cover")')
ACC = tuple(cfg.get("accent", settings.get("accent", [255, 200, 40])))
work = os.path.join(proj, "_work")
out = os.path.join(proj, "Previews", "cover")
os.makedirs(os.path.join(work, "sdr"), exist_ok=True)
os.makedirs(out, exist_ok=True)


def P(*a):
    return os.path.join(*a)


def run(cmd):
    subprocess.run(cmd, shell=True, check=True)


# ---------- styles: every look is a set of knobs, so a reference thumbnail can be copied ----------
BASE = {
    "font": None,                     # a .ttf in assets/fonts or a full path; default Montserrat
    "scrim_top": 0.55, "scrim_top_to": 760, "scrim_bottom": 0.7, "scrim_bottom_from": 1330,
    "title": {"on": True, "size": 124, "weight": 900, "color": WHITE, "highlight": None,   # None = accent
              "y": 280, "align": "center", "line_gap": 0.98, "shadow": 170, "box": None},
    "subtitle": {"size": 70, "weight": 900, "color": WHITE},
    "outline": {"on": False, "color": WHITE, "width": 7, "wobble": 3.2},
    "callouts": {"on": False, "size": 44, "weight": 800, "fill": [18, 18, 20, 215], "text": WHITE,
                 "line": WHITE, "line_width": 3, "dot": 8},
    "price_pill": {"on": False, "size": 118, "weight": 900, "fill": None, "text": [15, 15, 15], "y": 300},
    "facts": {"layout": "corners", "size": 44, "weight": 800, "color": WHITE, "bottom": 1640, "margin": 56,
              "pill_fill": [18, 18, 20, 215], "pill_y": 1520},
}
PRESETS = {
    "callouts": {"outline": {"on": True}, "callouts": {"on": True}},
    "hook": {"scrim_top": 0.7, "scrim_top_to": 820, "scrim_bottom": 0, "title": {"size": 150},
             "facts": {"layout": "none"}},
    "outline": {"outline": {"on": True}},
    "price": {"scrim_top_to": 760, "scrim_bottom_from": 1250, "scrim_bottom": 0.75, "title": {"on": False},
              "price_pill": {"on": True}, "facts": {"layout": "pills"}},
}


def merge(a, b):
    a = copy.deepcopy(a)
    for k, v in (b or {}).items():
        a[k] = merge(a[k], v) if isinstance(v, dict) and isinstance(a.get(k), dict) else v
    return a


def style_knobs(name):
    """Built-in preset, or a custom one from settings.json ("base" + overrides), over BASE."""
    custom = settings.get("cover_styles", {})
    if name in custom:
        c = custom[name]
        return merge(merge(BASE, PRESETS.get(c.get("base", "callouts"), {})), {k: v for k, v in c.items() if k != "base"})
    if name not in PRESETS:
        sys.exit(f"unknown cover style: {name} (built-in: {', '.join(PRESETS)}; custom: {', '.join(custom) or 'none'})")
    return merge(BASE, PRESETS[name])


# ---------- type ----------
def font_file(k):
    f = k.get("font")
    if f:
        for p in (f, P(SKILL, "assets", "fonts", f), os.path.expanduser(f"~/Library/Fonts/{f}"), f"/Library/Fonts/{f}"):
            if os.path.exists(p):
                return p
        print(f"note: font {f} not found, using Montserrat")
    for p in glob.glob(P(SKILL, "assets", "fonts", "Montserrat*.ttf")) + [
            os.path.expanduser("~/Library/Fonts/Montserrat-VariableFont_wght.ttf")]:
        if os.path.exists(p):
            return p
    return "/System/Library/Fonts/Supplemental/Arial Black.ttf"


def font(k, size, wght):
    f = ImageFont.truetype(font_file(k), int(size))
    try:
        f.set_variation_by_axes([wght])
    except Exception:
        pass                                   # static font: weight is fixed
    return f


_d0 = ImageDraw.Draw(Image.new("RGB", (1, 1)))


def tl(t, f):
    return _d0.textlength(t, font=f)


# ---------- frames ----------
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
    d = P(proj, folder)
    if os.path.exists(P(d, clip)):
        return P(d, clip)
    for ext in (".MOV", ".mov", ".MP4", ".mp4", ".M4V", ".m4v"):
        if os.path.exists(P(d, clip + ext)):
            return P(d, clip + ext)
    return None


def clip_key(clip):
    return os.path.splitext(clip)[0].replace(" ", "_")


def shot_of(clip):
    return next((s for s in cfg.get("shots", []) if s["clip"] == clip), None)


def talking(clip):
    """The agent is on camera: never grade (the house grade turns skin red)."""
    s = shot_of(clip) or {}
    return bool(s.get("audio") or s.get("words") or cfg.get("style") == "talkinghead")


def video_src(clip, graded):
    drone = find_clip(cfg.get("drone_dir", "Drone Clips"), clip)
    if drone:
        path = P(work, clip_key(clip) + "_1080" + grade_tag("drone") + ".mp4")
        if not os.path.exists(path):
            run(f'ffmpeg -v error -y -i "{drone}" -an -vf "scale={W}:{H}:flags=lanczos{grade_vf("drone")},format=yuv420p" '
                f'-c:v libx264 -crf 14 -preset fast "{path}"')
        return path
    raw = P(work, "sdr", clip_key(clip) + ".mp4")
    if not os.path.exists(raw):
        src = find_clip(cfg.get("phone_dir", "Phone Shots"), clip)
        if not src:
            sys.exit(f"clip not found: {clip}")
        run(f'avconvert --preset Preset1920x1080 --source "{src}" --output "{raw}" --replace >/dev/null')
    if not graded:
        return raw
    path = raw.replace(".mp4", grade_tag("phone") + ".mp4")
    if not os.path.exists(path):
        run(f'ffmpeg -v error -y -i "{raw}" -an -vf "format=yuv420p{grade_vf("phone")}" -c:v libx264 -crf 14 -preset fast "{path}"')
    return path


def sharpest(path, a, b):
    cap = cv2.VideoCapture(path)
    dur = cap.get(cv2.CAP_PROP_FRAME_COUNT) / (cap.get(cv2.CAP_PROP_FPS) or 30)
    best = (-1, None)
    for t in [x / 10 for x in range(int(max(0, a) * 10), int(min(dur - 0.05, b) * 10) + 1)]:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, f = cap.read()
        if ok:
            s = cv2.Laplacian(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()
            if s > best[0]:
                best = (s, f)
    return best[1]


def photo_canvas(path, spec):
    """A landscape photo (MLS shot) across the middle of the frame over a blurred, darker copy of
    itself; "photo_h" sets its height (default 1100), "photo_y" its top, "x" (0-1) the part kept."""
    im = Image.open(path).convert("RGB")
    if im.width / im.height <= 0.75:
        s = max(W / im.width, H / im.height)
        im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
        x0 = round((im.width - W) * spec.get("x", 0.5))
        return im.crop((x0, 0, x0 + W, H))
    s = max(W / im.width, H / im.height)
    bg = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    bg = bg.crop(((bg.width - W) // 2, 0, (bg.width - W) // 2 + W, H)).filter(ImageFilter.GaussianBlur(38))
    bg = Image.blend(bg, Image.new("RGB", bg.size), 0.35)
    ph = spec.get("photo_h", 1100)
    fg = im.resize((max(W, round(im.width * ph / im.height)), ph), Image.LANCZOS)
    x0 = int(min(max(0, spec.get("x", 0.5) * fg.width - W / 2), fg.width - W))
    fg = fg.crop((x0, 0, x0 + W, ph))
    m = np.ones(ph, np.float32)
    m[:90], m[-90:] = np.linspace(0, 1, 90), np.linspace(1, 0, 90)
    bg.paste(fg, (0, spec.get("photo_y", 520)), Image.fromarray((m[:, None] * 255).astype(np.uint8)).resize((W, ph)))
    return bg


_frames = {}


def frame(spec):
    """The cover's clean background: "src" is a clip, a drone clip or a photo path; "t" pins the time,
    otherwise the sharpest frame in that shot's window. "zoom" / "zoom_at" punch in on the house."""
    src = spec["src"]
    key = (src, spec.get("t"), spec.get("zoom"), tuple(spec.get("zoom_at", [])), spec.get("x"), spec.get("photo_h"))
    if key in _frames:
        return _frames[key].copy()
    if src.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".heic")):
        im = photo_canvas(P(proj, src), spec)
    else:
        graded = spec.get("grade", not talking(src))
        path = video_src(src, graded)
        if "t" in spec:
            cap = cv2.VideoCapture(path)
            cap.set(cv2.CAP_PROP_POS_MSEC, spec["t"] * 1000)
            f = cap.read()[1]
        else:
            s = shot_of(src)
            a = s.get("start", 0.3) if s else 0
            f = sharpest(path, a - 0.2 if s else 0, a + (s.get("dur", 1.2) if s else 1e9) + 0.2)
        im = Image.fromarray(cv2.cvtColor(f, cv2.COLOR_BGR2RGB)).resize((W, H), Image.LANCZOS)
    z = spec.get("zoom", 1.0)
    if z != 1.0:
        cx, cy = spec.get("zoom_at", [W / 2, H / 2])
        x0, y0 = cx - cx / z, cy - cy / z
        im = im.crop((round(x0), round(y0), round(x0 + W / z), round(y0 + H / z))).resize((W, H), Image.LANCZOS)
    _frames[key] = im
    return im.copy()


# ---------- drawing ----------
def scrim(im, strength, y0, y1, up):
    if strength <= 0:
        return im
    ys = np.arange(H, dtype=np.float32)
    u = np.clip((y1 - ys) / (y1 - y0), 0, 1) if up else np.clip((ys - y0) / (y1 - y0), 0, 1)
    mask = Image.fromarray((strength * u ** 1.3 * 255).astype(np.uint8)[:, None]).resize((W, H))
    return Image.composite(Image.new("RGB", (W, H), (0, 0, 0)), im, mask)


def shadowed(im, draw_fn, blur=8, alpha=160, off=(3, 5)):
    """draw_fn(draw, fill_or_None, dx, dy): drawn once blurred as a shadow, then for real."""
    im = im.convert("RGBA")
    if alpha:
        sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
        draw_fn(ImageDraw.Draw(sh), (0, 0, 0, alpha), *off)
        im = Image.alpha_composite(im, sh.filter(ImageFilter.GaussianBlur(blur)))
    lay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(lay), None, 0, 0)
    return Image.alpha_composite(im, lay).convert("RGB")


def title(im, k, lines, y, warn):
    t = k["title"]
    hi = tuple(t["highlight"] or ACC)
    size = t["size"]
    while size > 40:                                       # shrink until every line fits the width
        f = font(k, size, t["weight"])
        if all(sum(tl(s, f) for s, _ in ln) <= 980 for ln in lines):
            break
        size -= 4
    lh = int(f.size * t["line_gap"])
    left = t["align"] == "left"
    if t.get("box"):                                       # a solid band or pill behind the title
        b = t["box"]
        widest = max(sum(tl(s, f) for s, _ in ln) for ln in lines)
        pad = b.get("pad", 28)
        x0 = 50 - pad if left else (W - widest) / 2 - pad
        lay = Image.new("RGBA", im.size, (0, 0, 0, 0))
        ImageDraw.Draw(lay).rounded_rectangle([x0, y - pad * 0.6, x0 + widest + 2 * pad, y + len(lines) * lh + pad * 0.4],
                                              radius=b.get("radius", 24), fill=tuple(b.get("fill", [0, 0, 0, 170])))
        im = Image.alpha_composite(im.convert("RGBA"), lay).convert("RGB")

    def draw(d, fill, dx, dy):
        for i, ln in enumerate(lines):
            x = 50 if left else (W - sum(tl(s, f) for s, _ in ln)) / 2
            for s, h in ln:
                d.text((x + dx, y + i * lh + dy), s, font=f, fill=fill or (hi if h else tuple(t["color"])))
                x += tl(s, f)
    end = y + len(lines) * lh
    if y < SAFE_TOP or end > SAFE_BOT:
        warn.append(f"title runs outside the profile-grid area (y {y}-{end}; keep it within {SAFE_TOP}-{SAFE_BOT})")
    return shadowed(im, draw, blur=10, alpha=t["shadow"]), end


def hand_line(pts, seed, wobble, step=6):
    """Resample a polyline every few px and nudge it sideways with smooth noise: reads hand-drawn."""
    rng = np.random.default_rng(seed)
    pts = np.float32(pts)
    out = []
    for a, b in zip(pts[:-1], pts[1:]):
        n = max(2, int(np.linalg.norm(b - a) / step))
        out += [a + (b - a) * u for u in np.linspace(0, 1, n, endpoint=False)]
    out = np.array(out + [pts[-1]])
    noise = rng.normal(0, 1, (len(out), 2))
    noise = np.array([np.convolve(noise[:, i], np.ones(9) / 9, mode="same") for i in (0, 1)]).T
    return out + noise * wobble * 2.2


def outline(im, k, pts):
    o = k["outline"]
    col = tuple(int(c) for c in o["color"][::-1])
    img = np.array(im)[:, :, ::-1].copy()
    p1, p2 = hand_line(pts, 3, o["wobble"]), hand_line(pts, 11, o["wobble"] * 0.8)
    sh = np.zeros_like(img)
    cv2.polylines(sh, [np.int32(p1 + [2, 4])], False, (255, 255, 255), o["width"] + 5, cv2.LINE_AA)
    sh = cv2.GaussianBlur(sh, (0, 0), 6)
    img = np.clip(img.astype(np.float32) - sh.astype(np.float32) * 0.45, 0, 255).astype(np.uint8)
    cv2.polylines(img, [np.int32(p1)], False, col, o["width"], cv2.LINE_AA)
    faint = img.copy()
    cv2.polylines(faint, [np.int32(p2)], False, col, max(2, o["width"] // 2 - 1), cv2.LINE_AA)
    img = cv2.addWeighted(faint, 0.55, img, 0.45, 0)
    return Image.fromarray(img[:, :, ::-1])


def pill(k, text, size, wght, fill, fg, padx=30, pady=18):
    f = font(k, size, wght)
    l, t, r, b = _d0.textbbox((0, 0), text, font=f)
    w, h = int(r - l + padx * 2), int(b - t + pady * 2)
    img = Image.new("RGBA", (w + 20, h + 20), (0, 0, 0, 0))
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([12, 14, 10 + w, 12 + h], radius=h // 2, fill=(0, 0, 0, 120))
    img = Image.alpha_composite(img, sh.filter(ImageFilter.GaussianBlur(6)))
    d = ImageDraw.Draw(img)
    fill = tuple(fill) if len(fill) == 4 else tuple(fill) + (255,)
    d.rounded_rectangle([10, 10, 10 + w, 10 + h], radius=h // 2, fill=fill)
    d.text((10 + padx - l, 10 + pady - t), text, font=f, fill=tuple(fg))
    return img


def callouts(im, k, items, warn):
    c = k["callouts"]
    im = im.convert("RGBA")
    for it in items:
        p = pill(k, it["text"].upper(), c["size"], c["weight"], c["fill"], c["text"])
        tx, ty = it["tag"]
        tx = min(max(tx, 30 + p.width / 2), W - 30 - p.width / 2)       # keep the pill on screen
        ax, ay = it["at"]
        hw, hh = p.width / 2 - 14, p.height / 2 - 14
        ex, ey = min(max(ax, tx - hw), tx + hw), min(max(ay, ty - hh), ty + hh)
        lay = Image.new("RGBA", im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(lay)
        lc = tuple(c["line"]) + (255,)
        d.line([(ax + 2, ay + 3), (ex + 2, ey + 3)], fill=(0, 0, 0, 110), width=c["line_width"] + 2)
        d.line([(ax, ay), (ex, ey)], fill=lc, width=c["line_width"])
        r = c["dot"]
        d.ellipse([ax - r - 3, ay - r - 3, ax + r + 3, ay + r + 3], fill=(0, 0, 0, 90))
        d.ellipse([ax - r, ay - r, ax + r, ay + r], fill=lc)
        im = Image.alpha_composite(im, lay)
        im.alpha_composite(p, (int(tx - p.width / 2), int(ty - p.height / 2)))
        if not SAFE_TOP <= ty <= SAFE_BOT:
            warn.append(f'callout "{it["text"]}" sits outside the profile-grid area')
    return im.convert("RGB")


def facts(im, k, cover, warn):
    fk = k["facts"]
    lay = fk["layout"]
    fl = cover.get("facts") or {}
    if lay == "none" or not (fl or cover.get("pills")):
        return im
    if lay == "pills":
        items = cover.get("pills") or [x.strip() for ln in fl.get("left", []) + fl.get("right", []) for x in ln.split("•")]
        ps = [pill(k, t.upper(), 42, fk["weight"], fk["pill_fill"], fk["color"]) for t in items]
        rows, row = [], []                                   # wrap onto a second row if too wide
        for p in ps:
            if row and sum(q.width for q in row) + 18 * len(row) + p.width > W - 40:
                rows.append(row)
                row = []
            row.append(p)
        rows.append(row)
        im = im.convert("RGBA")
        y = fk["pill_y"]
        for row in rows:
            x = (W - sum(p.width for p in row) - 18 * (len(row) - 1)) / 2
            for p in row:
                im.alpha_composite(p, (int(x), int(y)))
                x += p.width + 18
            y += row[0].height + 6
        if y > SAFE_BOT + 20:
            warn.append("fact pills run below the profile-grid area")
        return im.convert("RGB")
    f = font(k, fk["size"], fk["weight"])
    lh = int(fk["size"] * 1.22)
    m = fk["margin"]

    def draw(d, fill, dx, dy):
        for side in ("left", "right"):
            lines = [s.upper() for s in fl.get(side, [])]
            y = fk["bottom"] - len(lines) * lh
            for i, ln in enumerate(lines):
                x = m if side == "left" else W - m - tl(ln, f)
                d.text((x + dx, y + i * lh + dy), ln, font=f, fill=fill or tuple(fk["color"]))
    return shadowed(im, draw, blur=7, alpha=190)


def price_block(im, k, cover):
    pp = k["price_pill"]
    if not cover.get("price"):
        return im
    p = pill(k, cover["price"], pp["size"], pp["weight"], pp["fill"] or ACC, pp["text"], padx=48, pady=30)
    im = im.convert("RGBA")
    im.alpha_composite(p, (int((W - p.width) / 2), pp["y"]))
    im = im.convert("RGB")
    if cover.get("area"):
        s = k["subtitle"]
        f = font(k, s["size"], s["weight"])
        y = pp["y"] + p.height + 6
        a = cover["area"].upper()

        def draw(d, fill, dx, dy):
            d.text(((W - tl(a, f)) / 2 + dx, y + dy), a, font=f, fill=fill or tuple(s["color"]))
        im = shadowed(im, draw, blur=10, alpha=170)
    return im


def render(name, spec, warn):
    k = style_knobs(spec.get("knobs_from", name))
    k = merge(k, spec.get("knobs", {}))
    im = frame(spec)
    im = scrim(im, k["scrim_top"], 0, k["scrim_top_to"], up=True)
    has_facts = k["facts"]["layout"] != "none" and (spec.get("facts") or spec.get("pills"))
    if has_facts:
        im = scrim(im, k["scrim_bottom"], k["scrim_bottom_from"], H, up=False)
    if k["outline"]["on"] and spec.get("outline"):
        im = outline(im, k, spec["outline"])
    elif k["outline"]["on"]:
        warn.append("no outline points in the cover block, so the outline is skipped")
    if k["callouts"]["on"] and spec.get("callouts"):
        im = callouts(im, k, spec["callouts"], warn)
    if k["price_pill"]["on"]:
        im = price_block(im, k, spec)
    if k["title"]["on"]:
        lines = spec.get(f"{name}_title") or spec.get("title")
        if lines:
            im, _ = title(im, k, lines, k["title"]["y"], warn)
    return facts(im, k, spec, warn)


# ---------- run ----------
styles = cv_.get("styles") or settings.get("cover_styles_default") or ["callouts", "hook", "outline", "price"]
jobs = []
for s in styles:
    entry = {"style": s} if isinstance(s, str) else s
    name = entry["style"]
    spec = merge({k: v for k, v in cv_.items() if k != "styles"}, {k: v for k, v in entry.items() if k != "style"})
    jobs.append((name, spec))

if frame_only:
    done = set()
    for name, spec in jobs:
        key = clip_key(os.path.basename(spec["src"]))
        if key in done:
            continue
        done.add(key)
        im = frame(spec).convert("RGBA")
        lay = Image.new("RGBA", im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(lay)
        for x in range(100, W, 100):
            d.line([(x, 0), (x, H)], fill=(255, 255, 255, 70), width=1)
        for y in range(100, H, 100):
            d.line([(0, y), (W, y)], fill=(255, 255, 255, 70), width=1)
            d.text((6, y + 4), str(y), fill=(255, 255, 0, 230), font=font({}, 26, 700))
        for x in range(100, W, 100):
            d.text((x + 4, 6), str(x), fill=(255, 255, 0, 230), font=font({}, 26, 700))
        d.rectangle([0, SAFE_TOP, W - 1, SAFE_BOT], outline=(255, 80, 80, 200), width=3)
        path = P(out, f"frame_{key}.jpg")
        Image.alpha_composite(im, lay).convert("RGB").save(path, quality=92)
        print("frame:", path)
    sys.exit(0)

for f in glob.glob(P(out, "[0-9]_*.jpg")):
    os.remove(f)
made = []
for i, (name, spec) in enumerate(jobs, 1):
    warn = []
    im = render(name, spec, warn)
    path = P(out, f"{i}_{name}.jpg")
    im.save(path, quality=95)
    made.append((name, path))
    print(f"cover: {path}")
    for w in warn:
        print(f"  note: {w}")

# side-by-side overview for checking (and for showing the agent the choices)
pw, ph, gap = 540, 960, 24
ov = Image.new("RGB", (gap + len(made) * (pw + gap), ph + 90), (18, 18, 20))
d = ImageDraw.Draw(ov)
for i, (name, path) in enumerate(made):
    x = gap + i * (pw + gap)
    d.text((x, 22), f"{i + 1}  {name.upper()}", font=font({}, 34, 800), fill=WHITE)
    ov.paste(Image.open(path).resize((pw, ph), Image.LANCZOS), (x, 70))
ov.save(P(out, "_overview.jpg"), quality=90)
print("overview:", P(out, "_overview.jpg"))
