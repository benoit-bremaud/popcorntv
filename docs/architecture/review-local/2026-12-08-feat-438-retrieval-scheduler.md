# Retrieval scheduler implementation checkpoint

Issue #438 implements priority and quota coordination with authenticated movie demand routes; runtime acceptance remains pending.

## Scope and location

- Branch: `feat/438-retrieval-scheduler`.
- Worktree: `.claude/worktrees/438-retrieval-scheduler`.
- Base: unmerged #311 checkpoint `29ba72f`; this change is stacked on that implementation.
- Policy, coordinator, HTTP routes, movie target reuse and optional application lifecycle wiring are implemented locally.
- No real engine/account-policy composition exists in `index.ts`; normal runtime remains `not_configured`.
- Existing root checkout, historical worktrees, stashes and deployment evidence remain preserved.

## Implemented contracts

- Priorities: playback, early click, favourite third, sheet prefetch, background search.
- Defaults: 70% of measured link rate, three global jobs, three household/two guest account jobs.
- Shared target accounting, stable queue order, positive bounded rate grants, acknowledgement before new grants.
- Complete owned inventory, orphan pauses, finite retry backoff, timeout retaining the occupied control slot.
- Consumer-private status, close retaining bytes, explicit adult/profile policy, server-only playback/seek priority.
- Authorized HTTP open/refresh, early-click, observation, retry and close routes; strict request fields.
- Admission checks run before synchronous durable target creation; rejected requests create no target rows.
- Optional serial timer and shutdown control through application composition.

## Validation status

- Deterministic policy, fake-engine coordinator and real-application/SQLite route tests are written.
- Tests, typechecks, builds, new privileged quota experiments and deployment are deliberately deferred at the owner's request.
- Static formatting and ESLint are checked; commit hooks remain enabled. This is not a passing execution or release gate.
- Architecture inspection identified target creation before rejected admission. Creation now follows identity/capacity checks; route tests assert row counts after retarget/capacity refusal.
- Static verification of that correction found no remaining issue in the route/admission scope.
- No real source, download, VPN operation, Pi command or storage mutation was performed.

## Remaining work

- Run the consolidated execution validation, including inherited #311 changes and the new scheduler suites; repair any failures before delivery.
- Wire a qualified engine to durable preparation/source admission, bounded cache and VPN-only transport; provide explicit adult/account policy and measured link settings.
- Implement #313 verified progressive playback and session-owned seek/close integration; a scheduler status never grants read access.
- Connect sheet/player UI, persistent settings and target lifecycle retention in their planned integration bricks.
- #311 guarded physical quota qualification remains pending; no strict physical cache guarantee is claimed.
- No push, pull request, merge or deployment is included in this checkpoint.
