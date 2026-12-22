# Design system

The tokens, components, wording, accessibility review and handoff specs of the PopCornTV
redesign (epic #401, step 6 of the design study, #399), built on art direction C (ADR-0042), then moved to flat direction D (ADR-0052) on 2026-12-22 in
#481: colour, type, icon and focus-motion tokens.

- Status: repository part **validated** by the owner on 2026-12-17; the Penpot library is drawn
  in #496 (see § Penpot).
- Date: 2026-12-17.

## Files

| File | Content |
|---|---|
| [`tokens/`](tokens/) | The token master, DTCG 2025.10 JSON, five sets |
| [`contrast-pairs.json`](contrast-pairs.json) | The colour pairs to check, each with its threshold or its exemption |
| [`contrast-table.generated.md`](contrast-table.generated.md) | 47 colour pairs, computed from the tokens, 0 failing |
| [`component-inventory.md`](component-inventory.md) | Every component, where it is used, its variants and states |
| [`ux-writing.md`](ux-writing.md) | Voice, rules and the French and English strings of the fixed interface |
| [`accessibility-review.md`](accessibility-review.md) | WCAG 2.2 AA review of the system |
| [`handoff.md`](handoff.md) | Measurements, behaviour and motion for #400 |

## Source of truth

Stated once here; every other document links to this section.

- **Master**: `tokens/*.tokens.json` ([ADR-0050](../../architecture/decisions/0050-dtcg-json-as-the-design-token-master.md),
  proposed; once accepted it supersedes decision 2 of ADR-0037).
- **Direction**: repository → Penpot (token import) and repository → `apps/web/src/styles/tokens.css`
  (generated in #400). Neither target is edited by hand; a token changes in a pull request on the
  JSON.
- **Check in the gate**: `scripts/check-design-tokens.mjs` (`node scripts/check-design-tokens.mjs`,
  `--write` regenerates the table) refuses an unknown type or a value of the wrong shape, an alias
  to another type, a missing alias or one that reaches a higher layer, a colour hex that does not
  match its components, a viewport set whose names or types differ from the other, a contrast
  pair under its threshold, an exemption without a reason and a stale generated table.
- **Drift check with Penpot**: manual at each handoff and each build QA — export the Penpot
  tokens and compare them with the JSON — until #489 automates the comparison.

## Token sets

| Set | File | Holds | Applies |
|---|---|---|---|
| Primitive | `primitive.tokens.json` | Raw scales: colour (OKLCH, or sRGB for white and the avatar colours, each with its hex), type, space, size, radius, stroke, shadow, motion, z, breakpoints | Always; colours never read by a component directly |
| Semantic | `semantic.dark.tokens.json` | Roles: background, surface, text, action, focus, status, progress, skeleton, scrim | Always (single dark theme, ADR-0052) |
| Viewport web | `viewport.web.tokens.json` | Type styles, control height, target 44 px, gutters, poster and profile sizes | Web shell, any width (a 1920 px window included) |
| Viewport TV | `viewport.tv.tokens.json` | The same names with TV values: body 28 px, target 72 px, 5 % safe margin | TV shell, 1920 × 1080 |
| Component | `component.tokens.json` | Per-component aliases (button, avatar, poster, chip, sheet, dialog, player) | Always |

Rules (the checker enforces the alias direction):

- A colour reaches a component through a semantic or component token, never as a primitive.
- Non-colour primitive scales — `font`, `space`, `size`, `radius`, `stroke`, `shadow`, `z`,
  `duration`, `ease`, `scale` — may be read directly; a component token exists only when a value
  is specific to one component.
- An alias points down only: primitive → nothing, semantic → primitive, component → semantic or
  primitive, viewport → primitive.
- The two viewport sets hold the same names and types, so one layout serves both (D1 B).
- Translucency stays in the colour tokens that need it (`color.scrim`, `color.veil`,
  `color.hover-overlay`, `color.glass.fill`, `color.glass.edge`) and in `shadow.glow`; there is no
  opacity scale.

Motion: `duration.press` 120 ms, `duration.ui` 150 ms, `duration.focus` 240 ms,
`duration.overlay` 300 ms, `ease.out` for anything entering or answering an input.

## Choices made in this brick

Scores 0–5, weights sum to 100, total out of 500.

### Which brick first

| Criterion | Weight | A: #399 now | B: #446 first | C: #447 first | D: #394 first | E: #429 first |
|---|---:|---|---|---|---|---|
| Unblocks the next bricks | 30 | 5 — #481, #411, #400 wait on it | 3 | 3 | 2 | 2 |
| Rework risk afterwards | 25 | 3 — tree test may rename a path | 4 | 2 | 5 | 4 |
| Doable without participants | 20 | 5 | 5 | 5 | 5 | 1 — needs testers |
| Value for #400 | 15 | 5 | 3 | 3 | 3 | 3 |
| Effort | 10 | 2 | 4 | 4 | 3 | 2 |
| Total /500 | 100 | **420** | 375 | 325 | 360 | 245 |

Sensitivity: B leads only if the rework weight plus twice the effort weight exceeds twice the
unblocking and value weights together (45 against 90 here). #445 is mostly covered by #487. Order after this brick: #446, then #447.

### Scope of #399

| Criterion | Weight | A: design system here, mockups in #481 | B: both in #399 | C: three issues |
|---|---:|---|---|---|
| Reviewable pull request | 25 | 4 | 2 | 5 |
| One clear validation gate per step | 25 | 5 — matches steps 6 and 7 of the study | 3 | 3 |
| No duplicate issue | 20 | 5 — #481 exists | 4 | 4 |
| Speed to #400 | 15 | 4 | 3 | 2 |
| Tracking overhead | 15 | 4 | 5 | 2 |
| Total /500 | 100 | **445** | 325 | 340 |

Sensitivity: C leads only if pull request size weighs more than about 60.

### Where the token tooling lives

| Criterion | Weight | A: JSON by hand now, tested checker as its own issue | B: commit a Python generator now | C: commit a Node checker now |
|---|---:|---|---|---|
| Keeps this brick a document review | 30 | 5 | 1 — code review and tests in a design brick | 2 — one script and its tests |
| Drift caught by the gate | 30 | 2 — manual until the issue lands | 4 | 5 |
| One source, no second copy of a value | 20 | 5 | 3 — values live in the generator too | 5 |
| Fits the repository's tooling | 20 | 4 | 3 | 5 — `scripts/tests/*.test.mjs` |
| Total /500 | 100 | 390 | 270 | **410** |

Sensitivity: A leads only if "document review" weighs more than about 34 against 26 for the gate
criterion. C makes this a code pull request: adversarial review and coverage floors apply. The
comparison with a Penpot export is not in C; it is #489.

### Which primitives a component may read

| Criterion | Weight | A: semantic or component tokens only | B: colours through semantic or component tokens, other scales direct | C: no rule |
|---|---:|---|---|---|
| A theme change touches roles only | 35 | 5 | 5 — themes change colours, not spacing | 1 |
| No alias written only to obey the rule | 25 | 1 — one alias per spacing, radius, z | 5 | 5 |
| A component value is found in one place | 20 | 4 | 4 | 2 |
| The checker can enforce it | 20 | 3 — needs a per-component allow list | 3 — layer order for aliases; a colour read by a component is caught in review | 1 |
| Total /500 | 100 | 340 | **440** | 220 |

Sensitivity: A leads only if a second theme changed the spacing too, which ADR-0052 rules out (dark only).
The avatar palette (`avatar.fill.*`) is an identity palette: it aliases its primitives directly
because a profile keeps its colour whatever the theme.

### Recorded elsewhere

- Token source: [ADR-0050](../../architecture/decisions/0050-dtcg-json-as-the-design-token-master.md) (435/500).
- Player controls, track panel, next episode (D5): [ADR-0051](../../architecture/decisions/0051-custom-player-controls-with-an-in-player-track-panel.md) (420, 440, 435).

## Penpot

- Files created in `50_work`: `06_foundations` (shared library) and `06_components`, both empty.
- Not done: token import, the foundations boards, the component sheets (web and TV), PNG exports.
  The Penpot MCP entry is missing from the workstation configuration; the drawing is #496, resumed
  when the owner restores it.
- After validation the files move to `01_foundations` and `10_components`.

## Exit check

- [x] Three token levels, DTCG JSON, parsed without error.
- [x] Contrast table computed, no failing pair.
- [x] Every component of the inventory lists its states, or "n/a" with a reason.
- [x] Source of truth, direction and drift check stated once.
- [x] UX writing in French and English; accessibility review; handoff specs.
- [ ] Penpot library drawn from the tokens and exported (#496).
- [x] Owner validation of the repository part (2026-12-17).
