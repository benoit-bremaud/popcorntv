# Verified progressive playback checkpoint

Issue #313 now has verified-byte decoding, authenticated admission routes and sheet/player wiring; actual engine/inspector, completed-file handoff, seek/resume and execution validation remain unfinished.

## Location and scope

- Branch: `feat/313-progressive-playback`.
- Worktree: `.claude/worktrees/313-progressive-playback`.
- Base: #438 checkpoint `5dd085c`, itself stacked on unmerged #311 `29ba72f`.
- Reused the committed sequential reader and synthetic fixtures from historical `5dcb583`; adapted imports to the current cache verifier and extended generation/lifecycle handling.
- The old `.claude/worktrees/313-verified-progressive-reader` contains dirty work and was read only. No historical worktree, root change, stash or deployment evidence was removed.

## Implementation

### UI integration choice

Extend the existing title sheet and HLS styling. Preserve ADR-0043 sheet prefetch, verified
readiness before Play, and separate retrieved identities from library progress IDs. Scores
are engineering estimates, not measured outcomes.

| Criterion | Weight | A: dedicated retrieved view, shared HLS helper | B: generalize the library player | C: fabricate a library Media adapter |
|---|---:|---|---|---|
| Identity/lifecycle correctness | 40 | 5 — explicit owned preparation/session | 5 — possible with a broader public model | 1 — false library identity; excluded |
| Maintainability | 25 | 4 — small separate domain, existing video helper | 2 — changes all library resume/progress paths | 3 — short adapter hides incompatible contracts |
| Regression risk | 20 | 4 — leaves library playback unchanged | 2 — alters a heavily used lifecycle | 2 — risks writing retrieved progress as library progress |
| Construction effort | 15 | 4 — focused new view | 2 — cross-domain refactor | 4 — short but incorrect model |
| Total /500 | 100 | **440** | 320 | 215 — excluded |

A is recommended. Sensitivity: increase regression risk to 40 and reduce maintainability to
15/effort to 5: A 440, B 320, C 185. Reduce identity to 20, raise maintainability to 40 and
effort to 20: A 420, B 260, C 260 (C remains excluded). Reuse typography, colours, controls
and spacing from the current Operate surface; introduce no new visual system.

### Browser-demand liveness bound

Use the existing 60-second viewer liveness scale, with renewal every third of the lease.
Scores are estimates; 60 seconds balances cleanup and timer/network tolerance.

| Criterion | Weight | A: 60 s | B: 30 s | C: 120 s |
|---|---:|---|---|---|
| Bound abandoned work | 40 | 4 — one-minute upper interest window | 5 — shorter window | 2 — twice the window |
| Existing lifecycle consistency | 30 | 5 — matches viewer idle scale | 3 — new shorter deadline | 2 — longer than viewer idle |
| Background/network tolerance | 20 | 4 — three renewal opportunities | 2 — frequent renewal needed | 5 — longest tolerance |
| Simplicity | 10 | 5 — shared constant | 5 — same protocol | 5 — same protocol |
| Total /500 | 100 | **440** | 380 | 290 |

Sensitivity: orphan-bound weight 60, consistency 20, tolerance 10, simplicity 10 gives A/B
430 (tie), C 260. Retain A to match the current lifecycle; revisit only with operator evidence.

- One shared bounded single-file v1 verifier for reconciliation and exact decoder buffers.
- Sequential progressive generator with backpressure, cancellation and pending-piece timeout instead of false EOF.
- Immutable generation/layout binding, fresh startup-window verification, epoch checks at read and actual destination-write boundaries.
- Independent playback lease through session close and descriptor pin through actual source drain.
- Optional pipe-only MP4/H.264/AAC input on the existing FFmpeg/HLS path; existing library input remains file-only.
- Failed feeders kill decoding; success cannot precede full input consumption. Drain acknowledgement includes source and child stdio closure.
- Closing resources retain session capacity and their lease. Bounded close/takeover responses never imply that overdue resources were released.
- Accepted movie/attempt/generation lookup, bounded fresh inspector evidence, conformity/start-buffer checks and a strict authenticated start route are implemented.
- Owned complete French captions are normalized, stored under a fixed private session filename and served through policy-checked session routes.
- Playback-priority demand is withdrawn on failed start, close or policy revocation; HTTP disconnect and shutdown prevent late unowned starts.
- The web API client validates typed start/filling responses and restricts playlist/caption URLs to the returned owned session.
- Sheet prefetch, verified filling/Play state, early-click priority and the retrieved HLS/caption dialog are wired using current tokens and native controls.
- Browser-only renewable leases bound orphan demand after uncertain HTTP cancellation; private playback demand remains session-owned.
- Decoder failure retains verified output/lease for buffered playback; explicit retry starts at zero rather than pretending partial resume exists.

## Validation status

- Formatting, ESLint and staged secret checks run with intact commit hooks.
- Shared-reader, sequential stream, generation ownership, FFmpeg argument, transcoder and session lifecycle tests are written or adapted.
- The synthetic FFmpeg integration fixture is opt-in (`FFMPEG_IT=1`); it was not run in this worktree.
- No tests, typechecks, builds, real FFmpeg decoding, download, VPN operation, Pi command or privileged storage experiment ran. The owner deferred execution validation to the consolidated stage.
- Static architecture inspection identified feeder/session lease conflation, unbounded drain responses and a destination epoch gap. Corrections and regression cases are included; this is not runtime proof.
- Successful stdin EOF is distinguished from delayed descriptor cleanup; final static verification found no remaining concrete findings in the reviewed scope.
- New admission, real SQLite/cache route, caption, policy/CSRF, revocation and cancellation regression tests are written. These additional tests also remain unrun.
- Static inspection of the saved admission/source-binding/caption/lifecycle additions found no remaining concrete findings.
- UI/controller tests cover serial polling, Strict Mode, late responses, heartbeat bounds, browser-page restoration, restart/close races and caption/HLS attachment. Scheduler tests cover expiry, renewal and private-demand isolation. All remain unrun.
- Static inspection identified uncertain browser ownership, a stale restart continuation and a persisted-page restoration race. Leases, version fencing and owner recreation resolve these; final static verification found no remaining findings in the reviewed tranche.
- Visual/browser checks were not run at the owner's request; no responsive/layout or real-browser playback claim is made from source inspection.

## Required continuation

- Supply the actual qualified inspector/source engine and owned cache composition in the executable. The admission service consumes explicit trusted media/track/caption evidence; it does not manufacture these facts from a publication match.
- Complete retrieved-file handoff, bounded missing-range seek and automatic recovery/resume at the previous time remain unfinished. Current retry is explicit from byte zero for the accepted MP4/H.264/AAC progressive profile.
- Require a qualified transcoder adapter that acknowledges verified source/child drainage; custom adapters must honor the optional-input contract.
- Run consolidated tests/typecheck/build and repair failures before delivery. Revalidate inherited #311/#438 code as part of that stage.
- #311 physical quota/container qualification and real source-engine wiring remain pending. No claim is made that an actual film is downloadable/playable through this checkpoint.
- No push, pull request, merge or deployment was performed.
