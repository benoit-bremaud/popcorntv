# Local checkpoint — cache ceiling and verified ranges

Issue #311 starts with the accepted REQ-53 policy and a bounded verifier reused from the historical cache branch; runtime integration remains pending.

- Date: 2026-12-04.
- Branch: `feat/311-cache-ceiling`, based on `origin/main` `33dfc8560401e09f16314a69f215723e848bef4c`.
- Durable worktree: `.claude/worktrees/311-cache-ceiling` under the repository root.
- Source issue: [#311](https://github.com/benoit-bremaud/popcorntv/issues/311).
- Status: incomplete local checkpoint, not a delivered cache and not ready for a PR.

## Implemented boundary

- Pure ceiling: min(owner limit, cache allocation + available bytes − ceil(15% of volume));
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

## Verification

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
The caller still needs descriptor-bound confinement outside `MEDIA_ROOT`, persistent and
fenced reservations/generations, verified-coverage persistence, restart reconciliation and
active-reader leases. Reuse those parts of the old branch after adapting them to current
source admission and the on-demand lifecycle; regenerate migrations from current main.

Add integration cases for two database connections, crash/restart, stale generations,
changed inodes, disk pressure and ownership before connecting the scheduler (#438).
Then complete local qualification and obtain owner approval for the concrete PR. No real
retrieval, VPN operation, production change or staging replacement was performed.
