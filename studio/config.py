"""Where the studio finds things on the agent's Mac, and the one setting it saves (the studio look).

Everything is relative to the ReelAgent skill folder (the folder above studio/), so the same code runs
from ~/.claude/skills/reelagent or from a copy anywhere else.

The Listings folder, in this order: "listings" in settings.json, then $REELAGENT_LISTINGS, then
~/Movies/Listings (what scripts/setup.sh makes). scripts/review.sh uses the same rule.
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
SETTINGS = os.path.join(SKILL, "settings.json")
CUSTOM_LOOKS = os.path.join(SKILL, "custom-looks")      # looks the agent asked Claude for; never shipped
LOCK = threading.Lock()


def settings():
    try:
        with open(SETTINGS) as fh:
            s = json.load(fh)
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def listings_dir():
    p = settings().get("listings") or os.environ.get("REELAGENT_LISTINGS") or "~/Movies/Listings"
    return os.path.realpath(os.path.expanduser(str(p)))


def save_setting(key, value):
    """Change one key in settings.json and keep everything else exactly as it is."""
    with LOCK:
        s = {}
        if os.path.exists(SETTINGS):
            with open(SETTINGS) as fh:
                s = json.load(fh)            # unreadable file: raise, never overwrite the agent's settings
            if not isinstance(s, dict):
                raise ValueError("settings.json isn't a settings file")
        s[key] = value
        tmp = SETTINGS + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(s, fh, indent=2)
        os.replace(tmp, SETTINGS)


def claude_path():
    """The `claude` command the job box runs (Claude Code; see the README)."""
    extra = [os.path.expanduser("~/.local/bin"), "/opt/homebrew/bin", "/usr/local/bin"]
    path = os.pathsep.join([os.environ.get("PATH", "")] + extra)
    return shutil.which("claude", path=path)


_AUTH = {"at": 0, "ok": None}


def claude_signed_in():
    """True / False from `claude auth status`, None if it can't tell. Checked at most once a minute."""
    if time.time() - _AUTH["at"] < 60:
        return _AUTH["ok"]
    ok = None
    c = claude_path()
    if c:
        try:
            r = subprocess.run([c, "auth", "status"], capture_output=True, text=True, timeout=15)
            ok = bool(json.loads(r.stdout).get("loggedIn"))
        except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
            ok = None
    _AUTH.update(at=time.time(), ok=ok)
    return ok


def who():
    """Name, first name, initials and city for the page, from the carousel settings (if asked yet)."""
    s = settings()
    name = str(s.get("agent_name") or "").strip()
    words = re.findall(r"[^\W\d_]+", name)
    return {"name": name, "first": words[0] if words else "",
            "initials": "".join(w[0] for w in words[:2]).upper(), "city": str(s.get("city") or "").strip()}
