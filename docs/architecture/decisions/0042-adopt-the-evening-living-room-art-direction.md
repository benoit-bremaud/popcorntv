# ADR-0042 — Adopt the "evening living room" art direction

- Status: superseded by [ADR-0052](0052-adopt-the-flat-spatial-gallery-art-direction.md) (owner,
  2026-12-22, #481); accepted 2026-12-09, #397
- Date: 2026-12-09
- Deciders: owner
- Supersedes: the look of ADR-0004 (palette, type scale, focus); its view-state part was already
  amended by ADR-0041
- Related: [art direction spec](../specs/redesign-art-direction.md),
  [brief](../../requirements/04-redesign-brief.md), [personas](../../requirements/06-personas.md),
  ADR-0037 (Penpot), epic #401, issues #398, #399

## Context

Phase 3 of the redesign (epic #401) needs one visual direction before the wireframes (#398) and
the design system (#399). Three directions were drawn as style tiles in Penpot (A velvet house
refined, B projection booth, C evening living room); the owner added a fourth on 2026-12-09, D
spatial gallery, rendered from a three.js scene. Each tile has the same five boards (§ 5 of the
spec).

The plan validated on 2026-11-22 had a household preference test at the card-sort session; the
owner dropped it on 2026-12-09, so the MCDA alone decides.

## Options

- **A — Velvet house, refined**: warm black, one red action, gold focus ring, Inter.
- **B — Projection booth**: cold black, the focused poster lit and the rest dimmed, amber action,
  Barlow Condensed titles.
- **C — Evening living room**: night blue, big rounded posters, coral action, thick butter-yellow
  focus ring, Nunito.
- **D — Spatial gallery**: glass posters on a reflective floor, the focused one steps out, cyan
  action, Space Grotesk; WebGL with a flat 2D fallback.

## Decision drivers and matrix

Weights validated by the owner on 2026-12-09 (balanced set).

| Criterion | Weight | A | B | C | D |
|---|---:|---:|---:|---:|---:|
| Strong identity | 25 | 4 | 5 | 3 | 5 |
| TV legibility at 3 m | 20 | 4 | 4 | 5 | 4 |
| Use by a child | 15 | 3 | 3 | 5 | 4 |
| Accessibility AA | 15 | 5 | 4 | 4 | 4 |
| Long French titles | 10 | 3 | 5 | 4 | 3 |
| Performance on TV hardware and build cost | 15 | 5 | 4 | 5 | 2 |
| **Total /500** | 100 | **405** | **420** | **425** | **385** |

Points: A = 100 + 80 + 45 + 75 + 30 + 75 · B = 125 + 80 + 45 + 60 + 50 + 60 ·
C = 75 + 100 + 75 + 60 + 40 + 75 · D = 125 + 80 + 60 + 60 + 30 + 30.

Sensitivity: C leads B by 5 points. B − C = 2·w(identity) + w(French) − w(TV) − 2·w(child) −
w(performance); each weight point moved from performance to identity gains B 3 points, so two
points flip the result (identity 27, performance 13 gives B 422, C 421). An identity-first set (35 / 20 / 10 / 10 / 10 /
15) makes B win at 435; a family-first set keeps C ahead. D overtakes B only when performance
weighs nearly nothing.

## Decision

Direction **C — Evening living room** is the look of the redesigned front end:

- **Colour**: ground `#121a2e`, surface `#1c2640`, ink `#f5efe8` (15.2:1), muted ink `#a9b3cc`
  (8.3:1), coral `#ff7a5c` for the one primary action (night-blue text 6.8:1), butter yellow
  `#ffd36e` for focus (12.2:1). Dark only.
- **Type**: Nunito (OFL), self-hosted; TV display 72 / title 52 / body 30 / meta 24 px, phone
  34 / 26 / 17 / 14 px.
- **Icons**: Phosphor bold (MIT).
- **Shapes and images**: posters with a 14 px radius, backdrop under a night-blue veil, pill
  buttons.
- **Focus and motion**: the card grows 1.10 with a 5 px butter ring and a soft spring, 260 ms;
  reduced motion keeps the ring only.

The values become tokens in #399; the drawn tile and boards are the reference until then.

## Consequences

- Good: biggest type and focus of the four at 3 m; the household's child is served first; flat
  CSS, no WebGL, cheapest on a TV.
- Bad: the weakest identity of the four; other family apps look alike. The design system (#399)
  must spend the boldness on the focused poster's size and ring, and the mockups (step 7) must
  show it against the benchmark.
- Neutral: ADR-0004's red, gold and Inter scale are retired; tokens and components change in the
  implementation bricks, not before #399.
- D's three.js prototype stays in `docs/design/style-tiles/d-spatial-gallery/` as a design record,
  not product code.
