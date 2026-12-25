"""Runs Claude jobs for ReelAgent Studio, one at a time, on this Mac, with the agent's Claude plan.

A job is `claude -p` started in the ReelAgent skill folder, with the listing folder added, a short set
of studio rules, and a fixed list of allowed tools; anything else is refused without asking. No MCP
servers are loaded (so no messages, no posting). Progress is read live from Claude's stream-json output.

Needs the `claude` command (Claude Code; see the README); without it a job fails with a plain message.
Jobs are kept in studio/jobs/<id>.json (state) and <id>.log (Claude's raw output), so the list
survives a restart. A job that was running when the server stopped is marked as interrupted.
"""
import datetime as dt
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import config  # noqa: E402

SKILL = config.SKILL
NOTES = os.path.join(SKILL, "review-room", "notes")
DIR = os.path.join(HERE, "jobs")
BUDGET_USD = 10          # per job, at pay-per-use prices; a runaway job stops here

ALLOWED = [
    "Read", "Edit", "Write", "Glob", "Grep", "Skill", "WebFetch", "WebSearch", "TodoWrite",
    "Bash(ls:*)", "Bash(cp:*)", "Bash(mkdir:*)", "Bash(ffmpeg:*)", "Bash(ffprobe:*)",
    "Bash(.venv/bin/python -I scripts/build.py:*)", "Bash(.venv/bin/python -I scripts/cover.py:*)",
    "Bash(.venv/bin/python -I scripts/posts.py:*)", "Bash(.venv/bin/python -I scripts/talkthrough.py:*)",
    "Bash(.venv/bin/python -I scripts/talkinghead.py:*)", "Bash(.venv/bin/python -I scripts/final_sheet.py:*)",
    "Bash(python3 -I scripts/cost.py:*)", "Bash(python3 -I scripts/transcribe.py:*)",
    "Bash(bash scripts/sheets.sh:*)",
]

RULES = """You are running unattended inside ReelAgent Studio, the agent's listing studio on their Mac.
Nobody can answer questions during this job: make the sensible choice, and say what you assumed at the end.
- Follow the ReelAgent skill: read SKILL.md in the current folder first (and ADVANCED.md if needed).
- Never post, publish, upload or send anything, and never change anything outside this Mac.
- Never delete, move or overwrite original clips, and keep earlier finished videos: when you re-render,
  first copy the reviewed version the way the skill says (v1, v2 …).
- Work only in the listing folder and this skill folder.
- To change how the studio looks ("make my studio dark with gold"), follow SKILL.md's "Studio look".
- If the request can't be done with the tools you have (for example it needs Instagram's Edits app or
  a browser, or a tool is refused), stop and say plainly what the agent should do instead (usually: ask
  Claude in the Claude app).
- End with two or three plain sentences: what changed, and the file name of any new video."""

Q = queue.Queue()
LOCK = threading.Lock()
JOBS = {}
PROCS = {}


def now():
    return dt.datetime.now().isoformat(timespec="seconds")


def save(job):
    os.makedirs(DIR, exist_ok=True)
    tmp = os.path.join(DIR, job["id"] + ".json.tmp")
    with open(tmp, "w") as fh:
        json.dump(job, fh, indent=1)
    os.replace(tmp, os.path.join(DIR, job["id"] + ".json"))


def load_all():
    os.makedirs(DIR, exist_ok=True)
    for f in os.listdir(DIR):
        if f.endswith(".json"):
            try:
                with open(os.path.join(DIR, f)) as fh:
                    j = json.load(fh)
            except (OSError, ValueError):
                continue
            if not isinstance(j, dict) or not {"id", "status", "created"} <= j.keys():
                continue                                  # a damaged file never stops the studio
            if j["status"] == "running":
                j.update(status="interrupted", ended=now(), summary="The studio stopped while this job was running.")
                save(j)
            JOBS[j["id"]] = j


def listing_names():
    root = config.listings_dir()
    if not os.path.isdir(root):
        return []
    return [d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d)) and not d.startswith((".", "_"))]


def norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def guess_listing(text):
    """A listing named in the request ("make the reel for bee cave" -> "Bee Cave Listing")."""
    t = norm(text)
    hits = []
    for n in listing_names():
        k = norm(re.sub(r"\b(listing|vo)\b", "", n, flags=re.I))
        if len(k) >= 4 and k in t:
            hits.append((100 + len(k), n))
            continue
        # A distinctive word of the name is enough: "caption maplewood" -> "2406 Maplewood Pl".
        words = set(re.findall(r"[a-z]+", text.lower()))
        for w in re.findall(r"[a-z]+", n.lower()):
            if len(w) >= 5 and w not in GENERIC and w in words:
                hits.append((len(w), n))
    return max(hits)[1] if hits else None


GENERIC = {"listing", "model", "talking", "starter", "walkthrough", "ridge", "creek", "court", "drive",
           "place", "street", "south", "north", "house", "homes"}


def notes_file(listing, video):
    return os.path.join(NOTES, re.sub(r"[^A-Za-z0-9._-]+", "_", f"{listing}/{video}") + ".json")


def add(kind, prompt=None, listing=None, video=None):
    if listing and listing not in listing_names():
        raise ValueError("no such listing")
    if kind == "notes":
        f = notes_file(listing, video)
        try:
            with open(f) as fh:
                open_notes = [n for n in json.load(fh) if n.get("status") == "open"]
        except (OSError, ValueError):
            open_notes = []
        if not open_notes:
            raise ValueError("no open notes on this video")
        title = f"Apply {len(open_notes)} note{'s' if len(open_notes) != 1 else ''}"
        prompt = (f'Apply the agent\'s open notes on "{video}" in the listing folder {os.path.join(config.listings_dir(), listing)}.\n'
                  f"The notes are in {f} (the Review Room format the skill describes: work on the ones with "
                  f'"status": "open"). Follow the skill\'s "Apply their notes" steps. The Review Room server '
                  "may not be running, so mark each note resolved by editing that JSON file directly: set "
                  '"status" to "resolved" and add a short "reply" saying what changed.')
    else:
        prompt = (prompt or "").strip()
        if not prompt:
            raise ValueError("empty request")
        listing = listing or guess_listing(prompt)
        title = prompt if len(prompt) <= 80 else prompt[:77] + "…"
        if listing:
            prompt += f"\n\n(The listing folder is {os.path.join(config.listings_dir(), listing)}.)"
    job = {"id": uuid.uuid4().hex[:10], "kind": kind, "title": title, "listing": listing, "video": video,
           "prompt": prompt, "status": "queued", "created": now(), "started": None, "ended": None,
           "steps": [], "summary": None, "cost": None, "denied": [], "session": str(uuid.uuid4()),
           "new_videos": []}
    with LOCK:
        JOBS[job["id"]] = job
        save(job)
    Q.put(job["id"])
    return job


def cancel(job_id):
    with LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise ValueError("no such job")
        if job["status"] == "queued":
            job.update(status="cancelled", ended=now())
            save(job)
        elif job["status"] == "running" and job_id in PROCS:
            job["cancelling"] = True
            PROCS[job_id].terminate()
    return job


def listing_videos(listing):
    if not listing:
        return set()
    folder = os.path.join(config.listings_dir(), listing)
    if not os.path.isdir(folder):
        return set()
    return {f for f in os.listdir(folder) if f.lower().endswith((".mp4", ".mov", ".m4v"))}


def step_text(block):
    """A short, plain line for one tool call."""
    name, inp = block.get("name", ""), block.get("input") or {}
    base = lambda p: os.path.basename(str(p or "")) or "a file"
    if name == "Read":
        return f"Reading {base(inp.get('file_path'))}"
    if name in ("Edit", "Write"):
        return f"Editing {base(inp.get('file_path'))}"
    if name in ("Glob", "Grep"):
        return "Looking through files"
    if name == "Bash":
        d = inp.get("description") or inp.get("command", "")
        return d[:90]
    if name == "TodoWrite":
        return "Planning the steps"
    if name in ("WebFetch", "WebSearch"):
        return "Looking something up online"
    if name == "Skill":
        return f"Using the {inp.get('skill', '')} skill"
    return name


SIGN_IN = ("The claude command isn't signed in yet. Sign in once: open Terminal, type claude, press Return "
           "and follow the prompts (log in with your Claude account). Then try again here.")
MISSING = ("The claude command isn't installed on this Mac, so the studio can't run jobs. Install it "
           "from claude.com/claude-code, sign in once by running claude in Terminal, then try again.")


def run(job):
    claude = config.claude_path()
    if not claude:
        with LOCK:
            job.update(status="failed", ended=now(), summary=MISSING)
            save(job)
        return
    before = listing_videos(job["listing"])
    listings = config.listings_dir()
    cmd = [claude, "-p", job["prompt"], "--output-format", "stream-json", "--verbose",
           "--permission-mode", "dontAsk", "--allowedTools", *ALLOWED,
           "--strict-mcp-config", "--append-system-prompt", RULES,
           "--add-dir", listings, "--max-budget-usd", str(BUDGET_USD), "--session-id", job["session"]]
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}  # bill the plan
    log = open(os.path.join(DIR, job["id"] + ".log"), "w")
    with LOCK:
        job.update(status="running", started=now())
        save(job)
    proc = subprocess.Popen(cmd, cwd=SKILL, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, bufsize=1)
    PROCS[job["id"]] = proc
    result = None
    for line in proc.stdout:
        log.write(line)
        try:
            e = json.loads(line)
        except ValueError:
            continue
        with LOCK:
            if e.get("type") == "assistant":
                for b in e["message"].get("content", []):
                    if b.get("type") == "tool_use":
                        job["steps"].append({"at": now(), "text": step_text(b)})
                    elif b.get("type") == "text" and b.get("text", "").strip():
                        job["said"] = b["text"].strip()[:600]
                save(job)
            elif e.get("type") == "result":
                result = e
    proc.wait()
    log.close()
    PROCS.pop(job["id"], None)
    with LOCK:
        if result:
            job["cost"] = result.get("total_cost_usd")
            job["summary"] = (result.get("result") or "").strip() or job.get("said")
            job["denied"] = [step_text({"name": d.get("tool_name"), "input": d.get("tool_input")})
                             for d in result.get("permission_denials") or []]
            ok = result.get("subtype") == "success" and not result.get("is_error")
            job["status"] = "done" if ok else "failed"
            if result.get("subtype") == "error_max_budget_usd":
                job["summary"] = f"Stopped at the ${BUDGET_USD} limit for one job. " + (job.get("said") or "")
        else:
            job["status"] = "failed"
            job["summary"] = job.get("said") or "Claude stopped without a result. The log is in studio/jobs."
        if job["status"] == "failed" and re.search(r"/login|not logged in|log ?in|authenticat|api key",
                                                    job["summary"] or "", re.I):
            job["summary"] = SIGN_IN
        if job.pop("cancelling", False):
            job["status"] = "cancelled"
        job["ended"] = now()
        job["new_videos"] = sorted(listing_videos(job["listing"]) - before)
        save(job)
    after_job(job)


def after_job(job):
    """A new video means there is something to review; and the listing's cost is now higher."""
    if not job["listing"]:
        return
    try:
        import build_data
        if job["new_videos"] and job["status"] == "done":
            build_data.write_state(job["listing"], {"status": "review"})
        subprocess.run(["python3", "-I", os.path.join(SKILL, "scripts", "cost.py"),
                        os.path.join(config.listings_dir(), job["listing"])], capture_output=True, timeout=120)
    except Exception:
        pass


def worker():
    while True:
        job_id = Q.get()
        job = JOBS.get(job_id)
        if not job or job["status"] != "queued":
            continue
        try:
            run(job)
        except Exception as e:
            with LOCK:
                job.update(status="failed", ended=now(), summary=f"The job could not start: {e}")
                save(job)


def listing_jobs():
    with LOCK:
        return sorted(JOBS.values(), key=lambda j: j["created"], reverse=True)[:40]


def start():
    load_all()
    for j in sorted(JOBS.values(), key=lambda j: j["created"]):
        if j["status"] == "queued":
            Q.put(j["id"])
    threading.Thread(target=worker, daemon=True).start()
