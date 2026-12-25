# ReelAgent

**An open-source video editor for real estate agents, run by Claude Code.**

https://github.com/user-attachments/assets/fc8529ea-e8ef-4246-94ec-b92690893236

Put a home's clips in a folder and tell Claude "edit the Oak Street listing". You get back a vertical
Reel of about 20 seconds, with the home's best feature by the second shot.

I'm a real estate agent in Austin who films homes, and I built this with Claude Code. General video
editors don't know what a listing video needs, so I taught Claude the rules I use. The same editing
engine runs in the studio I use for my own work.

## What it makes

- **Listing Reels:** 16–17 quick shots, in a natural and a vivid version. iPhone HDR (Dolby Vision) is kept.
- **Videos where you talk:** an intro in front of the home, a room-by-room tour, or a talking-head
  video with the pauses and "ums" cut. Captions are optional, in English or Spanish.
- **Reel covers**, in four styles or one you copy from a cover you like.
- **Photo carousels and stories**, from the same clips.

## How you use it

- **Ask Claude** in plain words: "edit my listing", "start with the pool", "make a cover".
- **The Studio** is a page on your Mac with every listing, its versions, a posting calendar, and a box
  for asking Claude to make changes.
- **The Review Room** lets you pause a video, pin a note to that moment, swap shots, and say "apply my notes".

It never posts anything. It stops at a finished video.

## What you need

- A Mac with Apple silicon (M1 or newer)
- [Claude Code](https://claude.com/claude-code) and a Claude plan that includes it
- [Homebrew](https://brew.sh) and Apple's Command Line Tools (`xcode-select --install`)
- About 2 GB of free space, plus room for your videos

## Install

```bash
git clone https://github.com/rvejarano/reelagent.git ~/.claude/skills/reelagent
bash ~/.claude/skills/reelagent/scripts/setup.sh
```

Setup installs ffmpeg and whisper.cpp if you don't have them, and downloads a speech model (about 470 MB).

## Make your first Reel

1. Make a folder for the home in **Movies › Listings**, for example `123 Oak St`, and put its clips inside.
   AirDrop them from your iPhone to keep HDR.
2. Open Claude Code in the Listings folder.
3. Say **"Edit the Oak St listing."**

To open the Studio, say "open my studio", or run:

```bash
bash ~/.claude/skills/reelagent/scripts/studio.sh
```

## How it works

| Part | What it does |
|---|---|
| `SKILL.md` | The editing rules Claude follows: which shots to pick, their order and their length |
| `scripts/build.py` | Turns Claude's shot list (`edit.json`) into the finished video |
| `scripts/assemble.swift` | Cuts and grades HDR with Apple's video engine |
| `scripts/transcribe.py` | Finds every spoken word with Whisper, for captions and tight cuts |
| `studio/` | The Studio page and its small local server |
| `review-room/` | The page for notes and shot swaps |

Claude looks at the clips and makes the editing choices. The rendering and transcription happen on your Mac.

## Your footage and privacy

- Your video files stay on your Mac. Claude sees still frames, transcripts and anything you type, and
  those go to Anthropic as part of using Claude.
- Both pages only answer on your own Mac. They load their fonts from Google.
- Requests from the Studio's box run with a fixed list of allowed tools and stop at $10 of usage each.
- Only use photos and clips you have the rights to, and follow your MLS and brokerage advertising rules.

## License

[MIT](LICENSE). Setup downloads other open-source tools that have their own licenses, including FFmpeg,
whisper.cpp, OpenCV and the Montserrat font.

ReelAgent isn't affiliated with Anthropic, Apple, Instagram or Meta.
