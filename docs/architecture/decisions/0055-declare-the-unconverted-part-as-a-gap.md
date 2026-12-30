# ADR-0055 — Declare the unconverted part of a film as a gap in the playlist

The bar of a converted film shows the film's own time and length, and a jump outside the converted
part starts a new session at that point.

- Status: accepted by the owner 2026-12-27 (#645)
- Date: 2026-12-27
- Deciders: owner
- Amends: [ADR-0006](0006-hls-transcode.md) §2 (no jump past the written part),
  [ADR-0007](0007-resume-playback.md) §2 (the HLS timeline starts at 0), the sum
  `offsetSec + currentTime` of [ADR-0023](0023-copied-resume-keyframe-offset.md), and the use of the shifted
  cues of [ADR-0009](0009-subtitles-webvtt.md) §3
- Related: #645, [ADR-0051](0051-custom-player-controls-with-an-in-player-track-panel.md),
  [sequence](../diagrams/playback/02-sequence-jump-in-a-title.md)

## Context

FFmpeg writes the playlist while the film plays. The browser takes that growing playlist for the
whole film:

- the total grows (6, 24, 42 s) instead of showing the length;
- after a resume at 0:30 the bar says 0:00;
- a jump to 80 s lands on 42 s, and nothing before the resume point can be reached.

A film played while it arrives has the first fault too, although the server sends its length.

## Options

- **A**: the playlist declares the part before the start as `#EXT-X-GAP` segments, the web gives
  the known length to hls.js, and a jump outside the converted part opens a new session there. The
  native controls stay.
- **B**: build the custom controls of ADR-0051 now, with a bar computed by the web.
- **C**: the server writes the full playlist first and restarts FFmpeg on a jump (ADR-0006 §2 C).
- **D**: as A for time and length, without any jump outside the converted part.

V = verified, E = estimate.

| # | Criterion | Weight | A | B | C | D |
|---|---|---:|---|---|---|---|
| 1 | Real position and length | 30 | **5** V: prototype | **5** E | **5** E | **5** V |
| 2 | Jump anywhere in the film | 25 | **4** V: works, new session each time | **4** E: same mechanism | **5** E: no new session | **1** E: only inside the converted part |
| 3 | Low technical risk | 20 | **4** V: three browser engines | **3** E: new controls, keyboard and touch to test | **2** E: a copied film is cut on its own keyframes, unknown in advance | **4** V |
| 4 | Low build cost | 15 | **3** E: one server function, seven jump rules in the player | **1** E: a redesign brick (#400) | **1** E: keyframe index, FFmpeg restarts | **5** E |
| 5 | Kept by the redesign | 10 | **4** E: only the drawing changes | **5** E | **4** E | **4** E |

| Points | A | B | C | D |
|---|---:|---:|---:|---:|
| 1 (30) | 150 | 150 | 150 | 150 |
| 2 (25) | 100 | 100 | 125 | 25 |
| 3 (20) | 80 | 60 | 40 | 80 |
| 4 (15) | 45 | 15 | 15 | 75 |
| 5 (10) | 40 | 50 | 40 | 40 |
| **Total / 500** | **415** 🏆 | **375** | **370** | **370** |

Sensitivity: B leads only if criterion 5 outweighs criterion 3 plus twice criterion 4
(10 against 50 here). C leads only if criterion 2 outweighs twice criterion 3 plus twice
criterion 4 (25 against 70). D leads only if twice criterion 4 outweighs three times criterion 2
(30 against 75).

## Decision

**A.** The rules are in the [HLS spec](../specs/hls-transcode.md#24-film-time-in-the-playlist-adr-0055).

`timelineOffset` of hls.js 1.7.3 looks simpler and was tried first: on a growing playlist it adds
the offset twice, and the player starts at the wrong place. It is not used.

## Evidence

Prototype of 2026-12-27: real FFmpeg, hls.js 1.7.3, Chromium, Firefox and WebKit engines, a 90 s
film.

- Resume at 30 s: the bar says 30 s of 90 s, from the first picture.
- Jump to 80 s, back to 10 s, then to 84 s: playback restarts at each point, and the film ends
  at 90 s.
- Film copied without conversion, keyframes 7.08 s apart: resume at 30 s, jumps to 36 and 10 s, and
  the last seconds from 84 s all play at the right time.
- Copied film with irregular keyframes: playback goes on while the target duration grows from 6 to
  11 s. With gap segments sized on that target, the same film stopped with a fatal error: hence the
  fixed 6 s.
- Three quick jumps end on the last one; a jump of one second before the start works; a jump while
  paused stays paused.
- Two-hour film (synthetic, small pictures): resume at 1:50:05, jumps to 50:00 and 1:58:20, all
  correct. Each jump took 4 to 11 s on a very busy PC.

Then the delivered code, 2026-12-27: real server, FFmpeg and player, in the same three engines, with a
copied and a converted 90 s film.

- Start, resume, jumps forward and back, quick moves, jump while paused, closing during a jump and end
  of film: all correct, with subtitles at the right time.
- In Chromium, a click and a drag on the bar, an arrow key and a jump in full screen: all correct.
- Player of an arriving film, on a stream still being converted: real length, refused jump back to the
  last picture with its message, playing or paused as before.
- Found and fixed: a converted film stayed frozen after a jump, because its first picture came 0.46 s
  after the point asked.
- WebKit on Linux loses a volume changed in the instant before a jump; an earlier change is kept.

- The review found, and the browsers reproduced: a click on the bar could save the place asked before the
  jump; a refused jump at the very end of an arriving film was refused again without end in WebKit. Fixed.
- One WebKit run, on a PC under heavy load, stayed without a picture after three quick moves. More than
  ten repeats passed: not reproduced, not explained.
- WebKit for Linux can also freeze whole when the player opens, on a PC under heavy load. The code before
  this change also freezes once its film really plays (3 runs of 4, against 4 of 4 with this change). In an
  earlier series it did not freeze (0 of 3, against 3 of 3), but its film stayed at 0 s. A higher rate with
  this change is not excluded: #652.

Not proved: a real iPhone or Safari, the time a jump takes on the Pi, a real film of full size.

## Consequences

- The position saved is the player's own time: no offset is added any more.
- Subtitles are requested unshifted. `?offsetSec=` stays in the API, unused by the web.
- Each jump outside the converted part costs a new FFmpeg start, a few seconds of waiting.
- A film played while it arrives cannot restart elsewhere: its bytes come in order. A jump past the
  converted part goes back to the picture shown before, with a message. The jump of REQ-50 stays
  open.
- hls.js reads a growing playlist again after about one target duration. A jump that lands just before a
  distant keyframe of a copied film can therefore wait that long (15 s with keyframes 15 s apart).
- When the length is unknown, the bar still grows as before.
- Browsers without Media Source Extensions (iOS before 17.1) read the same playlist natively: real
  time expected, growing length, no jump outside the converted part. Not tested.
