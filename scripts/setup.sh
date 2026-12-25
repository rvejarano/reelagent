#!/bin/bash
# One-time setup, safe to run again:
#   bash scripts/setup.sh
# Installs ffmpeg and whisper.cpp with Homebrew if they're missing, makes a Python environment in this
# folder (OpenCV, numpy, Pillow), builds the HDR tool, and downloads the Montserrat font and the speech
# model (about 470 MB). Everything runs on this Mac.
set -e
SKILL="$(cd "$(dirname "$0")/.." && pwd)"
export HOMEBREW_NO_ASK=1 HOMEBREW_NO_ENV_HINTS=1 PIP_DISABLE_PIP_VERSION_CHECK=1
stop() { echo; echo "Setup stopped: $1"; exit 1; }

# ---- what this Mac needs first ----
[ "$(uname)" = Darwin ] || stop "RV Studio needs a Mac. It uses Apple's video tools."
[ "$(uname -m)" = arm64 ] || [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] \
  || stop "RV Studio needs a Mac with Apple silicon (M1 or newer)."
command -v avconvert >/dev/null || stop "avconvert is missing. It comes with macOS; update macOS and try again."
xcode-select -p >/dev/null 2>&1 && command -v swiftc >/dev/null \
  || stop "Apple's Command Line Tools are missing. Run  xcode-select --install , click Install, then run this again."
[ -x /opt/homebrew/bin/brew ] && export PATH="/opt/homebrew/bin:$PATH"
if ! command -v ffmpeg >/dev/null || ! command -v whisper-cli >/dev/null; then
  command -v brew >/dev/null || stop "Homebrew is missing. Install it from https://brew.sh, then run this again."
  command -v ffmpeg >/dev/null || { echo "Installing ffmpeg..."; brew install ffmpeg; }
  command -v whisper-cli >/dev/null || { echo "Installing whisper.cpp..."; brew install whisper-cpp; }
fi

# ---- Python tools ----
PY="$(command -v python3.13 || command -v python3.12 || command -v python3)"
echo "Setting up the photo tools (1-2 minutes; nothing shows while it works)..."
[ -x "$SKILL/.venv/bin/python" ] || "$PY" -m venv "$SKILL/.venv"
"$SKILL/.venv/bin/pip" install -q --upgrade pip
"$SKILL/.venv/bin/pip" install -q numpy opencv-python-headless pillow

# ---- HDR tool: cuts and grades with Apple's video engine, so the iPhone's Dolby Vision is kept ----
echo "Building the HDR tool (about a minute)..."
mkdir -p "$SKILL/bin"
swiftc -O -suppress-warnings -o "$SKILL/bin/assemble" "$SKILL/scripts/assemble.swift"

# ---- downloads: each one lands under a temporary name first, so a dropped connection never leaves half a file ----
get() { # url, destination
  [ -s "$2" ] && return 0
  mkdir -p "$(dirname "$2")"
  curl -#L --fail -o "$2.part" "$1" || { rm -f "$2.part"; stop "couldn't download $(basename "$2"). Check the internet connection and run this again."; }
  mv "$2.part" "$2"
}
echo "Downloading the font and the speech model (about 470 MB, once)..."
get "https://github.com/google/fonts/raw/main/ofl/montserrat/Montserrat%5Bwght%5D.ttf" "$SKILL/assets/fonts/Montserrat-VariableFont_wght.ttf"
get "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.bin" "$SKILL/assets/models/ggml-small.bin"
get "https://huggingface.co/ggml-org/whisper-vad/resolve/main/ggml-silero-v5.1.2.bin" "$SKILL/assets/models/ggml-silero-v5.1.2.bin"

mkdir -p "$HOME/Movies/Listings"
"$SKILL/.venv/bin/python" -c "import cv2, numpy, PIL; print('Ready: OpenCV', cv2.__version__)"
echo "Put each home's clips in its own folder in Movies > Listings, then ask Claude to edit it."
