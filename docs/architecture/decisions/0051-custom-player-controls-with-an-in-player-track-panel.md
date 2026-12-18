# ADR-0051 — Custom player controls with an in-player track panel and a next-episode offer

Settle decision D5 of the redesign brief: the player draws its own controls from the design
system, changes audio and subtitles while playing, and offers the next episode with an optional
countdown.

- Status: proposed (awaiting the owner's validation at the #399 gate)
- Date: 2026-12-17
- Deciders: owner
- Supersedes: the native `<video controls>` choice of [ADR-0005](0005-direct-play.md)
  and the single *Next episode* button of [ADR-0007](0007-resume-playback.md), for the redesign
  only; the shipped player keeps them until #400.
- Related: brief § D5, MoSCoW M6 and S9, screen S10, flows F6 and F13, the
  [player audit](../qa/2026-11-22-ui-review-player.md) (findings 1, 3, 6, 8, 9), #415,
  [ADR-0019](0019-audio-track-through-hls.md), the wireframe choice S10 B (430/500, 2026-12-12)

## Context

The player audit of 2026-11-22 lists three choices in conflict with the house doctrine: native
controls (size and key map differ per browser, not reachable with a D-pad), one *Next episode*
button without a countdown, and audio chosen before Play only. The redesign targets a TV at 3 m
driven by arrows, OK and Back (G4, D6). The owner chose the S10 B wireframe: centred transport
and a bottom sheet with chips.

## Decision 1 — who draws the controls

- **A**: native `<video controls>` (today).
- **B**: custom controls built from the design system components.
- **C**: a third-party player interface library, skinned with the tokens.
- **D**: native on phone and laptop, custom on the TV only.

| # | Criterion | Weight | A | B | C | D |
|---|---|---:|---|---|---|---|
| 1 | TV and D-pad fit | 30 | **1** V: native bar not reachable by arrows, sizes fixed by the browser | **5** E: 72 px targets, own focus order | **4** E: depends on the library's focus model | **4** E |
| 2 | Same look and key map everywhere | 20 | **2** V: audit finding 3 | **5** E | **4** E | **2** E: two players to learn |
| 3 | Accessibility | 20 | **4** V: native semantics for free | **4** E: roles and labels to write and test | **4** E | **4** E |
| 4 | Build and upkeep cost | 20 | **5** V: exists | **2** E: scrubber, auto-hide, key map, tests | **3** E: integration and upgrades | **2** E: two code paths |
| 5 | No new dependency (owner rule: built in) | 10 | **5** V | **5** V | **2** E | **5** V |
|   | **Σ** | **100** | | | | |

| Points | A | B | C | D |
|---|---:|---:|---:|---:|
| 1 (30) | 30 | 150 | 120 | 120 |
| 2 (20) | 40 | 100 | 80 | 40 |
| 3 (20) | 80 | 80 | 80 | 80 |
| 4 (20) | 100 | 40 | 60 | 40 |
| 5 (10) | 50 | 50 | 20 | 50 |
| **Total / 500** | **300** | **420** 🏆 | **360** | **330** |

Sensitivity: C overtakes B only if the cost weight exceeds the TV weight plus the look weight
plus three times the dependency weight (above 80 here). A leads only if three times the cost
weight exceeds four times the TV weight plus three times the look weight (60 against 180 here).

## Decision 2 — where audio and subtitles are chosen

- **A**: on the title sheet only, before Play (today).
- **B**: in the player only.
- **C**: both — the sheet sets the start, the player panel changes it while playing.

| # | Criterion | Weight | A | B | C |
|---|---|---:|---|---|---|
| 1 | Speed of a change during playback (J5) | 40 | **1** V: close, change, Play again | **5** E | **5** E |
| 2 | Fit with the validated S09 inventory | 20 | **4** V | **2** V: S09 lists the choice | **5** V |
| 3 | Build cost | 20 | **5** V | **3** E | **2** E |
| 4 | TV fit | 20 | **3** E | **5** E | **5** E |
| | **Total / 500** | 100 | **280** | **400** | **440** 🏆 |

Sensitivity: B overtakes C only if the cost weight exceeds three times the inventory weight.

## Decision 3 — the next episode

- **A**: one button near the end, no timer (today).
- **B**: an offer card with a 10 s countdown that starts the next episode; a profile setting
  turns the countdown off; never an offer on a child account, whose episode ends on the end
  screen (flow F13).
- **C**: the next episode always starts by itself.

| # | Criterion | Weight | A | B | C |
|---|---|---:|---|---|---|
| 1 | Viewer keeps control | 35 | **5** V | **4** E: cancel in one press, setting | **1** E |
| 2 | Comfort over several episodes (benchmark) | 25 | **2** V: audit conflict | **5** E | **4** E |
| 3 | Children stop after one episode (J4) | 25 | **5** V | **5** E: off by rule | **2** E |
| 4 | Build cost | 15 | **5** V | **3** E | **4** E |
| | **Total / 500** | 100 | **425** | **435** 🏆 | **245** |

Sensitivity: A and B are 10 points apart; A leads as soon as comfort weighs less than about 20.
B contains A (countdown off is the button alone), so the profile setting absorbs the doubt.

## Decision

**1 B, 2 C, 3 B.** The measurements, states and tokens are in
[handoff § Player](../../design/design-system/handoff.md#player).

- Layers: top bar (Back, title, episode), centred transport (back 10 s, play / pause, forward
  10 s), bottom scrubber with elapsed and remaining time, chip row (Audio, Subtitles, Next
  episode; volume and full screen on the web only).
- The chrome hides after 3 s without input while playing; it stays while paused, while a panel
  is open and while one of its controls has keyboard focus on the web. Any key or pointer move
  shows it.
- The player surface takes focus on open, so <kbd>Space</kbd> pauses (#415).
- Key map: <kbd>Space</kbd> / <kbd>K</kbd> / OK play or pause; <kbd>←</kbd> <kbd>→</kbd> ±10 s;
  <kbd>↑</kbd> <kbd>↓</kbd> volume on the web, show the chrome and move to the chip row on the
  TV; <kbd>F</kbd> full screen; <kbd>M</kbd> mute; <kbd>C</kbd> subtitles on / off (the Subtitles chip opens the panel);
  <kbd>Escape</kbd> / Back closes the top layer (panel, then player).
- Track panel: a bottom sheet with one radio list per kind. A subtitle change is immediate; an
  audio change restarts the playback session at the current position with the `audioIndex` of
  ADR-0019. The choice made on the title sheet is the initial selection.
- Next episode: the offer appears at 90 % of the duration (the `finished` threshold of
  ADR-0017); the countdown ring is decorative under reduced motion (number only); <kbd>Escape</kbd> cancels it.

## Fallback

Decision 1 **C** (360/500) if the custom scrubber misses its accessibility tests in #400:
adopt a library behind the same component contract.

## Consequences

- No server change: `POST /playback/sessions` already takes `audioIndex` and `startSec`.
- A per-profile setting *Play the next episode automatically* is added to the profile contract
  in #400 (default on, absent on a child account).
- The brief § D5, the inventory § 6, MoSCoW M6 and the traceability row J5 point here.
