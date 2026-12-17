# ADR-0050 — DTCG JSON in the repository as the design token master

The redesign tokens live in Design Tokens Community Group (DTCG) JSON files under
`docs/design/design-system/tokens/`; Penpot and, from #400, the CSS are generated from them.

- Status: proposed (awaiting the owner's validation at the #399 gate)
- Date: 2026-12-17
- Deciders: owner
- Supersedes: decision 2 of [ADR-0037](0037-penpot-design-tool-and-token-direction.md)
  (`tokens.css` as the source, Penpot as a hand-made mirror). Decisions 1 and 3–6 stand.
- Related: #399 (refined plan: "re-check the token source decision of ADR-0037 against DTCG
  format 2025.10 if Penpot can import or export it"), [ADR-0042](0042-adopt-the-evening-living-room-art-direction.md),
  [design system](../../design/design-system/README.md)

## Context

ADR-0037 scored a DTCG JSON source 380 against 415 for `tokens.css`, for two reasons: a generator
had to feed two targets, and the JSON import / export of the Penpot interface "was not tested".
Three facts changed:

- The DTCG format reached its first stable version, 2025.10 (`$value`, `$type`, aliases
  `{group.token}`, `duration` and `cubicBezier` types for motion, composite types typography,
  shadow, border, transition and gradient).
- Penpot imports and exports token sets and themes as one DTCG JSON file (`$themes`,
  `$metadata`, one key per set), so Penpot is no longer a target to generate by hand.
- The redesign replaces the 75 flat tokens of ADR-0004 by about 180 tokens in three levels
  (primitive, semantic, component) and two viewport sets (web, TV). Mirroring them by hand, with
  the re-apply quirk of the plugin API (#407), costs far more than the 26 tokens of the spike.

`apps/web/src/styles/tokens.css` still holds the shipped ADR-0004 look and is rewritten by #400
whatever the source.

## Options

- **A**: `tokens.css` is the source; Penpot is mirrored by hand (ADR-0037 as it stands).
- **B**: Penpot is the source; the code is fed from its export.
- **C**: DTCG JSON in the repository is the master; Penpot imports it; #400 generates
  `tokens.css` from it.

## Matrix

Criteria and weights are those the owner validated for ADR-0037 decision 2. V = verified,
E = estimated.

| # | Criterion | Weight | A | B | C |
|---|---|---:|---|---|---|
| 1 | Coverage of the token set | 30 | **5** V: CSS expresses every value | **2** V: no rem, motion or media variants (spike) | **4** E: motion and composites are DTCG types; viewport variants are sets; `clamp()` needs a convention |
| 2 | Traceability in git and the gate | 25 | **5** V | **2** V: lives in a database | **5** V: reviewed diff, one file per set |
| 3 | Effort | 20 | **2** E: about 180 tokens typed twice, in two viewport sets | **2** E: export pipeline to build | **4** E: one import in Penpot, one small generator in #400 |
| 4 | Design comfort | 15 | **2** V: values typed twice | **5** V: edit where you draw | **4** E: nothing typed twice; a change still starts in a pull request |
| 5 | Tool independence | 10 | **5** V | **1** V | **5** V: open format read by Style Dictionary, Penpot and Tokens Studio |
|   | **Σ** | **100** | | | |

| Points | A | B | C |
|---|---:|---:|---:|
| 1 (30) | 150 | 60 | 120 |
| 2 (25) | 125 | 50 | 125 |
| 3 (20) | 40 | 40 | 80 |
| 4 (15) | 30 | 75 | 60 |
| 5 (10) | 50 | 10 | 50 |
| **Total / 500** | **395** | **235** | **435** 🏆 |

Sensitivity: A leads only if the coverage weight exceeds twice the sum of the effort and comfort
weights (above 70 with 20 and 15). If the Penpot interface import fails on the pinned version,
effort C falls to 3 (load through the plugin API with a script) and C keeps 415 against 395.

## Decision

**C**.

- Master: `docs/design/design-system/tokens/*.tokens.json`, DTCG 2025.10, five sets —
  `primitive`, `semantic.dark`, `viewport.web`, `viewport.tv`, `component`.
- Direction: repository → Penpot (import) and repository → `tokens.css` (generated in #400).
  Never the other way in the same pull request.
- A token changes in a pull request that updates the JSON, the contrast table and the component
  sheet together.
- Drift check at handoff and at design QA: Penpot export against the repository files, for the
  types Penpot holds; durations and easings are checked against the JSON only.
- `tokens.css` stays the source of the **shipped** interface until #400 replaces it by the
  generated file; nobody edits both.

## Fallback

**A** (395/500): keep ADR-0037 decision 2. Activation cost: write the 180 tokens into
`tokens.css` by hand and mirror them in Penpot.

## Consequences

- The Penpot import of the multi-set file is still to be proven on the pinned Penpot version
  (the spike did not test it); the proof is part of the #399 validation gate.
- `scripts/check-design-tokens.mjs` resolves the aliases, validates the sets and recomputes the
  contrast table in the local gate (#399); the comparison with a Penpot export is #489.
- The brief § 10 and the art-direction next steps name the JSON files instead of `tokens.css`.
