"""One numbered frame per shot of a finished Reel, to check the cut before sending it.

Usage: python final_sheet.py <final.mp4> <out.jpg>
Cuts are found with ffmpeg's scene score; each tile shows the shot number and its start time.
"""
import sys, subprocess, re, io
from PIL import Image, ImageDraw

src, out = sys.argv[1], sys.argv[2]
dur = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                     "-of", "csv=p=0", src]))
log = subprocess.run(["ffmpeg", "-v", "info", "-i", src, "-vf", "select='gt(scene,0.2)',showinfo",
                      "-an", "-f", "null", "-"], capture_output=True, text=True).stderr
cuts = [0.0] + [float(x) for x in re.findall(r"pts_time:([0-9.]+)", log)] + [dur]
shots = [(a, b) for a, b in zip(cuts, cuts[1:]) if b - a > 0.2]

tiles = []
for i, (a, b) in enumerate(shots, 1):
    png = subprocess.run(["ffmpeg", "-v", "error", "-ss", str((a + b) / 2), "-i", src, "-frames:v", "1",
                          "-vf", "scale=216:384", "-f", "image2pipe", "-c:v", "png", "-"],
                         capture_output=True).stdout
    im =Image.open(io.BytesIO(png)).convert("RGB")
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 104, 24], fill="black")
    d.text((5, 6), f"{i}  {a:.1f}s", fill=(255, 200, 40))
    tiles.append(im)

cols = 9
rows = (len(tiles) + cols - 1) // cols
sheet = Image.new("RGB", (216 * cols, 384 * rows), "white")
for i, im in enumerate(tiles):
    sheet.paste(im, ((i % cols) * 216, (i // cols) * 384))
sheet.save(out, quality=88)
print(f"{len(shots)} shots, {dur:.1f}s -> {out}")
