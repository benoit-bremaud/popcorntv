# Wireframe layout options for S06, S09 and S10

The owner chose one grey layout per key screen on 2026-12-12; the full wireframe set of #398 builds on these choices.

- Source: Penpot team PopCornTV, project `50_work`, file `04_wireframes`, page `03 · Wireframes`
  (boards marked ✓ chosen, ✗ rejected), 1440 px wide.
- Screens: inventory `docs/architecture/specs/redesign-screen-inventory.md`.

## Criteria

| Criterion | Weight |
|---|---|
| TV and D-pad fit | 30 |
| Main task speed | 25 |
| Fit with direction C, Evening living room (ADR-0042) | 25 |
| Build cost | 20 |

Scores 0–5, totals out of 500.

## Results

| Screen | Option | TV | Task | Direction | Cost | Total |
|---|---|---|---|---|---|---|
| S06 Home | A Billboard + rows | 4 | 3 | 5 | 4 | 400 |
| S06 Home | **B Shelves first** | 4 | 5 | 3 | 5 | **420** |
| S09 Title | A Backdrop + tabs | 3 | 4 | 5 | 3 | 375 |
| S09 Title | **B Poster column** | 5 | 4 | 3 | 4 | **405** |
| S10 Player | A Bottom bar + side panel | 3 | 5 | 4 | 4 | 395 |
| S10 Player | **B Centred controls + bottom sheet** | 5 | 4 | 4 | 4 | **430** |

- S06 B: *Continue watching* opens the page, one click to resume; no billboard.
- S09 B: poster left, actions, tracks and *Where to watch* above the fold, episodes as a row.
- S10 B: large centred transport targets, audio, subtitles and next episode as chips in a
  bottom sheet. Final player controls stay decision D5 in #399.

## Lot 1 — chosen layouts across breakpoints and states

Grey boards on the same Penpot page, drawn 2026-12-12; awaiting the owner's review.

| Screen | Breakpoints | States (1440) |
|---|---|---|
| S06 Home | 390, 768, TV 1920 | empty catalog (owner, viewer), no continue watching + suggestions slot (C2), child account, loading |
| S09 Title | 390, 768, TV 1920 | film with several copies, watched, not in library, owner override (C3) + own link |
| S10 Player | phone landscape 844, 1024 × 768, TV 1920 | starting, controls hidden, track panel open, buffering, error, end + next episode offer, child end without chaining |

- TV template: thick black outline on the focused element (not colour-only), larger type,
  no hover-only control.
- Trailer states of S09 are drawn with S11 in lot 3.

## Lot 2 — entry, profiles, browse and search

Grey boards on the same Penpot page, drawn 2026-12-12; awaiting the owner's review.

| Screen | Breakpoints | States (1440) |
|---|---|---|
| S01 Sign in | 390, 1440, TV 1920 | wrong credentials, rate-limited, TV offer of S17 |
| S02 First-run setup | 390, 1440 | expired link |
| S03 Redeem a link | 390, 1440 | used or expired link, password rules |
| S04 Who's watching | 390, 1440, TV 1920 | one profile, many profiles with child badge |
| S05 Manage profiles | 390, 1440, TV 1920 | rename, delete confirmation, last profile undeletable |
| S07 Type list | 390, 1440, TV 1920 | one item, empty type, genre filter |
| S08 Search | 390, 1440, TV 1920 (results) | empty query with recent searches, no result with a Discover link, people results |

- S07: genre and A–Z chips above a poster grid; the chip row is the first focus stop on TV.
- S08: the search page drops the header search field; the page field takes focus first.
- The *Kids profile* label stays provisional until the French strings pass (X6).

## Lot 3 — trailer, discover, panels, administration, TV pairing, remote, cross-cutting states

Grey boards on the same Penpot page, drawn 2026-12-12; awaiting the owner's review.

| Screen | Breakpoints | States |
|---|---|---|
| S11 Trailer | local playing at 390, 1440, TV 1920 | remote link (W), remote QR (T), none, loading, error, child account |
| S12 Discover | lists at 390, 1440, TV 1920 | search, TMDB unavailable, TMDB not configured (owner) |
| S13 Discover title sheet | where to watch at 390, 1440, TV 1920 | wished, available in my library, my providers |
| S14 Notifications panel | unread at 390, 1440, TV 1920 | none, read |
| S15 Account menu | owner at 390, 1440, TV 1920 | viewer; version in every state |
| S16 Administration | libraries at 390, 1440; accounts, devices, links, events at 1440 | each tab empty, confirm delete library, confirm revoke device, last owner protected |
| S17 Connect this TV | code shown, TV 1920 | expired, connected |
| S18 Pair a phone | code and QR, TV 1920 | paired, refused |
| R1 Remote — pair | scan, 390 | type the code, refused, paired |
| R2 Remote — browse | rows, 390 | search, title, now on the TV |
| R3 Remote — control | playing, 390 | paused, tracks, D-pad mode, TV offline |
| S19 Not found | server page at 390, 1440 | in-app fallback to Home with a notice |
| X2 Error | 1440, TV 1920 | — |
| X3 Server unreachable | 390, 1440, TV 1920 | — |
| X6 French strings | S06 Home and S09 actions at 1440 | — |

- S11: the trailer plays inline under the actions, muted until the viewer turns the sound on;
  a remote trailer opens a new tab on the web and a QR code on the TV, never inside the TV app.
- S13: a dot on a streaming logo marks one of my providers; only those raise wishlist alerts.
- S16 on a phone: a tab select replaces the tab bar and cards replace the table.
- R3 D-pad mode enlarges the pad for menu navigation; offline dims every control under a
  reconnect banner.
- X1 loading is drawn on S06 (lot 1); X4 focus on every TV board; X8 roles on S06, S15 and S16.
  X5 reduced motion is behaviour only (no preview on focus, fades only) and is not drawn.
- S17 needs a web page to type the TV code (`/link`); it is missing from the inventory and is
  filed as #478.

## Sensitivity

- S06: with direction weight 35 and task weight 15, A leads (410 against 400).
- S09 and S10: B leads under every weight shift tested.
