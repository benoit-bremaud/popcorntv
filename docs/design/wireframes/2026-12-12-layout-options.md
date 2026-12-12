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

## Sensitivity

- S06: with direction weight 35 and task weight 15, A leads (410 against 400).
- S09 and S10: B leads under every weight shift tested.
