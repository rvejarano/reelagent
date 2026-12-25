"""Studio looks: the six that ship, plus any the agent asked Claude to make.

A custom look is custom-looks/<id>.json in the skill folder (SKILL.md "Studio look" says how Claude
writes one):
  {"name": "Gold night", "note": "Dark with gold.", "swatches": ["#0b0b0f", "#1a1a22", "#d4af37"],
   "base": "night", "vars": {"--accent": "#d4af37", "--on-accent": "#1a1405", ...}}
"base" is one of the six; the page uses its fonts and shapes and the custom look only changes the
variables it lists. The server turns each file into a CSS block, keeping only known variable names and
refusing anything that could break the page or load something from the web.
"""
import json
import os
import re

import config

BUILTIN = ["night", "sky", "editorial", "plain", "darkroom", "poster"]
DEFAULT = "night"
VARS = {
    "--bg", "--glass", "--glass-2", "--edge", "--fill", "--fill-2", "--ink", "--soft", "--faint",
    "--accent", "--on-accent", "--warn", "--shadow", "--hi", "--h1-shadow", "--toast", "--scrim",
    "--scheme", "--pic", "--pic-shadow", "--blur", "--r", "--head",
    "--editing", "--review", "--approved", "--posted", "--footage",
}
ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,29}$")
HEX = re.compile(r"^#[0-9a-fA-F]{3,8}$")
BAD = re.compile(r"url\(|expression|import|[;{}<>\\@]", re.I)


def _value_ok(v):
    return (isinstance(v, str) and 0 < len(v) <= 800 and not BAD.search(v)
            and v.count('"') % 2 == 0 and v.count("'") % 2 == 0)


def custom():
    """Valid custom looks: [{"id": "custom-<id>", "name", "note", "swatches", "base", "vars"}]."""
    out = []
    try:
        files = sorted(os.listdir(config.CUSTOM_LOOKS))
    except OSError:
        return out
    for f in files:
        stem = f[:-5]
        if not f.endswith(".json") or not ID.match(stem):
            continue
        try:
            with open(os.path.join(config.CUSTOM_LOOKS, f)) as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or not isinstance(d.get("vars"), dict):
            continue
        vars_ = {k: v.strip() for k, v in d["vars"].items() if k in VARS and _value_ok(v)}
        if not vars_:
            continue
        sw = [c for c in (d.get("swatches") or []) if isinstance(c, str) and HEX.match(c)][:3]
        out.append({"id": "custom-" + stem, "name": str(d.get("name") or stem)[:40],
                    "note": str(d.get("note") or "")[:160], "swatches": sw,
                    "base": d.get("base") if d.get("base") in BUILTIN else DEFAULT, "vars": vars_})
    return out


def css():
    return "\n".join(
        f'[data-look="{c["id"]}"]{{' + "".join(f"{k}:{v};" for k, v in c["vars"].items()) + "}"
        for c in custom()) + "\n"


def boot():
    """What the page needs before it draws: the saved look and the base of each custom look."""
    cs = custom()
    ids = set(BUILTIN) | {c["id"] for c in cs}
    saved = config.settings().get("studio_look")
    return {"look": saved if saved in ids else DEFAULT, "saved": saved in ids,
            "bases": {c["id"]: c["base"] for c in cs}}


def choose(look):
    if look not in set(BUILTIN) | {c["id"] for c in custom()}:
        raise ValueError("no such look")
    config.save_setting("studio_look", look)
    return boot()
