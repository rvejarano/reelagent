"""What Claude used to make each listing video, read from Claude Code's own session logs.

  python cost.py "<Listing folder>"        one listing: prints it, writes <Listing>/cost.json
  python cost.py --all "<Listings folder>"  every listing folder in it, as a table

How it works: every Claude Code session is logged in ~/.claude/projects (one .jsonl per session, with
the tokens of every reply). Each reply is charged to the listing the session was working on at that
moment: the last listing folder a command or file touched, or the one the agent named in their
message. Prices are Anthropic's pay-per-use list prices; on a Claude plan the same work is included
in the subscription and not billed. Rendering, Whisper and ffmpeg run on the Mac and cost nothing.

Stdlib only, so it runs with any python3 (-I is fine).
"""
import datetime as dt
import glob
import json
import os
import re
import sys

LOGS = os.path.expanduser("~/.claude/projects")
# Sessions never to charge to a listing (tests, building tools): one session id per line, # for comments.
IGNORE_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cost-ignore.txt")
HOME = os.path.expanduser("~")

# $ per million tokens: input, output, cache read. Cache writes are 1.25x input (5 min) and 2x (1 h).
# From platform.claude.com/docs/en/about-claude/pricing (December 2026). Update them when prices change.
PRICES = {
    "claude-opus-5-6": (4.00, 20.00, 0.20),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-opus-5": (5.00, 25.00, 0.50),
    "claude-opus-4-8": (5.00, 25.00, 0.50),
    "claude-opus-4-7": (5.00, 25.00, 0.50),
    "claude-opus-4-6": (5.00, 25.00, 0.50),
    "claude-sonnet-5-6": (2.00, 10.00, 0.10),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-sonnet-5": (2.00, 10.00, 0.20),
    "claude-sonnet-4-6": (3.00, 15.00, 0.30),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),      # 5x this for prompts over 100K tokens, see price()
    "claude-haiku-4-5": (1.00, 5.00, 0.10),
    "claude-fable-5-2": (8.00, 40.00, 0.20),
    "claude-fable-5-1": (10.00, 50.00, 0.25),
    "claude-fable-5": (10.00, 50.00, 1.00),
}
WEB_SEARCH = 0.01          # $ per search
ACTIVE_GAP = 10 * 60       # gaps longer than this count as waiting for the agent, not work
FOLLOW_UP = 15 * 60        # a turn that names no listing and touches none, this soon after one that did,
                           # is a follow-up ("where is it?") and counts toward the same listing
GENERIC = {"listing", "talking", "model", "ridge", "creek", "street", "drive", "court", "place", "road",
           "trail", "austin", "walkthrough", "final", "house", "homes", "test", "tests", "phone", "drone",
           "video", "videos", "clips", "shots", "reels"}


def price(model, u):
    p = PRICES.get(re.sub(r"-\d{8}$", "", model or ""))
    if not p:
        return None
    inp, out, read = p
    if (model or "").startswith("claude-haiku-5-5"):
        prompt = sum(u.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        if prompt > 100_000:
            inp, out, read = inp * 5, out * 5, read * 5
    cc = u.get("cache_creation") or {}
    w5 = cc.get("ephemeral_5m_input_tokens")
    w1 = cc.get("ephemeral_1h_input_tokens")
    if w5 is None and w1 is None:
        w5, w1 = u.get("cache_creation_input_tokens", 0), 0
    usd = (u.get("input_tokens", 0) * inp + u.get("output_tokens", 0) * out
           + u.get("cache_read_input_tokens", 0) * read
           + (w5 or 0) * inp * 1.25 + (w1 or 0) * inp * 2) / 1e6
    if u.get("speed") == "fast":
        usd *= 2
    usd += ((u.get("server_tool_use") or {}).get("web_search_requests", 0) or 0) * WEB_SEARCH
    return usd


def norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def strings(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from strings(v)


class Matcher:
    """Finds which listing folder a piece of text points at."""

    def __init__(self, root):
        self.root = os.path.realpath(root)
        self.tilde = "~" + self.root[len(HOME):] if self.root.startswith(HOME) else None
        self.names = sorted(d for d in os.listdir(self.root)
                            if os.path.isdir(os.path.join(self.root, d)) and not d.startswith((".", "_")))
        self.loose = {norm(n): n for n in self.names if len(norm(n)) >= 4}
        # Also the street name of an address folder ("Maplewood" for "2406 Maplewood Pl"), if no other folder
        # has it. Only addresses: a plain word from "Talk-through test" would match everyday speech.
        words = {}
        for n in self.names:
            if not re.match(r"\d+\s", n):
                continue
            for w in set(re.findall(r"[a-z]{5,}", n.lower())) - GENERIC:
                words.setdefault(w, []).append(n)
        self.words = {w: ns[0] for w, ns in words.items() if len(ns) == 1}

    def in_path(self, text, cwd):
        """Last listing a command or file path points at, by position in the text."""
        best, pos = None, -1
        for n in self.names:
            forms = [n, n.replace(" ", "\\ ")]
            pats = []
            for f in forms:
                pats += [f"{self.root}/{f}"] + ([f"{self.tilde}/{f}"] if self.tilde else [])
                if cwd == self.root:                      # relative to the Listings folder
                    pats += [f'"{f}"', f"'{f}'", f'"{f}/', f"'{f}/", f" {f}/"]
            for p in pats:
                i = text.rfind(p)
                if i > pos:
                    best, pos = n, i
        return best

    def in_words(self, text):
        """A listing the agent named in their own message ("edit the bee cave listing")."""
        t = norm(text)
        hits = [(t.rfind(k), n) for k, n in self.loose.items() if k in t]
        if hits:
            return max(hits)[1]
        low = text.lower()
        hits = [(m.start(), self.words[m.group()]) for m in re.finditer(r"[a-z]+", low) if m.group() in self.words]
        return max(hits)[1] if hits else None

    def from_cwd(self, cwd):
        if cwd and cwd.startswith(self.root + "/"):
            return cwd[len(self.root) + 1:].split("/")[0]
        return None


def stamp(r):
    try:
        return dt.datetime.fromisoformat(r["timestamp"].replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def scan(root, only=None):
    """Charge every Claude reply in every session log to a listing. Returns {listing: totals}."""
    m = Matcher(root)
    key = m.root.encode()
    want = only.encode() if only else None
    seen = set()
    out = {}
    try:
        with open(IGNORE_FILE) as fh:
            ignore = {ln.split("#")[0].strip() for ln in fh} - {""}
    except OSError:
        ignore = set()
    for path in glob.glob(os.path.join(LOGS, "**", "*.jsonl"), recursive=True):
        if os.path.basename(path)[:-6] in ignore:
            continue
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError:
            continue
        if key not in data and not (m.tilde and m.tilde.encode() in data):
            continue
        if want and want not in data and norm(only).encode() not in data.lower():
            continue
        # Charge turn by turn: one turn is the agent's message plus every reply until their next one. A turn
        # counts toward a listing only if the agent named it or Claude touched its folder during that turn
        # (or the session runs inside the listing's folder), so a chat about something else costs it nothing.
        turn = []                      # [(listing at that moment or None, record, time)]
        named, asked, current = None, False, None
        prev = [None, None]            # listing of the last turn that named or touched one, its last reply time

        def close():
            if not turn:
                return
            first = next((w for w, _, _ in turn if w), None)
            fallback = named or first or home_of(turn)
            start = next((t for _, _, t in turn if t), None)
            if fallback:
                prev[0] = fallback
            elif prev[0] and start and prev[1] and start - prev[1] < FOLLOW_UP:
                fallback = prev[0]     # one follow-up only: prev is cleared below, so it can't chain on
                prev[0] = None
            else:
                prev[0] = None
            prev[1] = max((t for _, _, t in turn if t), default=prev[1])
            if asked and fallback:
                out.setdefault(fallback, new())["asks"] += 1
            for who, r, t in turn:
                charge(out, who or fallback, r, t, path, m)

        for line in data.splitlines():
            if b'"type":"assistant"' not in line and b'"type":"user"' not in line:
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            msg, cwd = r.get("message") or {}, r.get("cwd")
            content = msg.get("content")
            if r.get("type") == "user":
                if r.get("isMeta") or r.get("isCompactSummary"):   # skill text, context summaries
                    continue
                texts = [content] if isinstance(content, str) else \
                    [b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text"]
                said = " ".join(texts)
                if not said.strip():                             # tool results stay in the turn
                    continue
                close()
                turn, asked = [], not said.lstrip().startswith("<")   # "<...>" are app notes, not the agent
                named = (m.in_path(said, cwd) or m.in_words(said)) if asked else None
                current = named
                continue
            for b in content or []:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    for s in strings(b.get("input")):
                        hit = m.in_path(s, cwd)
                        if hit:
                            current = hit
            mid = msg.get("id") or r.get("requestId") or r.get("uuid")
            if mid in seen or msg.get("model") == "<synthetic>":   # synthetic: app notices, no tokens
                continue
            seen.add(mid)
            r["_home"] = m.from_cwd(cwd)
            turn.append((current, r, stamp(r)))
        close()
    return out


def home_of(turn):
    """The listing whose folder the session itself runs in, if any."""
    return next((r.get("_home") for _, r, _ in turn if r.get("_home")), None)


def charge(out, who, r, t, path, m):
    if not who or who not in m.names:
        return
    msg = r.get("message") or {}
    usd = price(msg.get("model"), msg.get("usage") or {})
    tot = out.setdefault(who, new())
    if usd is None:
        tot["unknown"].add(msg.get("model"))
        return
    tot["usd"] += usd
    tot["replies"] += 1
    tot["times"].append(t)
    mod = tot["models"].setdefault(msg.get("model"), {"usd": 0.0, "replies": 0})
    mod["usd"] += usd
    mod["replies"] += 1
    sess = tot["sessions"].setdefault(r.get("sessionId") or os.path.basename(path), [0.0, None, None])
    sess[0] += usd
    if t:
        sess[1] = min(sess[1] or t, t)
        sess[2] = max(sess[2] or t, t)


def new():
    return {"usd": 0.0, "replies": 0, "asks": 0, "times": [], "models": {}, "sessions": {}, "unknown": set()}


def minutes(times):
    ts = sorted(t for t in times if t)
    return sum(min(b - a, ACTIVE_GAP) for a, b in zip(ts, ts[1:])) / 60


def day(t):
    return dt.datetime.fromtimestamp(t).strftime("%Y-%m-%d") if t else None


def report(folder, tot):
    rec = {
        "listing": os.path.basename(folder),
        "updated": dt.datetime.now().isoformat(timespec="seconds"),
        "claude_usd": round(tot["usd"], 2),
        "working_minutes": round(minutes(tot["times"])),
        "your_requests": tot["asks"],
        "claude_replies": tot["replies"],
        "by_model": {k: round(v["usd"], 2) for k, v in tot["models"].items()},
        "sessions": [{"id": k, "usd": round(v[0], 2), "from": day(v[1]), "to": day(v[2])}
                     for k, v in sorted(tot["sessions"].items(), key=lambda kv: kv[1][1] or 0)],
        "note": "Anthropic pay-per-use list price for the Claude work on this listing. On a Claude plan it "
                "is included, not billed. Rendering and transcription run free on the Mac.",
    }
    if tot["unknown"]:
        rec["models_without_a_price"] = sorted(str(x) for x in tot["unknown"])
    return rec


def main(argv):
    if len(argv) >= 2 and argv[0] == "--all":
        root = os.path.realpath(os.path.expanduser(argv[1]))
        res = scan(root)
        rows = [(report(os.path.join(root, n), t), n) for n, t in res.items() if t["replies"]]
        rows.sort(key=lambda r: -r[0]["claude_usd"])
        print(f"{'Listing':34} {'Claude':>8} {'Work':>8} {'Asks':>5}")
        for rec, n in rows:
            with open(os.path.join(root, n, "cost.json"), "w") as fh:
                json.dump(rec, fh, indent=1)
            print(f"{n[:34]:34} {'$%.2f' % rec['claude_usd']:>8} {rec['working_minutes']:>5} min {rec['your_requests']:>5}")
        if rows:
            total = sum(r[0]["claude_usd"] for r in rows)
            print(f"\n{len(rows)} listings, ${total:.2f} in all, ${total / len(rows):.2f} average "
                  "(list price; included in a Claude plan)")
        return
    if not argv:
        sys.exit(__doc__)
    folder = os.path.realpath(os.path.expanduser(argv[0]))
    name = os.path.basename(folder)
    tot = scan(os.path.dirname(folder), only=name).get(name)
    if not tot or not tot["replies"]:
        print(f"cost: no Claude work found for {name} yet")
        return
    rec = report(folder, tot)
    with open(os.path.join(folder, "cost.json"), "w") as fh:
        json.dump(rec, fh, indent=1)
    print(f"cost: {name}: ${rec['claude_usd']:.2f} of Claude work (list price, included in the plan), "
          f"about {rec['working_minutes']} min over {len(rec['sessions'])} session(s), "
          f"{rec['your_requests']} request(s) from you")


if __name__ == "__main__":
    main(sys.argv[1:])
