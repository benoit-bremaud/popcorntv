# Local review — popcorntv (branch docs/398-wireframe-every-inventoried-screen)

The pre-push review of the #398 wireframe branch: docs only, no blocking finding.

- Date: 2026-12-13
- Commit: 2110750
- Scope: branch diff `origin/main...HEAD` — `CLAUDE.md` (Penpot section),
  `docs/design/wireframes/2026-12-12-layout-options.md`
- Checks run: CI mirror (`just check`) · secrets · SonarQube · diff read (docs)
- Verdict: ship as-is · Must 0 · Should 0 · Nice 1

## Adversarial review (#236)

- Not run: docs-only diff; owner rule 2026-11-10 keeps the adversarial review for code PRs.
- Optional second review (owner's own account): not run (never a gate step).

## Pre-merge gate (head SHA 2110750)

| Step | Result |
|---|---|
| 0 CI mirror | n/a — no GitHub Actions (owner rule 2026-11-07) |
| 1 Tests | ✅ `just check` green: shared 162, server 1062, web 513, Python 350 + 136, local-ci 74 |
| 2 Coverage | web 98.61 % stmts / 94.05 % branches / 98.27 % funcs / 99 % lines (floor 80) · docs ⏸ deferred to the pre-merge run (`--push`) |
| 3 SonarQube | ✅ PASSED (project `popcorntv`, scanned on 2110750) |
| 4 Secrets | ✅ gitleaks clean (`origin/main..HEAD`, 7 commits) · tracked env files are examples only · diff read: Penpot team, project and file ids are identifiers, not credentials; no key |
| 5 E2E/smoke | ⏸ deferred to the pre-merge run (`--push`) |

- Gate: `--push`: **pre-push green** — `just check` passed, doc coverage and E2E deferred.

## 🔴 Must Have

_None._

## 🟡 Should Have

_None._

## 🔵 Nice to Have

- `CLAUDE.md:59` `[docs]` · The *Git / GitHub* section still says the repository turns private
  after the first production deployment, against ADR-0005 (public by default). Pre-existing,
  outside this diff · filed as #479.

## ⚪ Disagree / Intentional

- `CLAUDE.md:65` `[security]` · The tailnet hostname of the homelab Penpot is published · it is
  reachable on the tailnet only and names no credential; the key stays in the user scope.

## Per-dimension summary

- Docs: the board tables match the Penpot page (boards listed by name and checked by export).
- Security: no secret; ids and a tailnet-only hostname.
- Design, tests, correctness: n/a (no code).
