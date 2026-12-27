# Design study — map

Where each step of the front-end redesign study (epic #401, skill `design-study` § 2) lives in
this repository and in Penpot, and how far it has gone. The study keeps the project's existing
places (`docs/requirements/`, `docs/architecture/specs/`) instead of moving them under
`docs/design/`, so no link breaks.

## Steps

| # | Step | Deliverable | Issue | Status |
|---|---|---|---|---|
| 1 | Discovery | [UI audit](../architecture/qa/2026-11-20-ui-review-web.md), [player audit](../architecture/qa/2026-11-22-ui-review-player.md), [benchmark](../architecture/specs/redesign-benchmark.md) | #378, #395 | Done |
| 2 | Definition | [Brief](../requirements/04-redesign-brief.md), [personas](../requirements/06-personas.md), [MoSCoW](../requirements/07-redesign-moscow.md), [use cases](../architecture/diagrams/redesign/01-use-case.md) | #395 | Done |
| 3 | Information architecture | [IA](../architecture/specs/redesign-information-architecture.md), [screen inventory](../architecture/specs/redesign-screen-inventory.md), [activity diagrams](../architecture/diagrams/redesign/) | #396 | Done |
| 4 | Low-fidelity wireframes | [Layout options and boards](wireframes/2026-12-12-layout-options.md); [TV focus map](wireframes/2026-12-18-tv-focus-map.md); Penpot `20_surfaces/04_wireframes` (focus overlay #496) | #398, #446 | Done; focus map proposed |
| 5 | Art direction | [Spec](../architecture/specs/redesign-art-direction.md), [ADR-0052](../architecture/decisions/0052-adopt-the-flat-spatial-gallery-art-direction.md) (direction D, flat; supersedes C of [ADR-0042](../architecture/decisions/0042-adopt-the-evening-living-room-art-direction.md)), [style tiles](style-tiles/); Penpot `90_archive/02_art-direction` | #397, #481 | Done; redecided 2026-12-22 |
| 6 | Design system | [Design system](design-system/README.md): tokens ([ADR-0050](../architecture/decisions/0050-dtcg-json-as-the-design-token-master.md)), [components](design-system/component-inventory.md), [UX writing](design-system/ux-writing.md), [accessibility review](design-system/accessibility-review.md), player ([ADR-0051](../architecture/decisions/0051-custom-player-controls-with-an-in-player-track-panel.md)); Penpot `01_foundations`, `10_components` (to draw) | #399 | Repository part proposed; Penpot library pending |
| 7 | High-fidelity mockups | `07-mockups.md`, `mockups/` | #481 | Planned |
| 8 | Interactive prototype | `08-prototype.md` | #411 | Planned |
| 9 | User and accessibility tests | [Test plan](09-test-plan.md); report in `docs/architecture/qa/` | #411 | Plan proposed; no session run |
| 10 | Developer handoff | [Component handoff](design-system/handoff.md) (#399); screen specs with the mockups | #399, #481, #400 | Components proposed |
| 11 | Build QA | `docs/architecture/qa/` | #400 | Planned |
| 12 | Measure and iterate | `12-measure.md` | #412 | Planned |

Requirement → screen → component → test links: [traceability matrix](../architecture/traceability-matrix.md).

## Penpot workspace

Team `PopCornTV` on the homelab Penpot; project ids in [`CLAUDE.md`](../../CLAUDE.md) § Penpot.

- `00_readme` — map of the workspace; `01_benchmark` holds the competitor screenshots (private,
  [benchmark § 8](../architecture/specs/redesign-benchmark.md)).
- `01_foundations` — tokens, type, colour, grid (from #399).
- `10_components` — the component library (from #399).
- `20_surfaces` — validated screens: `04_wireframes`.
- `50_work` — the step being drawn; empty between steps.
- `90_archive` — closed or superseded work: `02_art-direction` (directions A–D), `99_spikes`.

Flow: draw in `50_work` → owner validates → move the file to `20_surfaces` (or
`01_foundations` / `10_components`) → a superseded file goes to `90_archive`.
