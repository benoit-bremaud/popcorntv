# Local review — configurable start buffer target

Issue #312 adds pure startup sizing and verified-contiguous fill progress for epic #306.

- Date: 2026-11-29.
- Branch: `feat/312-start-buffer-target`, based on `origin/main` `9b65d74`.
- Durable worktree: `.claude/worktrees/312-start-buffer-target` under the repository root.
- Initially qualified source: `25cd7d14d04bd42995946eaa63e3750f7e57786e`; post-publication
  numerical correction below requires fresh qualification.
- Scope: shared policy, deterministic unit traces, specification and traceability.
- Review verdict: Must 0, Should 0, Nice 0 after verification. Implementation push gate: open.

## Behaviour and limits

- `startBufferTarget` derives average bitrate from file size and duration. Sustained speed is
  supplied in bits/s; #437 ranking uses bytes/s and requires explicit conversion.
- Defaults: floor 30 seconds, margin 1.25, cap min(1 GiB, 10% of the file). All four settings
  are injectable; the remaining duration bounds the need near EOF.
- Unknown speed uses the floor. Each call recomputes the target, full state, fill ratio and
  cap warning. A collapse can revoke full; recovery restores it without a full-file latch.
- Coverage means verified contiguous bytes from the start position. Byte targets may be
  fractional; whole bytes must reach them. Invalid or unrepresentable inputs throw RangeError.
- The warning describes a capped sizing requirement even when more coverage is supplied.
  Variable bitrate remains an average-based estimate, not a no-stall guarantee.
- No IO, telemetry sampler, admission, playback authorization, transport, cache or UI wiring.
  #440 owns the button and accessibility integration; later backend bricks provide the runtime
  path. No real retrieval, VPN use or deployment was performed.

## Resumption decision

The owner approved plan A: a focused addition from current main (480/500), rather than adapting
the old branch (220/500) or deferring (270/500). Weights: accepted scope 35, isolation 25,
simplicity 20, verifiable progress 20. Doubling simplicity gives A 485, B 215, C 327.5.

The old `feat/312-adaptive-playback-readiness` worktree is clean at `94d7ec5`, with no staged
changes, diverging by 18 main-side and 49 branch-side commits. Its full-file latch and historical
#310/#311 stack are superseded. Test scenarios informed the new traces; no old runtime code was
ported. Preserve that worktree, all #310/#437 evidence, root main at `429d14a`, its restored dirty
`CLAUDE.md`, the four untracked QA PNGs and stash `7d3e4a0`. Do not pull dirty root main.
The root rule's `2026-11-23-staging-handoff.md` link is absent; accepted requirements, current
issue #312, ADR-0044 and the #437 review record were read instead.

## Independent review and regressions

- Initial review on `3e03b86`: Must 0, Should 0, Nice 1. Clarify the remaining-duration bound
  in the displayed specification formula. Applied and verified on `b9f6122`; no finding remained.
- Full checks exposed a strict indexed-access error in a test assertion. Expected values now
  drive the iteration; an absent actual value still fails. Types and tests pass afterward.
- Numerical regression: speed 9500 against a safe rate of 10000 produced target
  `80000.00000000004`, incorrectly leaving 80000 verified bytes below full. A complete-result
  assertion failed before the fix. Subtracting rates before division removes the cancellation;
  the regression and all other traces pass on `25cd7d1`.
- Final independent verification on `25cd7d1`: all corrections verified, no new findings;
  implementation push gate open. Scope, architecture, documentation, test quality, security
  and correctness were assessed together. No hosted review or hosted CI was requested.

## Local qualification

Complete L1 on clean `25cd7d1`: `mise x -- just check`, exit 0; all 20 subcommands passed.

| Suite | Passing tests | Coverage |
|---|---:|---|
| Local runner | 74 | Required controller checks passed |
| Retrieval Python | 350 | 93.19% |
| Discovery Python | 136 | 94.34% |
| Dependency controller | 11 | Lines 96.50%, branches 92%, functions 100% |
| Shared | 158 | 100% statements, branches, functions and lines |
| Server | 1062 | Lines 98.77%, branches 93.97% |
| Web | 513 | Lines 99%, branches 94.05% |
| **Total** | **2304** | No incomplete suite accepted |

Types, lint, formatting, Ruff, mypy, ShellCheck, Lefthook, Gitleaks and dependency audit passed.
Semgrep inspected 255 files with 225 rules and zero findings. Its existing worktree Git metadata
warning did not prevent source analysis. No pull-request workflows exist to mirror locally.
Production build passed. SonarQube passed on the same source SHA, exit 0, using the final coverage
reports. This is local qualification, not the published-head signed L2 gate.

Documentation presence: TypeScript compiler API 624/655 declarations in 130 source/tooling files;
Python AST 165/172 public declarations in nine scripts; combined 789/827 (95.41%). New policy
exports are documented. Scope excludes tests, fixtures, generated/declaration/configuration files,
private/protected members, bare reexports and indexed-access companion aliases; public class
methods count. Presence is distinct from semantic documentation quality, assessed in review.

Evidence: `/tmp/popcorntv-312-check.log`, `-build.log`, `-sonar.log`, `-doc-ts.json` and
`-doc-python.json`. The initial sandbox-limited L1 failed and is retained as
`/tmp/popcorntv-312-check-sandbox-initial.log`; the interrupted pre-numerical-fix run is retained
as `/tmp/popcorntv-312-check-b9f6122-prefixed.log`. Neither qualifies the final source.

## Publication and next action

At qualification, no push or PR was performed. The owner retains separate approval for opening
the PR. This evidence-only report commit changes no runtime or test bytes; its publication must
still pass the ordinary pre-push hook, then the complete L2 on the exact clean published head.
Verify that signature with `scripts/attest.sh verify gate <full-sha>`; literal `HEAD` is rejected.
Only the attested head, with all actual review comments handled, may merge through
`mise x -- just merge <pr>`.

### Approved publication

The owner approved opening the PR. [PR #469](https://github.com/benoit-bremaud/popcorntv/pull/469)
targets main and closes #312; assignee, enhancement label and project follow the issue (no
milestone is set). Initial published head `5df66bac4e3eb74ea41f5a5717bb34af91d7ee59` matches origin.
Its intact pre-push hook repeated complete L1 successfully in 217.52 seconds (219.52 seconds
including hook overhead). No test or runtime bytes changed after the qualified source.

This journal/publication follow-up retains its own ordinary pre-push checks and exact clean
published-head signed L2 requirement. At PR creation there were no inline review threads or
submitted reviews; the repository's already-configured optional review started automatically.
Fetch actual comments and review bodies again before merging, and address any findings.
The signed note/status and retained Git `local-ci-runs` evidence bind the final result to its
full SHA; neither the earlier local qualification nor another commit's signature qualifies it.

### Post-publication numerical correction

The actual [inline finding](https://github.com/benoit-bremaud/popcorntv/pull/469#discussion_r4731701660)
identified accumulated roundoff beyond the first subtraction fix: a 1,000,000,000-byte,
600-second file at 16,000,000 bits/s returned `90000000.00000007`, leaving exactly 90,000,000
verified bytes below full. The new complete-result regression failed before the fix. The
publication attempt for `2b14ff9` was interrupted before upload; its log is retained at
`/tmp/popcorntv-312-push-final.log` and does not qualify the correction.

Normalize both need and cap estimates before deriving target/full/fill/warning. Only values
within `8 × Number.EPSILON × estimate` of a positive whole byte, with an absolute difference
strictly below a quarter byte, are normalized. Zero/sub-byte targets and meaningful fractions
remain. New cases cover the reported exact threshold and one byte below, a matching absolute
cap, a rounded relative cap, a real fractional need and a quarter-byte cap at large magnitude.
Targeted shared tests pass 162/162 with 100% coverage in all metrics; strict types and lint pass.
The failure evidence is `/tmp/popcorntv-312-rounding-before.log`.

Decision A (470/500): normalize the estimate consistently, over tolerating only comparisons
(B 340) or exact rational arithmetic (C 380). Weights: API consistency 35, precision 30,
maintenance 25, execution cost 10. Doubling maintenance gives A 480, B 360, C 286.7.
This correction requires independent verification, a successful ordinary publication hook,
an inline response on the finding, and complete signed L2 on its exact published head before
merge. Earlier source/gate evidence remains historical.

A staging candidate needs a comparison against the actually running revision, an immutable
qualified ARM64 image, the included/removed capabilities and explicit replacement approval.
The complete retrieval-to-playback journey remains pending. Continue with #311 only after #312
delivery is complete under the accepted backend sequence.

## Must have

None remaining in implementation review or local qualification. Publication and signed L2 remain
required before merge.

## Should have

None.

## Nice to have

None remaining; the formula clarification was applied.
