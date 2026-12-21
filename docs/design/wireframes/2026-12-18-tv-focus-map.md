# TV focus map

Where the focus goes on every TV screen with the arrows, OK and Back, so the TV app (D6) and the
web TV breakpoint build the same spatial navigation (#446, epic #401).

- Screens: [inventory](../../architecture/specs/redesign-screen-inventory.md), TV column `T`:
  S01, S04–S15, S17, S18. S02, S03, S16 and S19 are web only.
- Layouts: [wireframe options](2026-12-12-layout-options.md) (S06 B, S09 B, S10 B).
- Components and focus style: [component inventory](../design-system/component-inventory.md),
  [handoff § Focus](../design-system/handoff.md#focus), [accessibility review](../design-system/accessibility-review.md).
- Player: [ADR-0051](../../architecture/decisions/0051-custom-player-controls-with-an-in-player-track-panel.md),
  state diagram [05-state-player-focus](../../architecture/diagrams/redesign/05-state-player-focus.md).
- Penpot: the overlay of these maps on the TV boards of `04_wireframes` is drawn with the library
  in #496, once the Penpot connection is back (#466). This document is the source.

## 1. Rules for every screen

| ID | Rule |
|---|---|
| R1 | Keys: ← ↑ → ↓ move, OK activates, Back closes the top layer or goes back (ADR-0024). Nothing else is needed. |
| R2 | Exactly one focused element at any time, ring per the handoff, always visible (X4). |
| R3 | A move goes to the nearest stop in the arrow's direction inside the same group; at a group's edge it goes to the next group in that direction; at the screen's edge it does nothing (§ 2, decision 2). |
| R4 | Rows travel horizontally. Each row remembers its column; ↑ / ↓ land on the target row's remembered column, or its first card the first time. |
| R5 | Grids move by geometry: ↑ / ↓ keep the column; a shorter last line takes the nearest card on the left. |
| R6 | The focused stop stays inside the inner 90 % (NFR-15). A row scrolls so the focused card shows whole with its ring and one card peeks on each side; vertical scroll keeps the focused row on the same line, one third from the top. |
| R7 | Nothing sticky covers the focus (SC 2.4.11): on the TV only the left rail is fixed, and it sits beside the content. |
| R8 | A layer (`Dialog`, `Sheet`, `Menu`) traps the focus; Back closes it and returns the focus to its opener. |
| R9 | Back from a screen restores the focus on the stop that opened it (handoff: focus restored per screen). |
| R10 | A disabled control is not a stop; the reason is written next to it. A destructive confirmation opens on Cancel. |
| R11 | Text fields open the platform keyboard on OK; Back closes the keyboard first. |
| R12 | Focus on a control never acts by itself: no navigation, no autoplay on focus (X5; preview on focus stays off, ADR-0040). |
| R13 | Loading (X1): skeletons are not stops; the initial stop is placed when the content arrives. Errors (X2, X3): the initial stop is the recovery action. |

### Left rail (`AppHeader`, TV variant)

On S06, S07, S08, S09 and S12. Collapsed to icons; it expands with labels while it holds the
focus.

| Order | Item | OK |
|---|---|---|
| 1 | Search | S08 |
| 2 | Home | S06 |
| 3 | Films | S07 films |
| 4 | Series | S07 series |
| 5 | Documentaries | S07 documentaries |
| 6 | Discover | S12 |
| 7 | Notifications (count badge) | S14 panel |
| 8 | Profile avatar | S15 menu |

- Entry: ← from the first column of the content, or Back at a section root (decision 1). The
  rail opens on the current section's item.
- ↑ / ↓ move inside the rail and stop at its ends; → returns to the content's remembered stop.
- OK navigates and moves the focus to the new screen's initial stop; passing over an item does
  nothing (R12).
- Back on the rail: on Home it leaves the app (the TV platform's own behaviour); elsewhere it
  goes to Home, rail on Home.
- The child account sees the same rail without Discover (X8, as on the web).

## 2. Decisions

### Decision 1 — how the focus reaches the main navigation

- **A**: a left rail entered with ← from the first column, and by Back at a section root.
- **B**: a top bar reached with ↑ from the first row.
- **C**: the rail reached by Back only.

| Criterion | Weight | A | B | C |
|---|---:|---|---|---|
| Predictable for the household (TV habits) | 30 | **4** E: the Android / Google TV pattern | **4** E: web habit | **2** E: hidden |
| Moves to switch section | 25 | **5** E: one ← from any row start | **3** E: ↑ through every row | **4** E: one Back |
| Fits the TV `AppHeader` of #399 (left rail) | 20 | **5** V | **1** V: contradicts it | **4** V |
| No clash with row scrolling | 15 | **3** E: ← at the first column only | **5** E | **5** E |
| Build cost | 10 | **4** E | **4** E | **4** E |
| **Total /500** | 100 | **430** 🏆 | **330** | **355** |

Points: A = 120 + 125 + 100 + 45 + 40 · B = 120 + 75 + 20 + 75 + 40 · C = 60 + 100 + 80 + 75 + 40.
Sensitivity: B overtakes A only if the fit weight drops to 0 and the scrolling weight passes 45.

### Decision 2 — what an arrow does at the end of a row

- **A**: it stops (← at the first column opens the rail).
- **B**: it wraps to the other end of the row.

| Criterion | Weight | A | B |
|---|---:|---|---|
| Predictable: the position on screen matches the key | 40 | **5** E | **2** E: a jump across the row |
| Fast to the far end of a long row | 30 | **2** E: one press per card | **4** E |
| Consistent with decision 1 (← at the start opens the rail) | 30 | **5** V | **1** V: ← at the start wraps instead |
| **Total /500** | 100 | **410** 🏆 | **230** |

Points: A = 200 + 60 + 150 · B = 80 + 120 + 30. Sensitivity: B leads only if speed weighs more
than 75. Long rows keep the speed up with a held arrow (key repeat), and S07 offers A–Z.

### Decision 3 — the default focus in the player

- **A**: the scrubber is the initial stop: ← / → seek ±10 s, OK plays / pauses; ↑ reaches the
  transport buttons, ↓ the chip row.
- **B**: the play / pause button is one stop on which ← / → seek; the ±10 s buttons are not stops
  (handoff wording before this map).
- **C**: three transport stops, then the scrubber; ← / → move between buttons, seek only on the
  scrubber.

| Criterion | Weight | A | B | C |
|---|---:|---|---|---|
| Seek speed from the default focus (F6) | 30 | **5** E: no move first | **5** E | **3** E: ↓ first |
| Every control reachable by arrows (NFR-15) | 25 | **5** V | **3** V: ±10 s buttons unreachable | **5** V |
| Fits ADR-0051 and the handoff | 20 | **3** V: key table amended | **5** V | **3** V: key table amended |
| Predictable: an arrow on a button moves the focus | 15 | **4** E: arrows act on a slider, as a slider should | **3** E: arrows on a button seek | **5** E |
| Build cost | 10 | **4** E | **4** E | **4** E |
| **Total /500** | 100 | **435** 🏆 | **410** | **390** |

Points: A = 150 + 125 + 60 + 60 + 40 · B = 150 + 75 + 100 + 45 + 40 · C = 90 + 125 + 60 + 75 + 40.
Sensitivity: B overtakes A only if the reachability weight falls under 13 with the fit weight
raised by the same amount. The handoff key table is amended in the same change.

## 3. Screens

Columns: **Stops** in focus order (groups separated by ·), **Initial** stop, **Edges** (what an
arrow does at a group's edge when R3 does not settle it), **Back**.

### Entry and profiles

| Screen | Stops | Initial | Edges | Back |
|---|---|---|---|---|
| S01 Sign in | "Use a code" (S17 offer) · Username · Password · Show password · Sign in | "Use a code": the TV avoids typing (F12) | Vertical column; ↑ at the top and ↓ at the bottom stop | Leaves the app (no history) |
| S01 wrong credentials | as above | Username, message read out (`role="alert"`) | — | as above |
| S01 rate-limited | Sign in disabled (R10) | "Use a code" | — | as above |
| S04 Who's watching | Profile tiles (row) · Manage profiles | Last profile used, else the first | ← / → stop at the row ends; ↓ from any tile → Manage; ↑ from Manage → the remembered tile | At launch: leaves the app. From S15 "Switch profile": back to the screen it came from |
| S05 Manage profiles | Tiles (manage) + Add tile (row) · Done | First tile | As S04 | S04, focus on Manage profiles |
| S05 edit dialog | Name · Colour (radio row) · Delete · Save · Cancel | Name | Trapped (R8); colour row ← / → | Closes, focus on the tile |
| S05 delete confirmation | Cancel · Delete | Cancel (R10) | ← / → between the two | Closes, focus on Delete |
| S05 last profile | Delete disabled, reason shown (R10) | Name | — | — |

### Browse

| Screen | Stops | Initial | Edges | Back |
|---|---|---|---|---|
| S06 Home | Rail · Continue watching row · rows by genre / rating / type · suggestions slot (C2, absent until then) | First card of Continue watching, else first card of the first row | ← at a row's first column → rail; ↑ on the first row and ↓ on the last stop | Rail on Home; Back again leaves the app |
| S06 empty catalog | Rail · `EmptyState` action ("Refresh"; the owner adds a library from a computer, S16 is web only) | The action | — | As S06 |
| S06 child account | Same rows, child filter (X8) | As S06 | — | As S06 |
| S07 Type list | Rail · filter chips (All, genres, A–Z) · poster grid | The selected chip, "All" by default (lot 2: chips first) | ↑ from the grid's first line → the selected chip; ← at the grid's first column → rail; R5 in the grid | Previous screen, focus restored (R9); at a section root → rail |
| S07 empty type, genre filter empty | Rail · chips · `EmptyState` action | The selected chip | — | As S07 |
| S08 Search | Rail · search field · recent searches (chips, empty query) · title grid · people row | The field, keyboard closed until OK (R11) | ↓ from the field → first result; ↑ from the first result line → field | Keyboard first (R11), then previous screen |
| S08 no result | Rail · field · "Look in Discover" link | The field | — | As S08 |

### Title, player and trailer

| Screen | Stops | Initial | Edges | Back |
|---|---|---|---|---|
| S09 Title (film) | Rail · action row (Play or Resume · Start over · Trailer · Watched · More) · tracks row (Audio · Subtitles · Copy when several) · Where to watch offers · own link · owner override (owner, C3) | Play, or Resume when there is progress | Rows by R4; the poster column is not a stop; ← at an action row start → rail | The screen that opened it, focus on the card (R9) |
| S09 Title (series) | As the film, then season tabs · episode row (`EpisodeRow`) | Resume the current episode, else Play S1 E1 | ↓ from the season tabs → the episode row, on the current or last watched episode | As the film |
| S09 not in library | Rail · Wish · Where to watch offers · own link | Wish | — | As the film |
| S09 More menu | Copy · own link · owner override | First item | Trapped, ↑ / ↓ stop at the ends | Closes, focus on More |
| S10 Player | See § 4 | Scrubber (decision 3) | — | § 4 |
| S11 Trailer, local | Sound on / off · Stop, under the action row | Sound on | ← / → between the two; ↑ → action row, focus on Trailer | Stops the trailer, focus on Trailer |
| S11 remote (TV) | QR code (not a stop) · Close | Close | — | Closes, focus on Trailer |
| S11 none, error, child remote | Trailer hidden (no trailer; child account whose trailer is remote only, ADR-0040) or `EmptyState` action "Back" (error); a child account keeps a local trailer, as S11 local | — | — | Focus on the action row |

### Discover, panels and pairing

| Screen | Stops | Initial | Edges | Back |
|---|---|---|---|---|
| S12 Discover | Rail · search field · list rows (trending, popular × films, series) | First card of the first row | ↑ from the first row → field; rows by R4 | Rail on Discover, then Home (rail) |
| S12 TMDB unavailable, not configured | Rail · `EmptyState` action (Retry) | The action | — | As S12 |
| S13 Discover title sheet | Rail · Wish · Play in my library (when available) · Where to watch offers (each toggles *my provider* with a second OK on its mark) | Wish, or Play in my library when available | Rows by R4 | S12, focus on the card |
| S14 Notifications panel | Notification list · Close | First unread, else the first | ↑ / ↓ stop at the ends; ↓ from the last → Close | Closes, focus on the bell in the rail |
| S14 none | `EmptyState` text · Close | Close | — | As S14 |
| S15 Account menu | Switch profile · Manage profiles · Pair a phone · Sign out | Switch profile | ↑ / ↓ stop at the ends; the version is text, not a stop; Administration is web only (S16) | Closes, focus on the avatar in the rail |
| S15 sign-out confirmation | Cancel · Sign out | Cancel (R10) | ← / → | Closes, focus on Sign out |
| S17 Connect this TV | Code and QR (not stops) · "Sign in with a password" | "Sign in with a password" | Single stop | S01 |
| S17 expired | New code · "Sign in with a password" | New code | ← / → | S01 |
| S17 connected | — (goes to S04 by itself) | S04's initial stop | — | — |
| S18 Pair a phone | Code and QR (not stops) · New code · Done | Done | ← / → | The opener (S15), focus on Pair a phone |
| S18 paired | Done | Done | — | As S18 |
| S18 refused | Try again · Done | Try again | ← / → | As S18 |

## 4. Player (S10)

| State | Stops | Initial | Back |
|---|---|---|---|
| Starting | none | — | Closes the player |
| Chrome hidden | none; any key reveals the chrome without acting, except OK, which plays / pauses (handoff) | The stop held before hiding, else the scrubber | Reveals nothing; closes the player |
| Chrome visible, playing or paused | Transport row (−10 s · Play / pause · +10 s) · scrubber · chip row (Audio · Subtitles · Next episode) | Scrubber (decision 3) | Closes the player |
| Track panel (`Sheet`) | Audio list · Subtitles list (radio, roving focus) | The selected item of the list its chip opened | Closes the panel, focus on the chip |
| Next-episode offer | Next episode · Stay here | Next episode; the stop held before is remembered | Stay here: closes the offer, focus back where it was |
| Buffering | unchanged | unchanged | As the state underneath |
| Ended | Next episode (only when one follows, never on a child account) · Start over · Back | Next episode when present; otherwise Start over; on a child account, Back (J4, F13) | Closes the player |
| Error | Resume where I was · Back | Resume where I was | Closes the player |
| Taken over | Back | Back | Closes the player |

- On the scrubber: ← / → seek ±10 s, a held arrow repeats; OK plays / pauses; ↑ → the transport
  row, on Play / pause; ↓ → the chip row, on its remembered chip.
- On the transport row: ← / → move between the three buttons and stop at the ends; OK acts; ↓ →
  scrubber. On the chip row: ← / → move; OK opens the panel or acts; ↑ → scrubber.
- The top bar (title, episode) is not a stop on the TV: Back is the remote's key.
- Back closes in order: track panel, next-episode offer, then the player (handoff, ADR-0024).

## 5. Checks for the prototype test (#411)

Every flow F1–F19 that runs on the TV is completed with the arrows, OK and Back only (G4). Each
check below is a pass or a fail on the prototype:

- The initial stop of every screen and state matches § 3 and § 4.
- Back from every screen lands on the stop of R9.
- No arrow press moves the focus off-screen, under the rail or outside the inner 90 %.
- Leaving a row and coming back lands on the remembered column.
