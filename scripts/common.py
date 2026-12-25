"""Shared drawing, tracking and video helpers for the listing-video build."""
import os, glob, re, shutil
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

W, H, FPS = 1080, 1920, 30
FONT = "/System/Library/Fonts/Supplemental/Arial Black.ttf"
ACCENT = (255, 200, 40)                     # yellow-orange (RGB); overridden by config "accent"

def ease_out_back(u):
    c1, c3 = 1.70158, 2.70158
    return 1 + c3 * (u - 1) ** 3 + c1 * (u - 1) ** 2

def ease_in_out(u):
    return u * u * (3 - 2 * u)

# ---------- text layers (Pillow RGBA) ----------
def text_layer(text, size, color=(255, 255, 255)):
    """Bold text with a soft drop shadow."""
    font = ImageFont.truetype(FONT, size)
    l, t, r, b = font.getbbox(text)
    pad = size // 3
    img = Image.new("RGBA", (r - l + pad * 2, b - t + pad * 2), (0, 0, 0, 0))
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).text((pad - l + 3, pad - t + 5), text, font=font, fill=(0, 0, 0, 170))
    img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(size / 14)))
    ImageDraw.Draw(img).text((pad - l, pad - t), text, font=font, fill=tuple(color) + (255,))
    return img

def line_layer(parts, size, accent):
    """One line from [[text, highlighted?], ...]; highlighted parts use the accent colour."""
    tiles = [text_layer(t, size, accent if hi else (255, 255, 255)) for t, hi in parts]
    pad = size // 3
    width = sum(t.width - 2 * pad for t in tiles) + 2 * pad
    img = Image.new("RGBA", (width, tiles[0].height), (0, 0, 0, 0))
    x = 0
    for t in tiles:
        img.alpha_composite(t, (x, 0))
        x += t.width - 2 * pad
    return img

def boxed(layer, accent, radius=20, border=6, padx=20):
    """Wrap a layer in an accent-outlined, lightly darkened rounded box."""
    img = Image.new("RGBA", (layer.width + padx * 2, layer.height + 10), (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle([4, 4, img.width - 4, img.height - 4], radius=radius,
                                          fill=(0, 0, 0, 80), outline=tuple(accent) + (255,), width=border)
    img.alpha_composite(layer, (padx, 5))
    return img

def tag_layer(text, accent, size=76):
    return boxed(text_layer(text, size), accent, radius=18, border=7)

def paste(frame_bgr, layer, cx, cy, scale=1.0, alpha=1.0):
    """Alpha-composite an RGBA layer centred at (cx, cy), in place."""
    if scale <= 0.01 or alpha <= 0.01:
        return frame_bgr
    lw, lh = max(1, int(layer.width * scale)), max(1, int(layer.height * scale))
    lay = np.asarray(layer.resize((lw, lh), Image.LANCZOS)).astype(np.float32)
    x0, y0 = int(round(cx - lw / 2)), int(round(cy - lh / 2))
    fx0, fy0, fx1, fy1 = max(0, x0), max(0, y0), min(W, x0 + lw), min(H, y0 + lh)
    if fx0 >= fx1 or fy0 >= fy1:
        return frame_bgr
    sub = lay[fy0 - y0:fy1 - y0, fx0 - x0:fx1 - x0]
    a = sub[..., 3:4] / 255 * alpha
    roi = frame_bgr[fy0:fy1, fx0:fx1].astype(np.float32)
    frame_bgr[fy0:fy1, fx0:fx1] = (roi * (1 - a) + sub[..., [2, 1, 0]] * a).astype(np.uint8)
    return frame_bgr

# ---------- video io ----------
def read_frames(path):
    cap, out = cv2.VideoCapture(path), []
    while True:
        ok, f = cap.read()
        if not ok:
            return out
        out.append(f)

def write_video(frames, path, tmp):
    """Encode BGR frames to H.264 at 30 fps. Clears tmp first so no stale frames leak in."""
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    for i, f in enumerate(frames):
        cv2.imwrite(os.path.join(tmp, f"{i:04d}.jpg"), f, [cv2.IMWRITE_JPEG_QUALITY, 95])
    run(f'ffmpeg -v error -y -framerate {FPS} -i "{tmp}/%04d.jpg" -c:v libx264 -crf 16 -pix_fmt yuv420p "{path}"')

def run(cmd):
    if os.system(cmd) != 0:
        raise SystemExit(f"command failed: {cmd}")

# ---------- tracking ----------
_orb = cv2.ORB_create(3000)
_bm = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)

def features(f, sky=220):
    g = cv2.cvtColor(cv2.resize(f, (540, 960)), cv2.COLOR_BGR2GRAY)
    g[:sky] = 0                                  # ignore sky/clouds (they drift)
    return _orb.detectAndCompute(g, None)

def track_points(frames, ref_k, points, ks, sky=220):
    """Where each of `points` (on frame ref_k) sits in each frame of ks, smoothed.

    Per-frame matches wobble by a few pixels; camera moves are smooth, so a low-order
    curve through them removes the jitter while still following the camera.
    sky = rows (of 960) ignored at the top; a large value keeps only the ground.
    """
    kp_ref, des_ref = features(frames[ref_k], sky)
    pts = np.float32(points).reshape(-1, 1, 2)
    out = {}
    for k in ks:
        kp, des = features(frames[k], sky)
        m = _bm.match(des_ref, des)
        a = np.float32([kp_ref[x.queryIdx].pt for x in m]) * 2
        b = np.float32([kp[x.trainIdx].pt for x in m]) * 2
        Hm, _ = cv2.findHomography(a, b, cv2.RANSAC, 3.0)
        out[k] = cv2.perspectiveTransform(pts, Hm).reshape(-1, 2)
    ks = sorted(out)
    if len(ks) >= 6:
        raw = np.array([out[k] for k in ks])                    # (frames, points, 2)
        deg = 3 if len(ks) >= 12 else 2
        fit = np.empty_like(raw)
        for p in range(raw.shape[1]):
            for i in (0, 1):
                fit[:, p, i] = np.polyval(np.polyfit(ks, raw[:, p, i], deg), ks)
        out = {k: fit[j] for j, k in enumerate(ks)}
    return out

def track(frames, ref_k, point, ks):
    return {k: v[0] for k, v in track_points(frames, ref_k, [point], ks).items()}

def ground_text(frames, ref_k, base_l, base_r, lines, accent, start_k=4):
    """Text standing on the ground between two tracked floor points, with a cast shadow.

    lines = [{"parts": [[text, highlighted?], ...], "size": px}, ...] stacked, centred.
    The text width follows the tracked base, so it grows/shrinks with the camera move.
    """
    tiles = [line_layer(l["parts"], l["size"], accent) for l in lines]
    gap = -18
    w = max(t.width for t in tiles)
    h = sum(t.height for t in tiles) + gap * (len(tiles) - 1)
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    y = 0
    for t in tiles:
        layer.alpha_composite(t, ((w - t.width) // 2, y))
        y += t.height + gap
    # cast shadow: the text's silhouette laid flat on the floor in front of it, falling toward the camera
    alpha = np.asarray(layer)[..., 3].astype(np.float32) / 255
    sh_h = max(1, int(h * 0.22))
    flat = cv2.flip(cv2.resize(alpha, (w, sh_h)), 0)
    shear = np.float32([[1, 0.35, 0], [0, 1, 0]])
    flat = cv2.warpAffine(flat, shear, (w, sh_h))
    flat = cv2.GaussianBlur(flat, (0, 0), 14)
    shadow = np.zeros((sh_h, w, 4), np.uint8)
    shadow[..., 3] = (np.clip(flat * 1.6, 0, 1) * 170).astype(np.uint8)
    shadow = Image.fromarray(shadow, "RGBA")

    ks = range(start_k, len(frames))
    pos = track_points(frames, ref_k, [base_l, base_r], ks, sky=430)
    for k in ks:
        (lx, ly), (rx, ry) = pos[k]
        width = float(np.hypot(rx - lx, ry - ly))
        u = min(1.0, (k - start_k) / (0.3 * FPS))
        s = width / w * ease_out_back(u)
        if s <= 0.01:
            continue
        mx, my = (lx + rx) / 2, (ly + ry) / 2
        a = min(1.0, u * 3)
        f = frames[k]
        paste(f, shadow, mx, my + sh_h * s / 2 - 4 * s, scale=s, alpha=a)  # shadow on the floor, from the base
        paste(f, layer, mx, my - h * s / 2 + 6 * s, scale=s, alpha=a)  # text stands on the base line

def pointer_tag(frames, ref_k, point, text, accent, start_k, end_k=None, lead=230, fade_k=None):
    """Dot on the object, line growing up from it, tag popping in on top; tracked.

    lead=0 gives a floating tag with no dot or line. Returns the frame where the tag pops.
    """
    end_k = len(frames) if end_k is None else min(end_k, len(frames))
    tag = tag_layer(text, accent)
    bgr = tuple(int(c) for c in accent[::-1])
    pos = track(frames, ref_k, point, range(start_k, end_k))
    for k in range(start_k, end_k):
        px, py = pos[k]
        u = min(1.0, (k - start_k) / (0.35 * FPS))
        alpha = 1.0 if fade_k is None or k < fade_k else max(0.0, 1 - (k - fade_k) / (0.2 * FPS))
        f = frames[k]
        if lead:
            over = f.copy()
            cv2.circle(over, (int(px), int(py)), 11, bgr, -1, cv2.LINE_AA)
            line_len = lead * ease_in_out(min(1.0, u * 1.6))
            cv2.line(over, (int(px), int(py)), (int(px), int(py - line_len)), bgr, 6, cv2.LINE_AA)
            frames[k] = f = cv2.addWeighted(over, alpha, f, 1 - alpha, 0)
            if u > 0.35:
                paste(f, tag, px, py - lead - tag.height / 2 + 8,
                      scale=ease_out_back(min(1.0, (u - 0.35) / 0.65)), alpha=alpha)
        else:
            paste(f, tag, px, py, scale=ease_out_back(u), alpha=alpha)
    return start_k + (int(0.35 * 0.35 * FPS) if lead else 0)

# ---------- captions ----------
_SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAPTION_FONT = next((p for p in glob.glob(os.path.join(_SKILL, "assets", "fonts", "Montserrat*.ttf")) +
                     [os.path.expanduser("~/Library/Fonts/Montserrat-VariableFont_wght.ttf")]
                     if os.path.exists(p)), FONT)

def caption_font(size, weight):
    f = ImageFont.truetype(CAPTION_FONT, size)
    try:
        f.set_variation_by_axes([weight])
    except Exception:
        pass                                    # a static font has one weight
    return f

def caption_layer(parts, size, weight, max_w=900):
    """One centred caption line from [(text, rgb)], white-ish with a soft shadow; shrinks to fit max_w."""
    while True:
        f = caption_font(size, weight)
        space = f.getlength(" ")
        widths = [f.getlength(t) for t, _ in parts]
        w = sum(widths) + space * (len(parts) - 1)
        if w <= max_w or size <= 30:
            break
        size -= 4
    asc, desc = f.getmetrics()
    pad = size // 3
    img = Image.new("RGBA", (int(w) + pad * 2, asc + desc + pad * 2), (0, 0, 0, 0))
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ds, d = ImageDraw.Draw(shadow), ImageDraw.Draw(img)
    x = pad
    for (t, rgb), tw in zip(parts, widths):
        ds.text((x + 3, pad + 5), t, font=f, fill=(0, 0, 0, 190))
        x += tw + space
    img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(size / 12)))
    d = ImageDraw.Draw(img)
    x = pad
    for (t, rgb), tw in zip(parts, widths):
        d.text((x, pad), t, font=f, fill=tuple(rgb) + (255,))
        x += tw + space
    return img

def caption_groups(words, n=3):
    """Words in groups of up to n, breaking after punctuation, each with its show window."""
    groups, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) == n or re.search(r"[.,!?;:]$", w["w"]):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups

def caption_text(w):
    """Upper case without trailing periods/commas (they look like typos on screen); ? and ! stay."""
    return re.sub(r"[.,;:]+$", "", w).upper()

def draw_captions(frames, words, style, accent):
    """Burn captions into frames. style "pop": 1-3 words, big, centred, the word being said in the
    accent colour, popping in per group. "single": one smaller word at a time, low. Both stay above
    the bottom 20 % of the frame, where Instagram puts its caption."""
    if not words:
        return
    white = (255, 255, 255)
    n = len(frames)
    if style == "single":
        for i, w in enumerate(words):
            k0 = int(w["start"] * FPS)
            k1 = int((words[i + 1]["start"] if i + 1 < len(words) else w["end"] + 0.3) * FPS)
            layer = caption_layer([(caption_text(w["w"]), white)], 64, 700)
            for k in range(max(0, k0), min(n, k1)):
                paste(frames[k], layer, W / 2, 1440)
        return
    groups = caption_groups(words)
    for g, grp in enumerate(groups):
        g0 = int(grp[0]["start"] * FPS)
        g1 = int((groups[g + 1][0]["start"] if g + 1 < len(groups) else grp[-1]["end"] + 0.35) * FPS)
        texts = [caption_text(x["w"]) for x in grp]
        layers = {}
        for k in range(max(0, g0), min(n, g1)):
            t = k / FPS
            active = max((i for i, x in enumerate(grp) if x["start"] <= t + 0.02), default=0)
            if active not in layers:
                layers[active] = caption_layer([(tx, accent if i == active else white)
                                                for i, tx in enumerate(texts)], 92, 850)
            u = min(1.0, (k - g0) / (0.12 * FPS))
            paste(frames[k], layers[active], W / 2, 1240, scale=0.85 + 0.15 * ease_out_back(u))
