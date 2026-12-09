# Local review — on-demand movie source search

Opening a missing film's sheet searches configured indexers and exposes provisional status without starting retrieval.

- Date: 2026-11-28
- Issue: #310, slice 1 of #306.
- Scope: `origin/main...9ee5dea`, starting from the existing implementation `64033ac`.
- Checks: independent correctness, architecture, documentation and test-quality reviews; security diff inspection; local execution.
- Implementation verdict: Must 0, Should 0, Nice 0 after corrections. Pre-push execution passed; the signed pre-merge qualification remains required below.

## Delivered behaviour

- Authenticated sheet-open POST and read-only GET enforce profile ownership. No wishlist entry is required.
- Movie identity is shared across profiles; SQLite leases fence stale completions and persist indexer backoff.
- Searches are serial and bounded. Healthy indexer results survive another indexer's failure; empty answers remain inconclusive.
- Only counts, categorical status and retry time reach the browser. Source references, credentials and raw errors remain private.
- Found candidates are not admitted files or playable versions. Version admission is #437; scheduling, cache and progressive playback remain later bricks.
- Integration is disabled by default. Real-source use still requires reviewed discovery/VPN wiring and owner-run qualification; no real retrieval or deployment was performed.

## Independent review and corrections

- Round 1 on `64033ac`: one P2 correctness finding; push gate closed. A malformed magnet GUID could interrupt a batch after rejecting a conflicting hash, allowing an older partial snapshot to restore that hash at the deadline.
- Regression reproduced the fault: expected zero candidates, received one. `4d138b1` contains malformed URLs per row and immediately publishes conflict removals; 54 targeted tests passed.
- Test review: strengthened the indexer-selection assertion to exact IDs and the existing lease-fencing case to two open SQLite connections. Both findings are resolved.
- `fcd7c59` declares the status response's JSON content type explicitly. The previously blocking Semgrep finding cleared without exclusions or rule changes; all 10 route tests passed.
- `9ee5dea` separates candidate validation, evidence collection and individual indexer IO. Bounded serial recursion preserves the 16-indexer limit. Other Sonar corrections use current Zod datetime validation, semantic status output and simpler expressions.
- Verification on `9ee5dea`: no remaining findings; independent implementation push gate open. No optional hosted review was requested.

## Local execution

| Check | Evidence |
|---|---|
| Regression | Red before correction; green afterward |
| Final targeted server tests | 139 passed across five suites |
| Final targeted web tests | 101 passed across four suites |
| Type checks and production build | Passed on `9ee5dea` |
| Production browser integration | 8 Chromium cases passed, no retries or skips; HTTP boundary doubled |
| Full L1 | `mise x -- just check` exited 0 on `9ee5dea`: 2,149 tests, no silent skips; types, lint, format, dependencies, secrets and hooks passed |
| Real Prowlarr adapter contract | Passed: disposable-container bootstrap, restart, isolation and two synthetic indexers, including one outage; 1 case in 191.73 seconds |
| SonarQube | PASSED on `9ee5dea`, exit 0, after the complete L1 reports stabilized; 14 initial code findings corrected without rule changes |
| Secrets | Staged checks, full L1 scan and manual diff inspection passed; tracked environment examples contain placeholders |

The first L1 execution passed 1,578 application tests but failed Semgrep. A later sandbox attempt failed on cache/process/Docker restrictions; elevated reruns are separate evidence. A run overlapping source changes cannot qualify the final source. Failed attempts do not count as passing checks.

Final L1: shared 57, server 1,008, web 513, local runner 74, retrieval Python 350, discovery Python 136 and dependency controller 11 tests passed. Line coverage: shared 98.30%, server 98.60%, web 99%; combined Python coverage: retrieval 93.19%, discovery 94.34%. Semgrep ran 225 rules on 250 targets with zero findings. Its existing Docker/worktree Git warning remains; the scan completed with its documented exclusions. Logs: `/tmp/popcorntv-310-check-9ee5dea.log` and `/tmp/popcorntv-310-discovery-runtime.log`; these temporary files supplement this tracked record.

An intermediate Sonar scan overlapped L1 coverage regeneration and reported only 63.4% new coverage, with zero unresolved code findings. The final scan consumed all stable reports and passed; the earlier result remains failed evidence, not a waived check. The existing LCOV warning for the declaration-only `src/whatwg-url.d.ts` remains.

## Documentation presence

- Fresh AST-based count: 772/807 public declarations documented (95.66%); functions/classes/methods subset 543/566 (95.94%).
- TypeScript 5.9.3 compiler API: 607/635 across 131 inspected source/tooling files. Python AST: 165/172 across nine files.
- Excludes tests, fixtures, contract-test runners, configuration/declaration/generated/vendor files, private/protected members, bare reexports and 13 companion indexed-type aliases. Operational and experimental scripts are included.
- Historical counter files were unavailable. This reconstructs the documented method but does not reproduce the historical 771/817 denominator; percentages are not a before/after comparison. Presence is separate from documentation quality.

## Pre-merge gate

- Full L2 on published `e9a57548d0b788d58c20ac978a59a8dcbdc1751e`: all 31 retained steps exited 0. The gate attestation was published and verified on that exact SHA.
- L1: 2,149 tests passed. Fresh discovery bootstrap/restart/isolation and the production adapter contract passed in 73.26 seconds. Eight Chromium cases passed in 10.2 seconds, with no skipped, unexpected or flaky cases.
- SonarQube, production build, Docker lint, configuration/source/image scans and the software bill of materials (SBOM) passed. No new waiver or weakened scanner rule was introduced.
- Discovery images were rebuilt through the prescribed private BuildKit license mechanism. Cached build layers, including ImageSharp regression layers, are not claimed as fresh test executions.
- Retained run: `20261128T185142Z-e9a57548d0b788d58c20ac978a59a8dcbdc1751e-762838` under this worktree's Git `local-ci-runs` directory. Temporary journal: `/tmp/popcorntv-310-gate-e9a5754.log`.
- The owner approved publication; PR #467 is open. No hosted pull-request workflows are configured. The configured optional review completed without findings; none was requested manually.
- This journal/report/specification-status follow-up changes no runtime code. Its published head still requires its own complete signed gate and verification before merge; the earlier signature does not transfer to it.

## Must have

None in the implementation review. Publication and merge retain their execution requirements above.

## Should have

None.

## Nice to have

None.

## Intentional

Preserve provisional source evidence separately from retrieval admission. Search status never claims playback readiness, and the current-sheet status does not replace the redesigned controls of #440.
