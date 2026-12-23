# Redesign — art direction: moodboard and four style tiles

Four candidate looks for the redesigned front end, drawn as style tiles, compared by an MCDA, so
one direction can be recorded in ADR-0042, then ADR-0052.

- Status: **decided** — direction D, rendered flat, chosen by the owner on 2026-12-22, recorded in
  [ADR-0052](../decisions/0052-adopt-the-flat-spatial-gallery-art-direction.md); it supersedes
  direction C of
  [ADR-0042](../decisions/0042-adopt-the-evening-living-room-art-direction.md) (2026-12-09). Directions validated
  by the owner on 2026-11-23 (#397); tiles and boards drawn
  2026-11-26 (§ 5); direction D added by the owner on 2026-12-09 and rendered from three.js;
  household preference test dropped by the owner on 2026-12-09, the MCDA alone decides (§ 4).
- Date: 2026-11-23.
- Scope: epic #401, phase 3. Feeds the wireframes (#398) and the design system (#399).
- Inputs: the [brief](../../requirements/04-redesign-brief.md) (D1 TV-ready responsive, D2 dark
  only, D3 French and English, NFR-11, NFR-13, NFR-14, NFR-15), the
  [benchmark](redesign-benchmark.md), the [personas](../../requirements/06-personas.md), the
  [screen inventory](redesign-screen-inventory.md), ADR-0004 (current look), ADR-0037 (Penpot).
- Rules: written references and links only, no third-party image in this repository; contrast
  values below are measured on the Penpot tiles (WCAG 2.2 relative luminance).

## 1. Fixed for every tile

- **Mode**: catalog, title and player are surfaces where the content leads and the interface
  recedes; administration is a task surface (density, consistency). A tile styles the first;
  the second inherits its tokens.
- **Invention level**: a redesign, so each tile is a full direction. ADR-0004's "velvet house" is
  evidence, not a look to polish; tile A is its evolution because #397 asks for one.
- **Constraints**: dark only; TV breakpoint 1920 × 1080 with a 5 % safe margin and body ≥ 28 px;
  WCAG 2.2 AA (text ≥ 4.5:1, focus indicator ≥ 3:1 and never colour-only); French strings
  drawn (longer than English); fonts self-hosted under an open licence; reduced motion keeps
  fades only (G7).
- **What each tile shows** (owner, 2026-11-23): palette with roles and contrast; type scale at
  TV and phone size; icon set; image treatment (poster, backdrop, veil under text); poster states
  including focus; buttons; motion principles; then four boards — a home hero at TV 1920, a row
  at phone 390, the player controls (style only, D5 decided in ADR-0051, #399) and *Who's watching?* with
  the child badge.

## 2. The four directions

### A — Velvet house, refined

- **Idea**: the cinema hall — seat-velvet red marks the action, gold hairlines frame the focus.
- **Colour**: ground `#0e0b0d` warm black; surface `#1c1418`; ink `#f3ece6` (16.7:1); muted ink
  `#a89ea0` (7.5:1); red fill `#b3122e` for the one primary action (white text 6.9:1); gold
  `#c9a24a` for focus and stars (8.2:1). Navy and violet of ADR-0004 v2 are dropped: one accent
  and one focus colour.
- **Type**: Inter only (OFL, already self-hosted); titles bold with tight tracking; TV scale
  display 72 / title 48 / body 28 / meta 24 px, phone 32 / 24 / 16 / 13 px.
- **Icons**: Lucide (ISC), 1.5 px stroke.
- **Image**: backdrop dimmed under a black veil from the left edge; square-ish posters, 4 px
  radius.
- **Focus and motion**: card scales 1.06 with a 3 px gold ring, 180 ms ease-out; reduced motion:
  ring only.
- **Boldness spent on**: the red primary action, nowhere else.

### B — Projection booth

- **Idea**: the projector beam is the focus — the chosen poster is lit, the rest stays in the
  dark.
- **Colour**: ground `#0b0d10` cold black; surface `#161a20`; beam ink `#f4efe4` (17:1); muted
  ink `#8f96a3` (6.5:1); amber fill `#f2a93b` for the primary action (dark text 9.3:1).
- **Type**: Barlow Condensed (OFL) for titles and buttons, Inter for body; the condensed face
  keeps long French titles on one line of a TV row; TV display 88 / title 56 / body 28 / meta 24 px,
  phone 40 / 28 / 16 / 13 px.
- **Icons**: Tabler outline (MIT), 2 px stroke, square caps.
- **Image**: unfocused posters dimmed to 55 % brightness; the backdrop cross-fades to the focused
  title; 2 px radius.
- **Focus and motion**: the focused poster brightens and grows 1.08 with a 2 px beam-white ring,
  220 ms; reduced motion: brightness change only, no scale.
- **Boldness spent on**: the light-and-shadow contrast between the focused poster and the rest.
- **Watch**: dimmed posters must stay recognisable; a child may not read condensed capitals.

### C — Evening living room

- **Idea**: the family sofa — big soft posters and round shapes, readable by a child from across
  the room.
- **Colour**: ground `#121a2e` night blue; surface `#1c2640`; ink `#f5efe8` (15.2:1); muted ink
  `#a9b3cc` (8.3:1); coral fill `#ff7a5c` for the primary action (night-blue text 6.8:1); butter
  yellow `#ffd36e` for focus (12.2:1).
- **Type**: Nunito (OFL), rounded; TV display 72 / title 52 / body 30 / meta 24 px, phone 34 / 26 / 17 / 14 px.
- **Icons**: Phosphor bold (MIT), rounded ends.
- **Image**: posters with 14 px radius; backdrop under a night-blue veil; pill buttons.
- **Focus and motion**: card grows 1.10 with a 5 px butter ring and a soft spring, 260 ms;
  reduced motion: ring only.
- **Boldness spent on**: the size of the focused poster and its thick ring.
- **Watch**: the competitor test is weakest here (other family apps look alike).

### D — Spatial gallery

- **Idea**: a gallery in the dark — posters are glass slabs on a reflective floor, an aurora
  lights the room, the chosen title steps out towards the viewer. Asked by the owner on 2026-12-09
  ("une version ultra design inspirée de three.js").
- **Colour**: ground `#05060b` deep black; surface `#0f1220` (glass panels); raised `#191d30`
  (menus, cards); ink `#eef1ff` (18.0:1 on ground, 14.8:1 on raised); muted ink `#97a0c3` (7.8:1
  on ground, 6.5:1 on raised); cyan `#5ce1ff` for the one primary action and the focus (ground
  text on cyan 13.2:1, cyan on raised 10.9:1); aurora violet `#8b7bff` for light only, never text.
- **Type**: Space Grotesk 700 (OFL) for display and titles, Inter for body; TV display 80 / title
  52 / body 28 / meta 24 px, phone 34 / 24 / 16 / 13 px.
- **Icons**: Iconoir (MIT), 1.5 px stroke.
- **Image**: posters as rounded glass slabs (clearcoat, faint iridescence) with their reflection
  on a floor drawn with a faint emissive cyan grid; unfocused posters at 50 % light; depth fog
  fades the far ones into the ground, every title stays sharp; an aurora sky with light curtains
  behind; backdrop parallax 2 % at most; slow dust particles; display titles in an ink-to-cyan
  gradient.
- **Focus and motion**: the focused poster moves forward, turns to face the viewer and grows
  1.06, lit by a cyan spot light that leaves a pool on the floor, with a cyan emissive rim under
  strong bloom, 240 ms ease-out. Reduced motion, or no WebGL: the
  same layout flat in 2D, cyan ring only.
- **Rules**: text stays HTML over the canvas (screen readers, zoom, subtitles); the 3D never
  carries information; the player has no 3D (glass controls only). Flat D (ADR-0052) changes
  this: the player chrome sits on the veil gradient, glass is limited to the top bar and the
  phone tabs.
- **Performance budget**: pixel ratio 1 on TV; about 130 draw calls and 15 000 triangles per board
  (measured on the WebGL 2 backend, § 5); the scene renders only while it changes.
- **Boldness spent on**: the depth — the focused poster leaves the row.
- **Watch**: the 3D must not compete with the artwork; frame rate on a TV GPU is unmeasured (the
  boards are rendered by a software GPU); two layouts to build and keep in step (3D and the 2D
  fallback).

## 3. Moodboard (references, links only)

| Direction | References |
|---|---|
| A | A single-screen cinema hall: red velvet seats, gold trim, dark walls; [Inter](https://rsms.me/inter/) |
| B | A projection booth and the visible beam through the dark; title cards of condensed lettering; [Barlow](https://github.com/jpt/barlow) |
| C | A living room at night, soft lamps, a sofa facing the TV; [Nunito](https://github.com/googlefonts/nunito) |
| D | A dark gallery with glass display cases and a polished floor; the [three.js examples](https://threejs.org/examples/); [Space Grotesk](https://github.com/floriankarsten/space-grotesk) |

Icon sets: [Lucide](https://lucide.dev), [Tabler](https://tabler.io/icons),
[Phosphor](https://phosphoricons.com), [Iconoir](https://iconoir.com). Contrast checked with the WCAG 2.2 relative-luminance
formula.

## 4. MCDA

Six criteria: the five of the first review plus *performance on TV hardware and build cost*,
added with direction D. The owner validated the balanced weights on 2026-12-09: **C wins at 425**.

| Criterion | Weight | A | B | C | D |
|---|---:|---:|---:|---:|---:|
| Strong identity (the owner's "en mettre plein la vue") | 25 | 4 | 5 | 3 | 5 |
| TV legibility at 3 m | 20 | 4 | 4 | 5 | 4 |
| Use by a child | 15 | 3 | 3 | 5 | 4 |
| Accessibility AA | 15 | 5 | 4 | 4 | 4 |
| Long French titles | 10 | 3 | 5 | 4 | 3 |
| Performance on TV hardware and build cost | 15 | 5 | 4 | 5 | 2 |
| **Total /500** | 100 | **405** | **420** | **425** | **385** |

Scores, one line each:

- **Identity**: B and D are unlike any competitor (beam, depth); A is a polished classic; C looks
  like other family apps.
- **TV at 3 m**: C has the biggest type and ring; the others hold body 28 px.
- **Child**: C is round and big; D's focused poster leaves the row, hard to miss; A and B rely on
  a thin ring or a light change.
- **AA**: A has the highest contrasts; B dims posters, C's butter ring and D's glow need care
  around reduced motion.
- **French titles**: B's condensed face keeps them on one line; Space Grotesk and Inter wrap.
- **Performance and cost**: A and C are flat CSS; B cross-fades a backdrop; D needs WebGL on the
  TV, an unmeasured frame rate and a second 2D layout.

Sensitivity (recomputed for each weight set):

| Weight set (identity / TV / child / AA / French / performance) | A | B | C | D |
|---|---:|---:|---:|---:|
| Balanced, proposed: 25 / 20 / 15 / 15 / 10 / 15 | 405 | 420 | **425** | 385 |
| Identity first: 35 / 20 / 10 / 10 / 10 / 15 | 405 | **435** | 410 | 395 |
| Family first: 20 / 20 / 25 / 15 / 10 / 10 | 390 | 405 | **435** | 390 |
| Identity, no performance: 40 / 20 / 10 / 15 / 15 / 0 | 390 | **445** | 390 | 425 |

- **B against C**: B − C = 2·w(identity) + w(French) − w(TV) − 2·w(child) − w(performance); B leads
  when that is positive.
- **D against B**: D − B = w(child) − 2·w(French) − 2·w(performance); D overtakes B only when the
  child weighs more than twice French titles and performance together.

## 5. The drawn tiles

A, B and C are drawn in Penpot, file *02 · Art direction*, one page per direction; 15 boards
exported to [`docs/design/style-tiles/`](../../design/style-tiles/) (256-colour PNG). D is a live
three.js scene, [`d-spatial-gallery/index.html`](../../design/style-tiles/d-spatial-gallery/index.html)
(three r187, WebGPU renderer, WebGL 2 fallback), rendered to its 5 boards by
[`render.mjs`](../../design/style-tiles/d-spatial-gallery/render.mjs); it is a design prototype,
not product code. Content is fictional: invented French titles, persona names only, no artwork.

| Board | A — Velvet house | B — Projection booth | C — Evening living room | D — Spatial gallery |
|---|---|---|---|---|
| Style tile | [tile](../../design/style-tiles/a-velvet-house-tile.png) | [tile](../../design/style-tiles/b-projection-booth-tile.png) | [tile](../../design/style-tiles/c-evening-living-room-tile.png) | [tile](../../design/style-tiles/d-spatial-gallery-tile.png) |
| Home hero, TV 1920 | [home](../../design/style-tiles/a-velvet-house-home-tv.png) | [home](../../design/style-tiles/b-projection-booth-home-tv.png) | [home](../../design/style-tiles/c-evening-living-room-home-tv.png) | [home](../../design/style-tiles/d-spatial-gallery-home-tv.png) |
| Player controls, TV 1920 | [player](../../design/style-tiles/a-velvet-house-player-tv.png) | [player](../../design/style-tiles/b-projection-booth-player-tv.png) | [player](../../design/style-tiles/c-evening-living-room-player-tv.png) | [player](../../design/style-tiles/d-spatial-gallery-player-tv.png) |
| *Qui regarde ?*, TV 1920 | [profiles](../../design/style-tiles/a-velvet-house-profiles-tv.png) | [profiles](../../design/style-tiles/b-projection-booth-profiles-tv.png) | [profiles](../../design/style-tiles/c-evening-living-room-profiles-tv.png) | [profiles](../../design/style-tiles/d-spatial-gallery-profiles-tv.png) |
| Home row, phone 390 | [phone](../../design/style-tiles/a-velvet-house-home-phone.png) | [phone](../../design/style-tiles/b-projection-booth-home-phone.png) | [phone](../../design/style-tiles/c-evening-living-room-home-phone.png) | [phone](../../design/style-tiles/d-spatial-gallery-home-phone.png) |

Every TV board shows the 5 % safe area as a dashed guide. Observations from drawing:

- **B** holds the longest French title on one TV line; its uppercase labels need about 15 % more
  button width than Inter.
- **C** Nunito is the widest face: the subtitle cue and the nav needed more room.
- **A** is the quietest; its gold focus ring reads well on the red button but is thin at 3 m.
- **D** draw calls and triangles on the WebGL 2 backend: tile 114 / 10 089, home 130 / 15 361,
  profiles 94 / 4 755, phone 104 / 4 725; the player has no 3D. Frame rate not measured: the boards
  are rendered by a software GPU (SwiftShader); a reading on the target TV is due before #399.

## 6. Next steps

1. The design system (#399) carries flat D since 2026-12-22 (ADR-0052, #481): tokens in DTCG JSON
   (ADR-0050), the boldness spent on the focused poster's ring, glow and the glass bars.
2. The wireframes (#398) stay grey; flat D applies from the mockups (#481).
