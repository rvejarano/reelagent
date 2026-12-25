# Advanced options

Off by default. Use these only when the agent asks for them by name ("add a call to action at the
end", "tag the pool", "outline the lot"). Text in the Reel competes with the hook they add in Edits,
so keep it to one or two moments.

**These switch the Reel to SDR** (one version, no Dolby Vision): they're drawn frame by frame in
8-bit. Tell the agent before adding them, since the plain HDR version looks brighter on a phone.

All positions are points on the 1080x1920 frame. To pick one, grab the frame with ffmpeg at 540 wide,
Read it, pick the point, and double it.

## Call to action at the end

```jsonc
"closing": {"clip": "IMG_7281", "start": 0.3, "dur": 2.5, "cta_y": 430,
            "cta": [[["WANT A ", false], ["PRIVATE TOUR", true], ["?", false]],
                    [["COMMENT ", false], ["\"TOUR\"", true], [" BELOW", false]]]}
```

The closing clip plays after the last shot. Parts marked `true` use the accent colour. Keep each line
under ~78 % of the frame width: Instagram crops the edges on upload.

If the words sit on bright sky and are hard to read, add `"scrim": 0.5` to `closing`: a soft dark
band behind the call to action (0.3 light – 0.7 strong), no box. A `closing` with no `cta` and no
`banner` is just the last shot and keeps the Reel in HDR.

## Tags (a label pointing at something, tracked with the camera)

On any shot: `"tags": [{"text": "POOL", "at": [x, y], "ref_t": 0.5, "start": 0.25, "lead": 230}]`

- `at` is the point on the frame `ref_t` seconds into the shot; `lead` is the line length (0 = a
  floating label). Point a garage tag at the roof above the garage, not the door.
- One or two per Reel at most. No beds/baths text over interiors.

## Ground text (a fact standing on the floor, with a shadow)

```jsonc
"ground_text": {"base": [[xL, y], [xR, y]], "ref_t": 0.5, "start": 0.15,
                "lines": [{"parts": [["20 MIN", true]], "size": 170},
                          {"parts": [["TO DOWNTOWN", false]], "size": 62}]}
```

`base` is two points on open floor or pavers; the text width follows them. Keep it out of the bottom
20 % of the frame (Instagram's caption sits there).

## Drone opener with a lot outline

For a drone pull-away or push-in used as the first shot, with the lot lines drawn on:

```jsonc
"opener": {"clip": "DJI_0570_D.MP4", "reverse": true,
           "hold": 1.6, "ramp": 1.2, "land": 1.0, "end_margin": 0.2,
           "outline": {"corners": [[x,y],[x,y],[x,y],[x,y]]},
           "tags": [{"text": "1.5 ACRES", "at": [x,y], "ref": "first", "start": 0.6, "lead": 0, "until": "outline"}]}
```

- `reverse` plays the clip backwards (so a pull-away becomes a reveal). `hold` is the time at 1x
  while the outline draws, then a speed ramp of `ramp` seconds, then `land` seconds at 1x.
- **Always start from the agent's drawn screenshot.** Ask them to pause the drone clip where the whole
  lot shows, screenshot it, draw the lot lines roughly with Markup's pen and drag it into the chat.
  Read it, find the same view in the clip, and put the four corners on the opener's first displayed
  frame (a side that runs off the screenshot keeps going in the same direction; corners may sit
  off-frame). Check with
  `.venv/bin/python -I scripts/build.py "<Listing>" --outline-still` → `Previews/lot-outline.jpg`,
  send that still, and adjust. From a drawn screenshot it usually takes one or two rounds.
- Without `outline`, the opener is just the reversed, ramped drone shot.

## Speed ramp on a long move

`{"clip": "IMG_3079", "ramp": [0.3, 11.3, 0.8, 1.2, 0.8]}`: source start, source end, slow-in,
fast, slow-out (seconds). Only for a long continuous move like an orbit around the pool.
A ramp alone keeps the Reel in HDR (it's blended on the 10-bit HDR frames); with text it's SDR.

## Slower shot

`{"clip": "IMG_3079", "speed": 0.85}` plays the same span slower, blending frames so it doesn't
stutter. On screen it lasts `dur / speed`. Switches the Reel to SDR.

## HDR switches

- `"hdr": false` forces the SDR export even for a no-text Reel.
- `"hdr_look": [1.4, 0.25, 0.2]` sets the natural look (saturation, vibrance, exposure in stops);
  `"looks"` sets both looks (see SKILL.md).
- SDR exports get a small brightness/gamma lift so phone clips don't look grey next to HDR. To change
  it: `"grade": {"phone": {"vibrance": 0.2, "saturation": 1.0, "contrast": 0.97, "brightness": 0.03, "gamma": 1.15}}`.

## Sound effects

`"sfx": true` adds a pop on tags, a whoosh on ramps and clicks on the call to action, if sound files
are in `assets/sfx/` (`pop.mp3`, `whoosh.mp3`, `click-soft.mp3`). None are bundled; use sounds you
have the rights to.
