# Design system

The tokens, components, wording, accessibility review and handoff specs of the PopCornTV
redesign (epic #401, step 6 of the design study, #399), built on art direction C (ADR-0042).

- Status: **proposed** — awaiting the owner's validation gate. The repository part is complete;
  the Penpot library is not drawn yet (see § Penpot).
- Date: 2026-12-17.

## Files

| File | Content |
|---|---|
| [`tokens/`](tokens/) | The token master, DTCG 2025.10 JSON, five sets |
| [`contrast-pairs.json`](contrast-pairs.json) | The colour pairs to check, each with its threshold or its exemption |
| [`contrast-table.generated.md`](contrast-table.generated.md) | 33 colour pairs, computed from the tokens, 0 failing |
| [`component-inventory.md`](component-inventory.md) | Every component, where it is used, its variants and states |
| [`ux-writing.md`](ux-writing.md) | Voice, rules and the French and English strings of the fixed interface |
| [`accessibility-review.md`](accessibility-review.md) | WCAG 2.2 AA review of the system |
| [`handoff.md`](handoff.md) | Measurements, behaviour and motion for #400 |

## Source of truth

Stated once here; every other document links to this section.

- **Master**: `tokens/*.tokens.json` ([ADR-0048](../../architecture/decisions/0048-dtcg-json-as-the-design-token-master.md),
  which supersedes decision 2 of ADR-0037).
- **Direction**: repository → Penpot (token import) and repository → `apps/web/src/styles/tokens.css`
  (generated in #400). Neither target is edited by hand; a token changes in a pull request on the
  JSON.
- **Check in the gate**: `scripts/check-design-tokens.mjs` (`node scripts/check-design-tokens.mjs`,
  `--write` regenerates the table) refuses an invalid token, a broken alias, a viewport set whose
  names differ from the other, a contrast pair under its threshold and a stale generated table.
- **Drift check with Penpot**: manual at each handoff and each build QA — export the Penpot
  tokens and compare them with the JSON — until #489 automates the comparison.

## Token sets

| Set | File | Holds | Applies |
|---|---|---|---|
| Primitive | `primitive.tokens.json` | Raw scales: colour (OKLCH with an sRGB hex), type, space, size, radius, stroke, shadow, motion, z, breakpoints | Always, never used by a component directly |
| Semantic | `semantic.dark.tokens.json` | Roles: background, surface, text, action, focus, status, progress, skeleton, scrim | Always (single dark theme, ADR-0042) |
| Viewport web | `viewport.web.tokens.json` | Type styles, control height, target 44 px, gutters, poster and profile sizes | Below 1920 px |
| Viewport TV | `viewport.tv.tokens.json` | The same names with TV values: body 30 px, target 72 px, 5 % safe margin | TV app, 1920 × 1080 |
| Component | `component.tokens.json` | Per-component aliases (button, poster, chip, sheet, dialog, player) | Always |

Rules: a component reads semantic, viewport or component tokens only; a semantic token is an
alias of a primitive; the two viewport sets hold the same names, so one layout serves both (D1 B).
Motion: `duration.press` 120 ms, `duration.ui` 150 ms, `duration.focus` 260 ms,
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

Sensitivity: B leads only if rework and effort together outweigh twice the unblocking and value
weights. #445 is mostly covered by #487. Order after this brick: #446, then #447.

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

### Recorded elsewhere

- Token source: [ADR-0048](../../architecture/decisions/0048-dtcg-json-as-the-design-token-master.md) (435/500).
- Player controls, track panel, next episode (D5): [ADR-0049](../../architecture/decisions/0049-custom-player-controls-with-an-in-player-track-panel.md) (420, 440, 435).

## Penpot

- Files created in `50_work`: `06_foundations` (shared library) and `06_components`, both empty.
- Not done: token import, the foundations boards, the component sheets (web and TV), PNG exports.
  The Penpot MCP entry is missing from the workstation configuration; drawing resumes when the
  owner restores it.
- After validation the files move to `01_foundations` and `10_components`.

## Exit check

- [x] Three token levels, DTCG JSON, parsed without error.
- [x] Contrast table computed, no failing pair.
- [x] Every component of the inventory has every state or "n/a" with a reason.
- [x] Source of truth, direction and drift check stated once.
- [x] UX writing in French and English; accessibility review; handoff specs.
- [ ] Penpot library drawn from the tokens and exported.
- [ ] Owner validation.
