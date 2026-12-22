# Retrieval scheduler pre-push review

Pre-push review of issue #438 (priority scheduler and demand routes) after rebasing it onto the merged #311 cache.

## Scope

- Branch: `feat/438-retrieval-scheduler`, rebased on `origin/main` `6289ac4` (#311 squash-merged as PR #535).
- The pre-squash #311 commits were dropped; only the scheduler commit was replayed. One spec conflict
  (code map rows) was resolved by keeping the merged cache row and the new scheduler row.
- Files: `scheduling-policy.ts`, `scheduler.ts`, `scheduler-routes.ts`, `target-repository.ts`, `app.ts`
  wiring, the shared status type, the spec boundary section and the traceability row.

## Adversarial review, round 1

Fresh-context adversarial review; verdict: Must 3, Should 9, Nice 6, push gate closed.

| # | Finding | Outcome |
|---|---|---|
| M1 | `stop()` re-tested a narrowed `this.active`: TS2801, `pnpm typecheck` red | fixed: compare the captured promise |
| M2 | Silent `catch` in `stop()`: `log-coverage` red | fixed: logs `retrieval.scheduler.stop_unconfirmed` |
| M3 | Never-granted jobs were never pruned: after 512 closed sheets every new title answered 429 | fixed: jobs with no live demand and nothing to stop are prunable; regression test |
| S1 | One account could fill the 64 consumers of a title | fixed: 8 consumers per account and title; test |
| S2 | Consumers never expire | deferred to #313, whose branch adds browser leases (tracked on #313) |
| S3 | Any consumer could bypass the backoff at will | fixed: retry only after a failure and after half the current step; test |
| S4 | Stale review record | fixed: this record replaces it |
| S5 | Stale status in spec and matrix, T-57 named no test | fixed |
| S6 | Done-when not met in the product (no engine wired) | PR uses `Refs #438`; the issue stays open for the engine and UI integration |
| S7 | Concurrency cap also applies to playback | owner decision, #538 |
| S8 | Untested branches (`revokeAccount`, `configure`, malformed engine replies, backoff cap) | prune, retry and stop log covered here; the rest #539 |
| S9 | Nested ternary in `sendStatus`; possible cognitive complexity above 15 | ternary removed; complexity checked by the SonarQube scan |
| N1–N6 | Error class for client input, shutdown answers, test payload, field name, duplicated union, oversized seek list | #540 |

Out of scope: spec § 4 and § 5 disagree on the early-click priority, #541.

## Verification round on `b3c8c65`

M1–M3, S1, S3, S4, S5 confirmed fixed; S9 partly (complexity left to SonarQube). New findings:

| # | Finding | Outcome |
|---|---|---|
| M1 | This record named the review model | fixed: wording without a model name |
| S1 | A failed job whose last control asked it to run could be pruned without the owed pause (playback-only jobs never got one) | fixed: `lastControlRunning` blocks pruning and forces the pause; test |
| S2 | Any adult account can create durable movie targets for arbitrary ids | #542 |
| S3 | Lease deferral to #313 was not tracked | tracked on #313 |
| N1 | Pruning a failed job resets its backoff | accepted: bounded by the 512-job pressure condition |
| N2 | The "never without a failure" retry assertion is weak | accepted: covered by the half-step boundary assertions |

## PR review finding and round on `3fb2fc1`

The PR #545 review reported (P2) that more than 512 retained paused transfers, or a running
untracked transfer with a full job table, made every cycle throw: no pause, `stop()` unconfirmed.
`3fb2fc1` bounds the engine reply at 4096 instead, ignores untracked paused transfers and always
tracks a running one so that it is paused. Adversarial round: Must 0, Should 4, Nice 3.

| # | Finding | Outcome |
|---|---|---|
| S1 | Prune ran before the fresh observations were recorded | fixed: prune after the record loop |
| S2 | Prune scanned every job on every tick | fixed: early return below the pressure limits |
| S3 | No test that untracked paused transfers never fill the table | fixed: test; the prune criterion below also covers it |
| S4 | Spec and comment wording on the 512 limit | fixed |
| N1 | No test for the 4096 reply bound | fixed: test |
| N2 | 4096 not linked to the cache generation limit | fixed: comment |
| N3 | Prune evicted satisfied consumer state before demand-less orphans | fixed: demand-less jobs first |
| Pre-existing | A paused, never-granted playback-only job could never be pruned | fixed: prunable when nothing is owed (no running control, no unsent sheet timestamp) |

Verification round on `428a59a` (gate open after `522db89`): S1–S4, N1–N3 and the pre-existing leak confirmed fixed. New findings:

| # | Finding | Outcome |
|---|---|---|
| M1 | Any acknowledged signature counted as "owes nothing": a reopened paused sheet could be forgotten before its new timestamp was sent, and the reopen answered `stopped` | fixed: prune and planner share `owesStop`; regression test |
| S1 | No test pinned the playback-only prune branch | fixed: test |
| N1 | Prune filter was O(jobs × interests) under pressure | fixed: interests grouped by target once |
| N2 | The untracked-paused test passes through either the skip or the prune rule | accepted: it pins the property |
| Out of scope | `request()` answers `stopped` when pressure forgot the consumer | #546 |

## Execution checks

- `pnpm typecheck`, ESLint, log coverage, retrieval suites (190 tests): green on the fix commits.
- `mise x -- just check` and the SonarQube scan: run on the pushed head before the merge gate.
- No real source, VPN, Pi or storage operation was performed.
