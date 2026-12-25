"""Word-by-word transcript of a clip with Whisper, for captions and talk-through tours.

Usage: python transcribe.py <clip> [--lang en|es|auto] [--out words.json]
Prints (or writes) {"text": "...", "lang": "en", "words": [{"w": "This", "start": 0.42, "end": 0.61}, ...]}

Runs fully on the Mac: whisper-cpp (Homebrew) with the multilingual "small" model that setup.sh
downloads to assets/models/ once (~470 MB), so English and Spanish both work, plus the Silero voice
detector (~1 MB). Without the detector, Whisper's word times drift by seconds (a 6 s line came out
stamped from 0 to 8 s); with it they land within ~0.05 s of the real speech. Numbers come out as
digits ("3 1/2 million"): tidy them when writing captions. Apple's built-in
recogniser was tested first (scripts/transcribe.swift): on this Mac it only worked through Apple's
servers and misheard listing words ("gates" -> "skates"), so Whisper is the default.
"""
import json, os, re, shutil, subprocess, sys, tempfile

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL = os.path.join(SKILL, "assets", "models", "ggml-small.bin")
VAD = os.path.join(SKILL, "assets", "models", "ggml-silero-v5.1.2.bin")

def whisper_bin():
    for name in ("whisper-cli", "whisper-cpp"):
        path = shutil.which(name) or (f"/opt/homebrew/bin/{name}" if os.path.exists(f"/opt/homebrew/bin/{name}") else None)
        if path:
            return path
    sys.exit("whisper-cli missing: run scripts/setup.sh (it installs whisper-cpp with Homebrew)")

FILLER_PROMPT = {"en": "Um, so, uh, I mean, like, um, you know, uh.", "es": "Eh, este, pues, o sea, mm."}

def transcribe(clip, lang="en", fillers=False):
    """fillers=True asks Whisper to write out um/uh (it drops them by default), for cutting them."""
    for m in (MODEL, VAD):
        if not os.path.exists(m):
            sys.exit(f"speech model missing ({m}): run scripts/setup.sh")
    with tempfile.TemporaryDirectory() as tmp:
        wav = os.path.join(tmp, "a.wav")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", clip, "-vn", "-ar", "16000", "-ac", "1", wav], check=True)
        base = os.path.join(tmp, "out")
        # -ml 1 -sow: one segment per word, split on word boundaries, each with its own start/end
        subprocess.run([whisper_bin(), "-m", MODEL, "-f", wav, "-l", lang, "--vad", "-vm", VAD,
                        "-ml", "1", "-sow", "-oj", "-of", base, "-np"]
                       + (["--prompt", FILLER_PROMPT.get(lang, FILLER_PROMPT["en"]), "--carry-initial-prompt"] if fillers else []),
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        data = json.load(open(base + ".json"))
    words = []
    for seg in data.get("transcription", []):
        w = seg["text"].strip()
        if not w or re.fullmatch(r"\[.*\]|\(.*\)", w):         # [Music], (upbeat music) and the like
            continue
        words.append({"w": w, "start": seg["offsets"]["from"] / 1000, "end": seg["offsets"]["to"] / 1000})
    return {"text": " ".join(x["w"] for x in words), "lang": data.get("result", {}).get("language", lang), "words": words}

if __name__ == "__main__":
    args = sys.argv[1:]
    lang = args[args.index("--lang") + 1] if "--lang" in args else "en"
    out = args[args.index("--out") + 1] if "--out" in args else None
    result = transcribe(args[0], lang)
    text = json.dumps(result, indent=1, ensure_ascii=False)
    if out:
        open(out, "w").write(text)
    else:
        print(text)
