#!/bin/bash
# Download listing photos into <Property>/Photos/01.jpg, 02.jpg, ... in the order given.
# Usage: bash photos.sh "<Property>" < urls.txt      (one image URL per line, MLS order)
# Only run after the agent confirmed they have the listing agent's permission to use the photos.
set -e
DIR="$1/Photos"
mkdir -p "$DIR"
n=0
while IFS= read -r url; do
  [ -z "$url" ] && continue
  n=$((n + 1))
  out="$DIR/$(printf '%02d' "$n").jpg"
  curl -sSL --fail -o "$out.tmp" "$url"
  # MLS CDNs sometimes serve webp/png under a .jpg URL: normalise to jpg so the post script can read it
  ffmpeg -v error -y -i "$out.tmp" -q:v 2 "$out" && rm -f "$out.tmp"
done
echo "$n photos -> $DIR"
