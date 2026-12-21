# Retrieval scheduler pre-push review

Pre-push review of issue #438 (priority scheduler and demand routes) after rebasing it onto the merged #311 cache.

## Scope

- Branch: `feat/438-retrieval-scheduler`, rebased on `origin/main` `6289ac4` (#311 squash-merged as PR #535).
- The pre-squash #311 commits were dropped; only the scheduler commit was replayed. One spec conflict
  (code map rows) was resolved by keeping the merged cache row and the new scheduler row.
- Files: `scheduling-policy.ts`, `scheduler.ts`, `scheduler-routes.ts`, `target-repository.ts`, `app.ts`
  wiring, the shared status type, the spec boundary section and the traceability row.

## Adversarial review, round 1

Fresh Opus `adversarial-reviewer`; verdict: Must 3, Should 9, Nice 6, push gate closed.

| # | Finding | Outcome |
|---|---|---|
| M1 | `stop()` re-tested a narrowed `this.active`: TS2801, `pnpm typecheck` red | fixed: compare the captured promise |
| M2 | Silent `catch` in `stop()`: `log-coverage` red | fixed: logs `retrieval.scheduler.stop_unconfirmed` |
| M3 | Never-granted jobs were never pruned: after 512 closed sheets every new title answered 429 | fixed: jobs with no live demand and nothing to stop are prunable; regression test |
| S1 | One account could fill the 64 consumers of a title | fixed: 8 consumers per account and title; test |
| S2 | Consumers never expire | deferred to #313, whose branch adds browser leases |
| S3 | Any consumer could bypass the backoff at will | fixed: retry only after a failure and after half the current step; test |
| S4 | Stale review record | fixed: this record replaces it |
| S5 | Stale status in spec and matrix, T-57 named no test | fixed |
| S6 | Done-when not met in the product (no engine wired) | PR uses `Refs #438`; the issue stays open for the engine and UI integration |
| S7 | Concurrency cap also applies to playback | owner decision, filed as an issue |
| S8 | Untested branches (`revokeAccount`, `configure`, malformed engine replies, backoff cap) | prune, retry and stop log covered here; the rest filed as an issue |
| S9 | Nested ternary in `sendStatus`; possible cognitive complexity above 15 | ternary removed; complexity checked by the SonarQube scan |
| N1–N6 | Error class for client input, shutdown answers, test payload, field name, duplicated union, oversized seek list | filed as one issue |

## Execution checks

- `pnpm typecheck`, `pnpm lint` (ESLint and log coverage), scheduler suites (25 tests): green on the fix commit.
- `mise x -- just check` and the SonarQube scan: run on the pushed head before the merge gate.
- No real source, VPN, Pi or storage operation was performed.
