# Local checkpoint — cache ceiling and verified ranges

Issue #311 starts with the accepted REQ-53 policy and a bounded verifier reused from the historical cache branch; runtime integration remains pending.

- Date: 2026-12-04.
- Branch: `feat/311-cache-ceiling`, based on `origin/main` `33dfc8560401e09f16314a69f215723e848bef4c`.
- Durable worktree: `.claude/worktrees/311-cache-ceiling` under the repository root.
- Source issue: [#311](https://github.com/benoit-bremaud/popcorntv/issues/311).
- Status: pre-push review passed on `f932d47` (2026-12-21); construction only, runtime
  integration and guarded quota qualification still pending (see § Pre-push review).

## Implemented boundary

- Pure ceiling: min(owner limit, cache allocation + available bytes − max(ceil(15% of volume), 2 GiB));
  default owner limit 100 GiB. BigInt intermediates preserve exact arithmetic.
- Outstanding promises count alongside existing allocation before admitting more bytes.
- One pressure action at a time: oldest unplayed prefetch, then oldest idle playback;
  the caller must remeasure before attempting another reservation.
- Protect active readers, entries containing favourite bytes and the requested entry.
  Protect a recent unplayed sheet against equal/lower-priority prefetch for five minutes.
- Refuse impossible requests without purging unrelated titles. Playback pressure delegates
  sliding-window release or pause to the future verified reader.
- Reused `verified-preparation-ranges.ts` and its five tests from historical #311 branch
  `5ffedf6b863f543071f6a17bc1a8e291be8d9dd9`, under `retrieval/verified-ranges.ts`.
  Added layout-fingerprint, invalid-hint, metadata-bound and pre-cancellation cases.
  No historical migrations, daily-wishlist scheduler or complete-file latch were copied.

## Policy checkpoint verification (`9dbb30d`)

- 28 targeted tests pass: arithmetic boundaries, pressure order, recent-sheet protection,
  active/favourite/current-entry protection, promised bytes, impossible requests, corrupt
  metadata, sparse/corrupt/truncated bytes, layout identity, cancellation and read failure.
- Targeted production-module coverage: 100% statements, functions and lines; 96.70% branches.
  This is scoped module coverage, not whole-project coverage.
- Server TypeScript check and changed-source ESLint passed.
- Full server regression passed with `FFMPEG_IT=1`, four workers and focused-test protection:
  1,090 tests in 57 files, including real local FFmpeg/FIFO fixtures; exit 0, no skipped tests.
- The owner explicitly waived adversarial review on 2026-12-04 for this continuation.
  It is an exception, not evidence that a review ran or passed.
- No fresh L1/L2, signed attestation or staging QA is claimed. The base dependency gate
  retains its expired classification and freshly reported dependency findings.

## Remaining work and handoff

Preserve all old worktrees, staged indexes, root main and #470 deployment evidence. The new
modules have no filesystem deletion, transport connection or application-startup wiring.
The persistence checkpoint below adds owned descriptors, fenced generations, coverage recovery
and durable reader pins. Effective eviction, abandoned-pin clearance after exclusive shutdown,
transport reconciliation/coordination and a qualified physical provisioning boundary remain open.

Connect the scheduler (#438) only after the remaining #311 boundary is complete. Then complete
local qualification and obtain owner approval for the concrete PR. No real
retrieval, VPN operation, production change or staging replacement was performed.

## Persistence checkpoint

- Additive Drizzle migration `0013_retrieval-cache-ledger`, regenerated from current main:
  generations, a singleton fencing epoch and exact reader pins. Historical trial tables and
  accepted attempts remain intact; no prior migration or history entry was rewritten.
- Immediate transactions serialize reservations across connections. Absolute growth targets
  are idempotent. Physical allocation plus outstanding promises includes orphan and directory
  blocks, with one configured owner limit for reservation, growth and provisioning.
- Linux-held root/payload descriptors reject library overlap, symlinks, hardlinks, changed
  ownership and cross-device generation directories. Identity is device/inode/birth time.
  Replacing a pathname cannot replace an already-open descriptor.
- Recovery invalidates historical ranges and fences old coordinators. Every retained generation
  must be rehashed under matching accepted-transfer/VPN/layout evidence before new admission.
  Epoch and revision checks reject stale asynchronous completions. Pins survive recovery and
  only their exact generation/token pair can release them.
- Architecture review found missing directory attribution and mutable verification metadata.
  Directory allocation is now charged to its generation; bounded hash/hint snapshots are made
  before asynchronous IO. Independent hash-only and hint-only regressions cover both copies.
  Verification found no remaining concrete implementation defect within this inactive boundary.
- Provisioning requires an explicit qualified metadata allowance, sufficient reservation and
  additional shared-directory headroom before mutation. Actual overruns invalidate reconciliation.
  This mitigates the identified allocation risk but does not prove a never-cross physical ceiling.
  Deployment qualification/enforced allocation remains unresolved and blocks runtime activation.
  The disposable fixture's 64 KiB allowance is not a production recommendation or approval.

Verification on the complete persistence source:

- Full server suite with `FFMPEG_IT=1`, four workers and focused-test protection: **1,126 tests
  in 59 files, exit 0**, no skipped tests. Whole-server coverage: statements 97.41%, branches
  94.16%, functions 96.53%, lines 98.68%.
- Targeted file/ledger/migration run: 39 tests; scoped new production modules have 100% function
  coverage, 98.01% lines and 94.88% branches. Tests use real disposable files and SQLite,
  with allocation-boundary doubles only for exact-byte scenarios.
- Regressions include two overlapping database writers, reopen/recovery, corruption, stale
  epochs/revisions, retirement during IO, cancellation, mutable metadata, inode replacement,
  persistent pins, pre-creation pressure refusal and detected provisioning overrun.
- Server typecheck/build, ESLint, changed-file formatting and `git diff --check` pass.
- Pinned Semgrep 1.181.0: 74 rules, two new production modules, zero findings, exit 0. Its
  worktree Git metadata warning is retained; this targeted scan is not the whole signed gate.
- Recovery sequence and design classes rendered with Mermaid CLI 11.12.0 and were visually
  inspected. Initial Chromium rendering was sandbox-denied; the permitted rerun succeeded.
- Evidence stays under ignored `data/build-artifacts/311-cache-ledger/` in this durable worktree:
  `server-regression.log`, `semgrep.log` and the rendered diagrams. Full L1/L2, SonarQube,
  physical provisioning qualification and staging acceptance are not claimed.

The next step is to finish the filesystem allocation/eviction boundary against the existing
deployment contract, then connect authoritative backend recovery. Do not silently drop old
pins, adopt orphan payloads, unlink by untrusted path, extend expired dependency exceptions or
turn these local tests into a claim that the on-demand download journey works.

## Effective eviction checkpoint

- Migration 0014 adds a singleton durable eviction intent, preserving the existing ledger.
  Claims recompute pressure/reader/favourite protections under the write lock. New pins,
  mutation of the claimed generation and all allocations wait until the intent is resolved.
- A declared private quarantine must be outside every verified backend-writable root and the
  library, on the same filesystem. Its precreated empty `pending` slot is reused: rename the
  owned generation over the slot, validate directory and payload identities, then unlink only
  the payload. Unknown content is retained. The emptied directory becomes the next slot.
- File receipts now also bind the directory inode/birth time. Older local receipts without
  that binding fail closed; this is not permission to adopt or delete historical payloads.
- Completion requires exact terminal-transfer/closed-descriptor proof. Failed filesystem or
  ledger work retains the intent and byte promise. The current epoch recovers its token via
  `resumeEviction`; stale epochs cannot finish. Cancellation is limited to unmoved objects.
- Architecture review exposed an inaccessible restart token and missing retry durability
  barriers. Both are fixed and independently verified. Fault tests fail post-unlink fsync
  barriers twice before allowing an empty-directory retry to complete.
- Full server regression: **1,143 tests in 60 files, exit 0**, no skips. Whole-server coverage:
  statements 97.14%, branches 93.76%, functions 96.52%, lines 98.56%. Targeted ownership,
  ledger, eviction and migration suite: 56 passing cases. Types/build, lint, formatting,
  changed-source secrets scan and pinned targeted Semgrep pass (74 rules, two modules,
  zero findings). The Semgrep worktree metadata warning remains visible in its log.
- New eviction sequence and updated design classes render successfully and were visually
  inspected. Evidence is retained in ignored `data/build-artifacts/311-cache-eviction/`.
- The owner accepted ADR-0048 option A for further construction. No real quota change,
  mounted-volume qualification, backend terminal-proof adapter or runtime activation occurred.
  Physical allocation remains open until the kernel boundary is implemented and qualified.

Next: construct the project-quota verifier and its synthetic tests, then prepare a concrete
operator-run disposable-volume qualification. Never substitute `statfs` arithmetic or an
untrusted JSON receipt for authoritative quota enforcement and complete bind verification.

## Project quota inspection checkpoint

- Added an inactive Python inspection CLI: descriptor-bound project attributes and quota
  reads, checked Linux x86-64/AArch64 ABI, inherited project ID and categorical failures.
  Output always marks `inspection_only: true`. No setter, mount operation, privileged bridge
  or runtime caller is present. Read permissions may require host privilege; no new runtime
  capability is granted.
- Pure checks preserve the larger of the 15% reserve and 2 GiB floor, deduct conservative
  outside-project bytes and reject unbounded/oversized hard limits, ambiguous soft limits
  and usage beyond hard limits. Input volume size must be unclamped by project accounting.
- Final focused suite: **43 tests**, no skips; statement/branch combined coverage **98.66%**.
  The combined Python gate ran **178 tests**, no skips, at **94.73%** coverage before the
  final additional ABI-refusal case; that case passed in the final focused suite. Ruff and
  strict mypy pass. The helper and tests join existing Python CI commands without executing
  the inspection CLI. Architecture review has no Must/Should/Nice findings.
- These tests use disposable directories and synthetic ioctl/syscall replies. They establish
  descriptor ownership, conversion, refusal and CLI behavior; they do not prove any mounted
  filesystem enforces a quota. No Pi SSH, real quota inspection, source retrieval, VPN,
  service restart, storage migration or deployment occurred in this checkpoint.

Next: implement the disposable-volume qualification harness and review its exact privileged
operator command before execution. Runtime enforcement verification, a safe authoritative
read boundary and the complete bind/capability inventory remain prerequisites for activation.

## Disposable quota harness checkpoint

- Constructed `scripts/cache_quota_qualification.py` and the
  [operator protocol](../../testing/cache-quota-qualification.md). Default invocation emits
  a non-mutating plan. The explicit privileged path refuses host/shared mount namespaces
  and a nonempty network namespace, then creates only a fresh exclusive 256 MiB image.
  The mount is private, with `nodev,nosuid,noexec`; the fixture is retained after unmount.
- Project 42 has synthetic 16 MiB/128-inode hard limits. Fixed UID/GID 65534 has no groups
  or capabilities and cannot gain privileges. Probes cover writes, preallocation, files,
  directory growth, project retag/inheritance, outside/quarantine writes, open-descriptor
  accounting, close/release, changed limits and remount persistence. These are fixture
  identity checks, not verification of the deployed backend or its writable binds.
- Architecture review exposed late `EDQUOT` acceptance beyond the declared bound and
  cleanup without successful exclusive creation. Both are fixed and independently verified:
  measure all owned blocks/inodes before cleanup against a budget deducting other project
  allocation, require positive bounded preallocation and preserve pre-existing identity data.
  Added regressions for 20 MiB against 16 MiB, 200 inodes against 128 and partial oversized
  preallocation. No Must/Should/Nice finding remains after verification.
- Final focused suite: **66 tests**, no skips; combined statement/branch coverage **96.24%**.
  Final combined Python suite: **245 tests**, no skips, **95.27%** coverage, exit 0.
  Strict mypy, Ruff and diff checks pass. Infrastructure runner: **74 tests**, exit 0.
  Pinned Semgrep 1.181.0 ran 151 Python rules on the new script: zero findings, exit 0;
  the known worktree Git metadata warning remains. No whole signed gate is claimed.
- Evidence: ignored `data/build-artifacts/311-cache-quota/python-regression.log`.
  The default plan also succeeds with `/usr/bin/python3` 3.14.4 on the local Ubuntu 26.04
  host; tests use pinned Python 3.13.18. Other required system tools are present, but
  `setquota` is absent (`quota` package candidate 4.09-1build1). No package was installed.
- No privileged harness execution, real quota setter, mount, Pi SSH, VPN, source retrieval,
  service restart, production/staging change or runtime activation occurred. The 2 MiB image
  lifecycle unit fixtures use synthetic external-command replies; none is formatted/mounted.

Next: owner approval for the concrete local prerequisite installation and privileged disposable
experiment. Retain the report or categorical refusal. A local fixture pass cannot establish Pi
support, application activation or #311 completion; those remain separate acceptance steps.

## Approved experiment execution handoff

- The owner explicitly approved installation of the local `quota` prerequisite and execution
  of the fixed disposable experiment. No further approval is needed for those exact actions.
- The prerequisite attempt was refused before installation: the restricted process has
  `no_new_privs`; the permitted outside-sandbox retry of
  `sudo -n /usr/bin/apt-get install --no-install-recommends -y quota` returned exit 1,
  `sudo: interactive authentication is required`. No password was requested or collected.
- No package installation, fixture creation, quota setter or mount occurred. The existing
  storage, retained worktrees and running services remain untouched. Kernel qualification
  remains unrun, not failed and not passed.
- Next action: the owner runs the already-approved prerequisite and disposable command from
  the [operator protocol](../../testing/cache-quota-qualification.md) in an authenticated
  terminal, then supplies the report JSON or categorical refusal and fixture path. Do not
  repeat the approval question, bypass authentication or infer Pi SSH authorization.

## First operator experiment and diagnostic correction

- The owner ran the approved disposable command. It created
  `/var/tmp/pctv-quota-c0_w42z5` and refused with
  `qualification_command_failed_setpriv`; there is no success report. This demonstrates
  fixture preparation reached the unprivileged-child boundary, not a successful kernel
  qualification. The generic old diagnostic did not retain the failing probe or child reason,
  so the underlying refusal remains unknown. The retained image is preserved.
- The fixture mountpoint is not mounted from the local observation namespace. No retained
  image was remounted, deleted, reformatted or adopted for another run.
- Corrected a separate confirmed harness defect: positive partial writes are valid and may
  precede `EDQUOT`. The bounded writer now continues after positive partial progress,
  still requiring the actual quota error, positive progress and pre-cleanup allocation within
  its byte/inode budgets. Zero progress still refuses. This is a plausible cause of the old
  failure, not a proven diagnosis of it.
- Child errors now retain the probe operation and an explicitly allowlisted categorical
  reason. Unknown stderr remains hidden; no raw host paths or diagnostics are propagated.
  Focused harness suite: **71 passing tests**, coverage **96.84%**; strict mypy and Ruff pass.
- Combined inspection/harness suite: **114 tests pass**, coverage **97.30%**. Pinned
  Semgrep ran 151 Python rules on the corrected harness with zero findings (exit 0;
  known worktree Git metadata warning retained). Narrow architecture verification found
  no remaining issue. These checks preceded the 2026-12-07 resumption; no new privileged
  experiment has run during the resumption.
- Next: rerun the already-approved fixed disposable experiment in the owner's authenticated
  terminal. It creates a new fixture and preserves the previous one. No prerequisite install
  or renewed approval is needed if `setquota` is already available. No Pi SSH, real backend
  activation, VPN or source retrieval is authorized by this rerun.

## Worker import failure correction — 2026-12-07

- The second operator run retained `/var/tmp/pctv-quota-t_s8wssd` and refused with
  `qualification_probe_write_qualification_command_failed_setpriv`. No success is claimed.
- Reproduced an import failure by invoking that retained source's default plan without
  privileges: `ModuleNotFoundError: No module named 'cache_quota_inspection'`. The copied
  sources were in a root-owned 0711 fixture directory, which the worker could traverse
  but not list. Python could open the entry file but could not discover its sibling module.
  A separate disposable-directory reproduction fails with traversal-only source-directory
  permissions and succeeds after making that directory readable. No retained image was mounted.
- Source copies now live in a root-owned, listable read-only `worker/` subdirectory (0555,
  files 0444); the fixture root stays 0711 and image stays 0600. A real unprivileged source
  import regression preserves a traversal-only parent and verifies default-plan success.
  A `setpriv` default-plan smoke check now precedes image allocation and formatting.
- Failed child stderr is retained exclusively as `worker-<phase>.stderr`, mode 0600,
  capped at 64 KiB and fsynced. Existing evidence is never overwritten; console reporting
  remains categorical. Tests verify private permissions, size bounds and preservation.
- Focused harness suite: **75 tests pass**, coverage **96.17%**; strict mypy and Ruff pass.
  Combined inspection/harness suite: **118 tests pass**, coverage **96.77%**. Architecture
  verification found no remaining issue. Pinned Semgrep ran 151 Python rules with zero
  findings, exit 0; its existing worktree Git metadata warning remains visible.
  No new privileged experiment has run during this correction. The owner can rerun the
  already-approved fixed command; it preserves both previous fixtures and creates a fresh one.

## Project-tag isolation failure — 2026-12-07

- The third operator fixture is `/var/tmp/pctv-quota-hzvvom4o`; it refused with
  `qualification_probe_identity_qualification_child_project_escape`. No successful
  qualification or activation is claimed. The preceding four allocation probes returned
  before the isolation refusal, but no complete observation report was produced.
- The identity probe treats an accepted project setter as a refusal; its current error does
  not distinguish file/directory or record project-ID readback. Do not claim a measured
  out-of-project allocation. The retained private worker stderr is mode 0600 and could not
  be read by the unprivileged session. Its permissions were preserved; no sudo bypass was used.
- Upstream Linux 7.0 source corroborates that inode ownership in the initial user namespace
  can permit project changes without administrative capabilities. The synthetic assumption
  of unconditional `EPERM` was wrong for this fixture. Keep the existing refusal test and
  cache inactivity. Do not repeat this unguarded experiment or waive the failure.
- Recorded a revised [guard proposal and weighted matrix](../decisions/0048-enforce-cache-allocation-with-project-quota.md#guard-extension-proposal)
  using the previously validated weights: quota plus syscall guard A 390/500, deferred
  activation C 360, isolated user namespace B 335, preallocated pool D 265. Estimates and
  sensitivity are explicit; doubling maintenance makes C the winner. The guard proposal
  needs owner validation before new guard implementation or a changed privileged experiment.
- Architecture review of this proposal found no remaining issue; it independently checked
  source corroboration, qualified-state assumptions, point totals, sensitivity and preservation
  of baseline restrictions. Only documentation changed, so no production tests were rerun.
- No production code, test assertion, live mount/profile, backend, VPN, daemon or staging
  deployment was changed while analysing this result. All three operator images remain
  preserved. No signed gate or completion of #311 is claimed.

## Accepted guard construction and deferred final validation — 2026-12-07

- The owner accepted prototype A, without deployment or a new privileged experiment.
  Added `cache_quota_guard.py` as a supplemental process filter, not a Docker profile
  replacement. Existing kernel restrictions remain active. Native ABIs, comparison layout,
  syscall identities, thread synchronization and no-new-privs are checked; failure refuses
  startup. Rules, ABI sources, guarded mode and trust boundaries are in
  [ADR-0048](../decisions/0048-enforce-cache-allocation-with-project-quota.md#accepted-supplemental-filter-prototype).
- Checks launched before final-validation steering completed: **275 Python tests pass**,
  combined coverage **95.35%**; the focused guard/harness suite passed **96 cases**, coverage
  **96.23%**. Real filters were installed only in unprivileged disposable children. Tests
  cover ordinary I/O, read-ioctl preservation, decorated setter denial, modern setter denial,
  earlier-filter preservation, existing-thread synchronization, child/exec inheritance and
  x32 rejection. ARM mapping tests are synthetic, not ARM qualification.
- Infrastructure runner: **74 passing tests**. Pinned Semgrep: 151 Python rules, two modules,
  zero findings, exit 0; its existing worktree Git metadata warning remains. Strict mypy and
  Ruff passed the four guard/harness modules. Evidence: ignored
  `data/build-artifacts/311-cache-quota/guard-python-regression.log`,
  `guard-infrastructure.log` and `guard-semgrep.log`.
- The [guard sequence](../diagrams/on-demand-retrieval/02-sequence-cache-quota-guard.md)
  is linked from REQ-53. Its render was attempted, then blocked by Chromium sandbox/AppArmor
  restrictions even outside the restricted tool sandbox. Render/visual verification remains
  pending final validation; no render pass is claimed.
- The owner then requested implementation first and tests together at the end. No new test
  or privileged experiment was launched after that steering. Final signed qualification,
  dependency audit repair, diagram render and product QA remain pending. The separate
  adversarial-review waiver remains in force. No push, PR, merge or deployment occurred.

## Cache coordinator implementation — final validation pending

- Added `RetrievalCache` in `retrieval/cache.ts`: serialized admission/growth, bounded
  eviction with exact terminal proof, post-eviction remeasurement, restart recovery,
  observation hashing, reader pins and favourite touches. Its adapter only observes/retires
  existing accepted transfers; it does not submit jobs or expose paths.
- Recovery checks the durable epoch even on an empty ledger. A review found the initial
  empty-ledger inference could falsely report reconciliation after fencing; an explicit
  read-only repository epoch check fixes that contract. A deferred regression covers it.
- Timeouts return promptly while an outstanding adapter retains the occupied slot. New
  operations receive `busy`, preventing detached work accumulation. Late completion checks
  cancellation before effects. Stop returns false until work drains, preserving live handles.
- Admission requires explicit growth for a larger retried reservation. An observation must
  match the requested generation and complete binding before reconciliation, so another
  generation's verified bytes cannot be returned for the caller.
- Added scenarios with real SQLite/files and a fake transfer boundary: idempotent admission,
  unknown attempts, growth, restart/pins, mismatched observations, terminal-proof failure,
  pressure eviction, reader/favourite protection, eviction budgets, timeout and cancellation.
  **These new TypeScript tests have not run**, per the owner's instruction.
- No application registration, actual transfer adapter, playback route, UI wiring or working
  on-demand download is claimed. Continue implementation under the accepted backlog and
  consolidate checks at the agreed final validation.

## Pre-push review — 2026-12-21

- Date: 2026-12-21 · Commit: `f932d47` · Scope: branch diff `origin/main...HEAD`.
- Checks run: adversarial (fresh Opus reviewer, 4 rounds) · design · docs · tests · security · correctness.
- Verdict: ship as-is · Must 0 · Should 0 open (filed) · Nice filed.

### Adversarial review (#236)

- Round 1 on `a9a430f`: Must 5 · Should 7 · Nice 3 · Push gate: closed. Musts: typecheck,
  an unprovisionable reservation wedging admission after restart, recovery never finishing past
  its deadline, two ceiling formulas, stale ADR index.
- Round 2 on `5029170`: 4 Musts fixed, 15 %-only text left in the glossary and the
  disk-pressure activity (Must); new Shoulds: adapter ignoring its signal hangs recovery, an
  adapter timeout aborts the whole recovery, stale recovery sequence. Push gate: closed.
- Round 3 on `7983765`: all fixed; new Must: the per-row catch failed `log-coverage.mjs`;
  Should: ADR-0048 item 3 still named the 15 % reserve. Push gate: closed.
- Round 4 on `f932d47`: both fixed, no new Must or Should. **Push gate: open.**
- Codex review of PR #535 on `e643e2b`: impossible growth could evict unrelated generations;
  `create()` past 4096 generations wedged every sample. Both fixed in `f14f764`.
- Round 5 on `f14f764`: both Codex fixes confirmed; Should: no ledger-level growth test.
- Round 6 on `131de07`: test added (fails without the fix), claim re-check carries the total.
  Must 0 · Should 0 · Nice 0. **Push gate: open.**
- Pre-merge `just gate` on `f47d7c7`: RED, SonarQube new-code issues 24 (coverage 94.1 %).
  Fixed in `fec023d`: helpers split out of `sample()` / `openCacheFiles()`, `settle()`,
  `decide()` takes a `CacheReservation`, `CacheKind` alias, optional chains, split asserts;
  justified NOSONAR on two sequential awaits and the BitTorrent SHA-1 piece check.
- Round 7 on `fec023d`: Must 0 · Should 2. The claim only carried `totalBytes` from
  `fec023d` (the round 6 line above was not yet true at `131de07`); a claim-level test now
  pins it. One NOSONAR sat on the wrong line after formatting; moved onto the `await`.
  **Push gate: open.**
- Pre-merge `just gate` on `3cbb56f`: RED, one SonarQube issue (`recover()` cognitive
  complexity 17); `836a7cd` moves the per-row step to `recoverRow()`.
- Round 8 on `836a7cd`: both round 7 Shoulds fixed, extraction behaviour-preserving.
  Must 0 · Should 0 · Nice 0. **Push gate: open.**
- Optional second review (owner's own account): Codex on PR #535, 2 findings, both fixed.

### Pre-merge gate (pre-push, head `f932d47`)

| Step | Result |
|---|---|
| 1 Tests | ✅ server 1161 · web 513 · shared 162 · Python 350 + 275 · local-ci 74 |
| 2 Coverage | server 96.71 % stmts / 93.21 % branches / 96.56 % funcs / 98.29 % lines · web 98.61 % stmts · shared 100 % · Python 93.19 % and 95.35 % · docs ⏸ deferred to the pre-merge run |
| 3 SonarQube | ⏸ deferred to the pre-merge run (`--push`) |
| 4 Secrets | ✅ gitleaks clean (`origin/main..HEAD`) · no tracked `.env` · diff read: nothing sensitive |
| 5 E2E/smoke | ⏸ deferred to the pre-merge run (`--push`) |

- Gate: **pre-push green** — `just check` passed on `f932d47`; SonarQube, E2E and doc coverage
  deferred to `just gate`.

### Decisions

- Owner 2026-12-18: free reserve max(15 %, 2 GiB) (MCDA 445/500), option A.

### 🔴 Must Have

_None._

### 🟡 Should Have (filed)

- #521 retire the attempt of an evicted generation; wire or drop `cancelEviction`.
- #522 drop reader pins of an earlier epoch; clean a failed cache create.
- #523 move unlink and space sampling out of the ledger lock.
- #524 name the project-clamped `statfs` sampler as an activation prerequisite.
- #525 cache type hygiene, future-stamp clamp, log-event test and docs.
- #526 quota guard test skips and less mocking.

### 🔵 Nice to Have

- Filed on #525 (see above).

### ⚪ Disagree / Intentional

_None._

### Per-dimension summary

- Adversarial: 4 rounds, gate open · Design: no Must, hygiene to #525 · Docs: spec, UML,
  traceability and ADR index aligned · Tests: 1161 server tests, recovery and timeout cases
  added · Security: no Must, pins and debris to #522 · Correctness: recovery resumes, fails per
  row and keeps the slot for a late adapter.
