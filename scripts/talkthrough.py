"""Turn a talk-through tour plan into edit.json shots, trimmed to the spoken words.

Usage: python talkthrough.py <listing> plan.json
  plan.json: {"title": "...", "lines": [{"clip": "IMG_3220", "say": "This is a brand new home"}, ...]}
  Optional "captions": "pop" | "single" (ask the agent first; see SKILL.md).
  Optional "spell": {"Flugerville": "Pflugerville", "3 1/2 million": "$3.5 million"}: fixes for words
  Whisper gets wrong (town, street and subdivision names, numbers). Keys may be several words.
  Optional per line "over": [{"clip": "IMG_3232", "on": "kitchen", "dur": 1.2}, ...]: talk-over. Room
  shots cut in over the agent's voice, each starting as the "on" word is said (or right after the
  previous one); the voice keeps playing from the talking clip underneath.
  The lines are in the order the tour plays. "say" is the opening words of the take to keep; the
  LAST time those words start in the clip is used (agents redo a line until it's right), and the
  take runs to the end of that sentence, or to "until" (a few closing words) when given.

Writes <listing>/edit.json with one shot per line, "audio": true, trimmed from just before the first
word to just after the last, then build.py cuts the Reel as usual. Transcripts are cached in
_work/words/ (scripts/transcribe.py).
"""
import json, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from transcribe import transcribe

LEAD, TAIL = 0.12, 0.25          # breath before the first word and after the last
MAX_WORD = 0.6                   # Whisper stretches a word into the silence around it: cap it

def norm(w):
    return re.sub(r"[^a-z0-9áéíóúñü']", "", w.lower())

def clip_path(listing, clip):
    d = os.path.join(listing, "Phone Shots") if os.path.isdir(os.path.join(listing, "Phone Shots")) else listing
    for name in os.listdir(d):
        if os.path.splitext(name)[0] == os.path.splitext(clip)[0]:
            return os.path.join(d, name)
    sys.exit(f"clip not found: {clip}")

def words_for(listing, clip, lang):
    cache = os.path.join(listing, "_work", "words")
    os.makedirs(cache, exist_ok=True)
    out = os.path.join(cache, os.path.splitext(clip)[0] + ".json")
    if not os.path.exists(out):
        json.dump(transcribe(clip_path(listing, clip), lang), open(out, "w"), ensure_ascii=False)
    return json.load(open(out))["words"]

def find_last(words, phrase):
    """Index of the last place the phrase's words start, matching loosely (case, punctuation)."""
    target = [norm(x) for x in phrase.split()]
    for i in range(len(words) - len(target), -1, -1):
        if [norm(w["w"]) for w in words[i:i + len(target)]] == target:
            return i
    return None

def respell(words, fixes):
    """Apply {"wrong words": "right words"} to a word list, keeping each word's timing and the trailing
    punctuation; a multi-word fix spans the first to the last word it replaces."""
    out, i = [], 0
    rules = [([norm(x) for x in k.split()], v) for k, v in fixes.items()]
    while i < len(words):
        for key, right in rules:
            if key and [norm(w["w"]) for w in words[i:i + len(key)]] == key:
                last = words[i + len(key) - 1]
                tail = re.search(r"[.,!?;:]*$", last["w"]).group()
                parts = right.split()
                step = (last["end"] - words[i]["start"]) / len(parts)
                for n, part in enumerate(parts):
                    out.append({"w": part + (tail if n == len(parts) - 1 else ""),
                                "start": round(words[i]["start"] + n * step, 2),
                                "end": round(words[i]["start"] + (n + 1) * step, 2)})
                i += len(key)
                break
        else:
            out.append(words[i])
            i += 1
    return out

def take(words, line):
    i = find_last(words, line["say"])
    if i is None:
        sys.exit(f'{line["clip"]}: couldn\'t find "{line["say"]}" in: {" ".join(w["w"] for w in words)}')
    if line.get("until"):
        j = find_last(words[i:], line["until"])
        if j is None:
            sys.exit(f'{line["clip"]}: couldn\'t find "{line["until"]}" after "{line["say"]}"')
        j = i + j + len(line["until"].split()) - 1
    else:                                     # to the end of the sentence
        j = i
        while j < len(words) - 1 and not re.search(r"[.!?]$", words[j]["w"]):
            j += 1
    first, last = words[i], words[j]
    start = max(first["start"], first["end"] - MAX_WORD)
    end = min(last["end"], last["start"] + MAX_WORD)
    start, end = max(0.0, start - LEAD), end + TAIL
    kept = [{"w": w["w"], "start": round(max(w["start"], start) - start, 2),
             "end": round(min(w["end"], end, w["start"] + MAX_WORD) - start, 2)} for w in words[i:j + 1]]
    return start, end, " ".join(w["w"] for w in words[i:j + 1]), kept

def over_times(line, kept, dur):
    """Talk-over room shots for a line: each {"clip", "on": word, "dur"} starts as that word is said
    (or right after the previous room shot), default 1.2 s, never past the end of the line."""
    out, t = [], None
    for o in line["over"]:
        at = t if t is not None else min(0.8, dur / 3)
        if o.get("on"):
            i = find_last(kept, o["on"])
            if i is None:
                sys.exit(f'{line["clip"]}: "{o["on"]}" isn\'t in the line: {" ".join(w["w"] for w in kept)}')
            at = kept[i]["start"]
        d = min(o.get("dur", 1.2), dur - at)
        if d > 0.3:
            out.append({"clip": os.path.splitext(o["clip"])[0], "at": round(at, 2), "dur": round(d, 2)})
        t = at + d
    return out

def main():
    listing, plan = os.path.abspath(sys.argv[1]), json.load(open(sys.argv[2]))
    lang = plan.get("lang", "en")
    # the agent's saved spellings (settings.json "spell", grown each time they correct a caption), then this plan's
    settings = os.path.join(os.path.dirname(HERE), "settings.json")
    spell = dict(json.load(open(settings)).get("spell", {})) if os.path.exists(settings) else {}
    spell.update(plan.get("spell", {}))
    shots = []
    for line in plan["lines"]:
        words = words_for(listing, line["clip"], lang)
        start, end, said, kept = take(words, line)
        if spell:
            kept = respell(kept, spell)
            said = " ".join(w["w"] for w in kept)
        shot = {"clip": os.path.splitext(line["clip"])[0], "start": round(start, 2),
                "dur": round(end - start, 2), "audio": True, "said": said, "words": kept}
        if line.get("over"):
            shot["over"] = over_times(line, kept, end - start)
        shots.append(shot)
        print(f'{line["clip"]:<10} {start:5.2f}-{end:5.2f}  {said}')
    edit = {"title": plan["title"], "accent": plan.get("accent", [255, 200, 40]), "shots": shots}
    if plan.get("captions") in ("pop", "single"):
        edit["captions"] = plan["captions"]
    json.dump(edit, open(os.path.join(listing, "edit.json"), "w"), indent=2, ensure_ascii=False)
    print(f"{len(shots)} lines, {sum(s['dur'] for s in shots):.1f}s -> {listing}/edit.json")

if __name__ == "__main__":
    main()
