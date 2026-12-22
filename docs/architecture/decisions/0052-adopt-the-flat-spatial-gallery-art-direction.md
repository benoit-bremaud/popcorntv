# ADR-0052 — Adopt the flat "spatial gallery" art direction

- Status: accepted (owner, 2026-12-22, #481)
- Date: 2026-12-22
- Deciders: owner
- Supersedes: [ADR-0042](0042-adopt-the-evening-living-room-art-direction.md) (direction C)
- Related: [art direction spec](../specs/redesign-art-direction.md) § D,
  [design system](../../design/design-system/README.md), ADR-0050 (token master), epic #401,
  issues #481, #400, #411

## Context

ADR-0042 chose direction C, *Evening living room*, on 2026-12-09; direction D, *Spatial gallery*,
came fourth (385 against 425), mostly on the cost of WebGL on a TV. On 2026-12-22, before the
high-fidelity mockups (#481), the owner asked for the front end to follow "the latest version in
Penpot, the space one".

A read of the Penpot team on 2026-12-22 found no newer work: the space version is direction D,
page `D · Spatial gallery` of `90_archive/02_art-direction` (five boards rendered from the three.js
scene in `docs/design/style-tiles/d-spatial-gallery/`). The files created on 2026-12-17 in
`90_archive-local` and the files of `50_work` are empty.

The repository already holds C: the tokens and contrast table of the design system (#399, #512),
its accessibility review and component handoff. The TV focus map (#520) describes navigation, not
look.

## Options

- **A — Keep C**: ADR-0042 unchanged; the mockups are drawn in C.
- **B — Full D**: the three.js gallery (glass posters, reflective floor, the focused poster steps
  out of the row) with the flat 2D fallback the spec already requires.
- **C — Flat D**: D's look (deep black, glass panels, cyan, Space Grotesk) as flat CSS, which is
  D's own 2D fallback made the product; the 3D scene is left for later.

## Decision drivers and matrix

| Criterion | Weight | A | B | C |
|---|---:|---:|---:|---:|
| Follows the owner's request | 30 | 1 | 5 | 4 |
| Strong identity | 15 | 3 | 5 | 4 |
| TV legibility at 3 m and use by a child | 15 | 5 | 4 | 4 |
| Accessibility AA | 10 | 4 | 4 | 4 |
| Performance on TV hardware and build cost | 15 | 5 | 2 | 5 |
| Rework of validated steps (#512, #520) | 15 | 5 | 2 | 3 |
| **Total /500** | 100 | **340** | **385** | **400** |

Points: A = 30 + 45 + 75 + 40 + 75 + 75 · B = 150 + 75 + 60 + 40 + 30 + 30 ·
C = 120 + 60 + 60 + 40 + 75 + 45.

Scores, one line each:

- **Request**: B is the space version as drawn; C keeps its look but not the focused poster
  leaving the row; A contradicts the request.
- **Identity**: B's depth is unlike any competitor; glass, cyan and Space Grotesk still set C
  apart; A looks like other family apps.
- **TV and child**: A has the biggest type; B and C hold body 28 px; all three keep the 5 px TV
  ring.
- **AA**: all three pass; D's ink is 18.0:1 on ground, ground text on cyan 13.2:1; B's and C's
  glow and A's butter ring need care around reduced motion.
- **Performance and cost**: A and C are flat CSS with one layout; B needs WebGL on a TV, an
  unmeasured frame rate and two layouts kept in step.
- **Rework**: A keeps #512 as is; B and C redo the colour, type and icon tokens, the contrast
  table and the accessibility review; B also adds the 3D scene.

Sensitivity:

- **C against B**: C − B = 3·w(performance) + w(rework) − w(request) − w(identity) = 45 + 15 − 30
  − 15 = 15; B leads only when the request and identity outweigh three times performance plus
  rework (request 40 and rework 5 gives B 415, C 410).
- **A**: with the other weights scaled in proportion, A leads only when the request weighs under
  about 12.5; moving the freed weight to rework alone is enough for A to lead at 15 (A 400, C 385).

The owner chose C, flat D, on 2026-12-22.

## Decision

Direction **D — Spatial gallery, flat** is the look of the redesigned front end. The values are
those of the spec § D except five deviations, stated below: phone meta 14 px (brief G6),
unfocused posters not dimmed, no gradient on display titles, glass limited to the top bar and the
phone tabs, the player chrome on the veil gradient instead of glass controls.

- **Colour**: ground `#05060b`, surface `#0f1220` (the glass bars at 88 %), raised `#191d30` (menus, cards),
  ink `#eef1ff` (18.0:1 on ground), muted ink `#97a0c3` (7.8:1 on ground, 6.5:1 on raised), cyan
  `#5ce1ff` for the one primary action and for focus (ground text on cyan 13.2:1), aurora violet
  `#8b7bff` for light only, never text. Dark only.
- **Type**: Space Grotesk 700 (OFL) for display and titles, Inter for body, both self-hosted;
  TV display 80 / title 52 / body 28 / meta 24 px, phone 34 / 24 / 16 / 14 px; display tracking
  −0.02 em.
- **Icons**: Iconoir (MIT), 1.5 px stroke.
- **Shapes and images**: posters as rounded glass slabs: artwork, a 1 px light edge and a soft
  highlight; unfocused posters keep full brightness (artwork is never dimmed to carry state); the
  backdrop sits under a deep-black veil with a static aurora gradient.
- **Glass**: the only glass panels (`color.glass.fill`) are the top bar and the phone bottom
  tabs; posters take only the 1 px `color.glass.edge`. The bars are glass at rest and scrolled, a deep fill at 88 % with
  a 1 px light edge and no live blur by default; muted text keeps 5.2:1 over a white picture.
  Menus, sheets (the track panel included) and dialogs stay opaque on the raised surface; the
  player chrome stays on the veil gradient.
- **Focus and motion**: the focused poster grows 1.06 with a cyan ring and a soft cyan glow, 240 ms
  ease-out; reduced motion keeps the ring only. Focus is never colour-only: the ring
  and the scale carry it. A focused cyan button gets an ink outer ring, so focus and the primary
  fill stay apart.
- **Not in the product**: WebGL, the reflective floor, depth fog, dust particles, parallax above
  2 %, the ink-to-cyan gradient on display titles (no fixed contrast). The three.js scene stays a design record; bringing it back needs its own ADR with a frame
  rate measured on the target TV.

## Consequences

- Good: the owner's space look, with one flat layout as cheap on a TV as C was; text stays HTML.
- Bad: #512's colour, type and icon tokens, the contrast table and the accessibility review are
  redone before the mockups; the household's child loses C's bigger type, so the
  mockups must show the focused poster readable at 3 m.
- Neutral: ADR-0042 is kept as history; the wireframes (#398) and the TV focus map (#520) stand,
  their layout options scored "fit with C" are not rescored; Nunito, Phosphor and the coral and
  butter colours retire with the token change.
