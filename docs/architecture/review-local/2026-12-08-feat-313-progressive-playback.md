# Verified progressive playback checkpoint

Issue #313 now has verified-byte decoding and authenticated movie admission/session routes; actual engine/inspector, player integration and execution validation remain unfinished.

## Location and scope

- Branch: `feat/313-progressive-playback`.
- Worktree: `.claude/worktrees/313-progressive-playback`.
- Base: #438 checkpoint `5dd085c`, itself stacked on unmerged #311 `29ba72f`.
- Reused the committed sequential reader and synthetic fixtures from historical `5dcb583`; adapted imports to the current cache verifier and extended generation/lifecycle handling.
- The old `.claude/worktrees/313-verified-progressive-reader` contains dirty work and was read only. No historical worktree, root change, stash or deployment evidence was removed.

## Implementation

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
- The web API client validates typed start/filling responses and restricts playlist/caption URLs to the returned owned session; visible player wiring remains pending.

## Validation status

- Formatting, ESLint and staged secret checks run with intact commit hooks.
- Shared-reader, sequential stream, generation ownership, FFmpeg argument, transcoder and session lifecycle tests are written or adapted.
- The synthetic FFmpeg integration fixture is opt-in (`FFMPEG_IT=1`); it was not run in this worktree.
- No tests, typechecks, builds, real FFmpeg decoding, download, VPN operation, Pi command or privileged storage experiment ran. The owner deferred execution validation to the consolidated stage.
- Static architecture inspection identified feeder/session lease conflation, unbounded drain responses and a destination epoch gap. Corrections and regression cases are included; this is not runtime proof.
- Successful stdin EOF is distinguished from delayed descriptor cleanup; final static verification found no remaining concrete findings in the reviewed scope.
- New admission, real SQLite/cache route, caption, policy/CSRF, revocation and cancellation regression tests are written. These additional tests also remain unrun.
- Static inspection of the saved admission/source-binding/caption/lifecycle additions found no remaining concrete findings.

## Required continuation

- Supply the actual qualified inspector/source engine and owned cache composition in the executable. The admission service consumes explicit trusted media/track/caption evidence; it does not manufacture these facts from a publication match.
- Complete retrieved-file handoff and bounded seek/retry/player integration remain unfinished. The new start route currently supports the accepted MP4/H.264/AAC progressive profile from byte zero only.
- Require a qualified transcoder adapter that acknowledges verified source/child drainage; custom adapters must honor the optional-input contract.
- Run consolidated tests/typecheck/build and repair failures before delivery. Revalidate inherited #311/#438 code as part of that stage.
- #311 physical quota/container qualification and real source-engine wiring remain pending. No claim is made that an actual film is downloadable/playable through this checkpoint.
- No push, pull request, merge or deployment was performed.
