#!/bin/bash
# Contact sheets for sorting footage, and a check sheet for a finished Reel.
#   sheets.sh <project_dir>           -> _work/sheets/phone_grid.jpg (one middle frame per phone clip,
#                                        12 per row, order in phone_order.txt) and drone_<name>.jpg strips
#   sheets.sh <project_dir> --final   -> Previews/final_sheet.jpg (one frame per shot of the final Reel,
#                                        numbered, with its start time)
set -e
PROJ="$(cd "$1" && pwd)"
SKILL="$(cd "$(dirname "$0")/.." && pwd)"

if [ "$2" = "--final" ]; then
  FINAL=$(ls "$PROJ"/*" - FINAL.mp4" | head -1)
  mkdir -p "$PROJ/Previews"
  "$SKILL/.venv/bin/python" -I "$SKILL/scripts/final_sheet.py" "$FINAL" "$PROJ/Previews/final_sheet.jpg"
  exit 0
fi

OUT="$PROJ/_work/sheets"
rm -rf "$OUT/mid"
mkdir -p "$OUT/mid"
cd "$PROJ/Phone Shots"
ls | grep -iE '\.(mov|mp4|m4v)$' | sort > "$OUT/phone_order.txt"
i=0
while IFS= read -r f; do
  i=$((i+1))
  d=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$f")
  ffmpeg -v error -y -ss "$(awk -v d="$d" 'BEGIN{printf "%.3f", d/2}')" -i "$f" -frames:v 1 -vf scale=180:-2 "$OUT/mid/$(printf %03d $i).jpg" </dev/null
done < "$OUT/phone_order.txt"
ffmpeg -v error -y -framerate 1 -i "$OUT/mid/%03d.jpg" -vf "tile=12x$(( (i+11)/12 )):padding=4:color=white" -frames:v 1 "$OUT/phone_grid.jpg"
n=0
if [ -d "$PROJ/Drone Clips" ]; then
  cd "$PROJ/Drone Clips"
  for f in *; do
    echo "$f" | grep -qiE '\.(mov|mp4)$' || continue
    n=$((n+1))
    d=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$f")
    ffmpeg -v error -y -i "$f" -vf "fps=$(awk -v d="$d" 'BEGIN{printf "%.4f", 12/d}'),scale=200:-2,tile=12x1:padding=3" -frames:v 1 "$OUT/drone_${f%.*}.jpg" </dev/null
  done
fi
echo "$i phone clips -> $OUT/phone_grid.jpg (row-major, see phone_order.txt); $n drone strips in $OUT"
