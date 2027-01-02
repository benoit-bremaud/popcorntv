# On-demand progressive retrieval — behaviour contract

Behaviour contract of epic [#306](https://github.com/benoit-bremaud/popcorntv/issues/306) as
redefined on 2026-11-23 ([#434](https://github.com/benoit-bremaud/popcorntv/issues/434)): what the
server does from the sheet opening to the deletion of a retrieved file.

- Status: accepted conception ([PR #436](https://github.com/benoit-bremaud/popcorntv/pull/436)); runtime implementation in progress.
- Requirements: [08-on-demand-retrieval.md](../../requirements/08-on-demand-retrieval.md).
- Decisions: [ADR-0043](../decisions/0043-start-playback-from-a-sheet-prefetch.md),
  [ADR-0044](../decisions/0044-size-the-start-buffer-and-cap-the-cache.md),
  [ADR-0045](../decisions/0045-delete-after-48-hours-and-keep-a-favourite-third.md),
  [ADR-0046](../decisions/0046-pick-the-fastest-conforming-source.md),
  [ADR-0047](../decisions/0047-notify-through-bell-push-and-e-mail.md);
  [ADR-0034](../decisions/0034-verify-pieces-before-progressive-playback.md) keeps its
  verified-read contract.
- Diagrams: [use cases](../diagrams/on-demand-retrieval/01-use-case.md),
  [prefetch and playback](../diagrams/on-demand-retrieval/02-sequence-prefetch-and-play.md),
  [components](../diagrams/on-demand-retrieval/03-component.md),
  [file lifecycle](../diagrams/on-demand-retrieval/05-state-retrieved-file.md),
  [data flow](../diagrams/on-demand-retrieval/06-data-flow.md),
  [disk pressure](../diagrams/on-demand-retrieval/07-activity-disk-pressure.md),
  [deletion](../diagrams/on-demand-retrieval/07-activity-deletion.md).

## 1. Scope of slice 1 (films)

In: sheet prefetch, filling Play button, progressive playback, stop on close, seek priority,
failure pause and auto-resume, 48 h deletion, cache ceiling and eviction, automatic version pick
and the degraded choice. Out: series (REQ-64), « À venir » search cadence and notifications
(slice 3), favourites (slice 3), Statistics tab (slice 4), the new UI (after redesign #401: slice 1
ships on the current `DetailDialog` / `TitleSheet` with minimal changes).

## 2. Retrieved title

One **retrieved title** per film identity (`kind`, `tmdbId`) and selected version, shared by every
profile (REQ-10). It owns one cache generation (ADR-0034 item 5) and records:

- the selected version and its conformity verdict (conforming / degraded + reasons);
- the verified contiguous span from the start and the verified ranges beyond it;
- `lastSheetOpenAt`, `lastPlaybackAt`, the number of active playback leases;
- the favourite mark count (slice 3) and the trim target (first third, in bytes).

Its states are in the [lifecycle diagram](../diagrams/on-demand-retrieval/05-state-retrieved-file.md):
`prefetching`, `startReady`, `playing`, `paused`, `idle`, `favouriteThird`, `deleted`.
"Ready" is no longer a background state notified to profiles: the Play button shows the start
buffer directly.

## 3. Start buffer (ADR-0044)

Inputs: media duration `D` (s), average bitrate `R` (bit/s) from the version's size and duration,
measured sustained speed `S` (bit/s, sliding window), margin `m` (default 1.25), start position `t0`.

```text
rawNeed(s) = 30                                 if S ≥ m·R
         = 30 + (D − t0) · (1 − S / (m·R))      otherwise
need(s)  = min(D − t0, rawNeed)                 (remaining media bounds the floor)
cap(B)   = min(1 GiB, 10 % of the file size)
target   = min(need · R / 8, cap)               (bytes)
full     = verified contiguous bytes from t0 ≥ target
warning  = need · R / 8 > cap                    → sheet shows "playback may pause"
```

- `S` unknown (first seconds): target = 30 s of media, recomputed at each telemetry update.
- The function is pure (no IO), lives with the other playback rules in `packages/shared`, and is
  tested with deterministic traces (fast, slow, equal, oscillating, unknown, VBR) (NFR-17).
- `m`, 1 GiB and 10 % are estimates to measure on staging by the owner (NFR-16); they are settings,
  not constants buried in code.

### Pure sizing boundary (#312)

`startBufferTarget` in `packages/shared/src/retrieval.ts` implements the calculation. Its caller
supplies file size (positive safe integer bytes), duration (positive finite seconds), start
position (finite seconds from zero through duration), sustained speed (finite nonnegative
bits/s or null) and verified contiguous coverage from that position (nonnegative safe integer
bytes, at most the file size). Average bitrate is derived from size and duration. The speed
window and its freshness belong to the caller; stale evidence must be passed as null. Ranking
in #437 uses bytes/s, so its measurements require an explicit conversion before sizing.

The remaining duration bounds `need` before conversion to bytes: less than the floor remains
near the end, and at the exact end the target is zero, `full` true and `fillRatio` one. The caps
still take precedence over the floor for short files and high bitrates. This physical end bound
does not add a full-file latch. Byte targets are real numbers rather than rounded reservations;
whole verified bytes must reach the target. A transport must round a reservation up separately.
Need and cap estimates within `8 × Number.EPSILON × estimate` of a positive integer are
normalized to that integer before comparison, only when the difference is strictly less than
a quarter byte. This removes accumulated arithmetic roundoff without treating zero or small
sub-byte targets as full, and preserves quarter-byte fractions even at large magnitudes.

The settings argument exposes `floorSec` (30), `margin` (1.25, at least 1), `maxBytes` (1 GiB,
positive safe integer) and `maxFileRatio` (0.1, greater than zero and at most one). The floor
must be positive and finite. Invalid observations/settings or unrepresentable arithmetic throw
`RangeError`; a caller must handle that failure without declaring a title ready.

The result exposes `targetBytes`, `full`, `fillRatio` (0–1) and `playbackMayPause` (uncapped need
exceeds the cap). The warning describes the sizing constraint even if a caller reports more
coverage than the target. Every telemetry update recomputes the result, so full may become false
after a speed collapse and true again after recovery. No measurement history, hysteresis,
admission, container checks or IO enter this function. Variable bitrate remains an average-based
estimate, not a guarantee against bursts. Cache verification, generation/position association,
playback authorization and the #440 button/accessibility integration remain separate.

## 4. Prefetch and playback rules

- **Prefetch** (REQ-46): opening the sheet asks for the start buffer at prefetch priority. A second
  opening refreshes `lastSheetOpenAt` and never restarts the retrieval. Unplayed after 6 h →
  purged (lifecycle `prefetching|startReady → deleted`).
- **Early click** (REQ-49): Play before `full` raises the title to playback priority; the sheet
  stays until the first frame. Target ≤ 30 s at ≥ 20 Mb/s (NFR-16).
- **Playback** (REQ-50): a playback lease pins the generation; the rest of the file is retrieved at
  playback priority; frames come only from verified bytes through the existing HLS path
  (`transcoder`) or direct play when the file is complete. Closing the player releases the lease
  and stops the retrieval; bytes stay.
- **Seek** into a missing range: the retrieval reorders its pieces around the target; the player
  waits with a bounded deadline (REQ-18, REQ-19 kept). Until this is built, the player goes back
  with a message ([HLS spec](hls-transcode.md) 5h).
- **Failure** (REQ-56, option B): the buffer keeps playing; at its end the player pauses with
  "source unavailable", retries with backoff, resumes by itself and offers Retry. The VPN kill
  switch ([ADR-0035](../decisions/0035-share-retrieval-vpn-namespace.md),
  [VPN retrieval spec](nordvpn-retrieval.md), #328) forbids any egress outside the VPN; a missing
  VPN is a failure, never a fallback.

## 5. Priorities and quotas (REQ-57)

One scheduler orders the work: playback > early click > favourite third > prefetch > « À venir »
search. Bandwidth is shared under the owner cap (default 70 %); about 3 retrievals run at once;
active preparations are limited per account (3 household, 2 guest, owner-adjustable). A request
over quota is queued and the sheet says so; it is never dropped silently.

### Scheduler implementation boundary (#438)

`retrieval/scheduling-policy.ts` is the pure priority/quota policy. A shared target occupies
one global slot and one slot per participating account. Household membership breaks equal
priority ties, then original queue order. Defaults are three global jobs, three jobs per
household account, two per guest account and 70% of an operator-supplied link rate. Unknown
link capacity grants no bandwidth; every running grant is positive because source clients
can interpret zero as unlimited. Equal integer shares never exceed the total budget.

`RetrievalScheduler` serializes complete owned-transfer snapshots and acknowledged controls.
It confirms pauses and rate reductions before new/increased grants, retries failures with
bounded exponential backoff (1 s doubling to 30 s) and preserves unresolved operations after a
timeout. An explicit retry bypasses the backoff only after a failure, and not before half of the
current step has elapsed. It pauses
orphan running jobs and retains bytes on consumer close. A returned `buffered` state is a
display observation; it grants no access to sparse files. Verified playback reads, buffer
exhaustion/pause/resume and session-owned playback/seek requests remain #313 work.

The engine boundary must enforce actual rates before starting, own source admission, cache
reservations and VPN-only transport, and attest locally verified progress. The scheduler
does not convert upstream completion hints into verified byte ranges. Explicit adult policy
and profile ownership are required; role names never establish age or household membership.
`buildApp` accepts this boundary by injection and otherwise returns `not_configured`. The
normal executable activates film retrieval only with `RETRIEVAL_ENABLED=1`: it then reads the
root-owned `/etc/popcorntv/retrieval-server.json` (no symlink, directories root-owned and not
group- or world-writable), which names the native engine sockets and the adult profiles. Any
other value refuses to start; unset or `0` leaves retrieval `not_configured`.
The film sheet then shows one message and no playback button: an owner reads that the server has no
retrieval service, a viewer that the film cannot be played here (#605).

When retrieval is enabled but cannot start, the server starts without it and the local library stays
available (#579):

- **Causes**: the configuration file is missing or refused, a credential has expired, or a start check fails.
- **Answer**: 503 for every demand, playback and source search. Demands and playback give the state
  `unavailable`, and a demand adds the reason `startup_refused`, so the browser stops asking. A lease renewal
  answers 404, because no lease exists. Nothing is recorded, and no request reaches the engine.
- **Log**: one `retrieval.runtime.unavailable` error with `reason` `configuration_missing`,
  `configuration_refused` or `startup_failed`. The last one adds the refused `step`: `metadata`, `credential`,
  `storage` or `engine`. It holds no path and no key.
- **No retry**: only a new server start runs the checks again, all of them.

Authenticated HTTP routes are:

| Method | Path under `/profiles/:profileId/retrieval` | Contract |
|---|---|---|
| POST | `/movies/:tmdbId` | Open/refresh sheet prefetch with `{ consumerId }` |
| POST | `/movies/:tmdbId/play-intent` | Raise this consumer to early-click priority |
| GET | `/consumers/:consumerId` | Observe only this account/profile's demand |
| POST | `/consumers/:consumerId/retry` | Retry this demand without a body |
| POST | `/consumers/:consumerId/heartbeat` | Renew this browser lease without a body: 204 renewed, 404 lease missing or expired, 400 with a body |
| DELETE | `/consumers/:consumerId` | Remove demand; retain shared transfers and cached bytes. A closing sheet sends it only for a demand the server may hold: once, and once more if a preparation was still in flight (#651) |

Open requests return 202 when registered, including queued work; capacity refusal returns
429 with `Retry-After: 1`; unconfirmed control returns 503. Retrieval that is not enabled
returns 200 with `not_configured`. Consumer IDs are opaque ASCII identities, fixed to one target
until close. Browsers cannot supply sources, transfer IDs, bandwidth settings or playback
priority. Playback and seek are server session operations, not public priority parameters.
Durable target creation follows authorization, identity and capacity checks synchronously;
rejected retargets/capacity refusals do not create rows. It reuses existing movie targets
without adding wishes, favourites, interests or retrieval attempts.

In-memory limits are 512 tracked targets, 4096 consumers, 64 pending consumers per account,
64 consumers per target and 8 per account on one target. Full queues explicitly refuse additional demands. Only stopped targets
whose remaining demand is fulfilled, or that have no demand left, can be forgotten under pressure;
unfinished queued work is retained. 512 bounds the admission of new targets: untracked paused
transfers are ignored, and a running untracked transfer is tracked even past 512 until it is
paused. An engine reply above 4096 entries is refused (fail-closed).
Browser demand is a lease of 60 s (`RETRIEVAL_CONSUMER_LEASE_MS`): the sheet renews it with the
heartbeat route, and an expired lease is dropped on the next cycle as if it were closed. A
renewal never refreshes the sheet age and never revives an expired lease. Playback demand stays
owned by the server session. The engine's finite rate grants are renewed (`renew`) only after a
cycle has reconciled completely: every reduction and start confirmed by readback; a start the
engine refused re-plans first, and an unconfirmed or failed cycle renews nothing.
Demand lifecycle is in memory; after restart consumers must re-register, and owned running
orphans are paused. Persistent target retention remains part of the later lifecycle work.
The native source engine and the web sheet/player are wired by #313 behind the opt-in above;
persistent owner policy/settings remain later work.

## 6. Cache ceiling and deletion (ADR-0044, ADR-0045)

- Ceiling = min(owner value, cache usage + free space of the cache volume − max(15 % of the
  volume, 2 GiB)), owner value 100 GiB by default; recomputed before every reservation. The cache
  usage is added because its bytes already lower the reported free space: max(15 %, 2 GiB) of the
  volume always stays free. The 2 GiB floor is the #328 reserve, the same rule the quota
  inspection sizes the project with (owner decision 2026-12-18, ADR-0048).
- Eviction under pressure: [activity](../diagrams/on-demand-retrieval/07-activity-disk-pressure.md).
  A playback with nothing left to evict keeps a sliding window: it releases its own played pieces
  behind a 30 s back buffer, never a favourite third; if that frees nothing, it pauses with a
  message. The ceiling is never exceeded.
- Deletion and favourite trim: [activity](../diagrams/on-demand-retrieval/07-activity-deletion.md),
  run by the serial timer every 15 min and at start-up (restart never skips an overdue deletion).
- Files under `MEDIA_ROOT` are out of reach: the cache lives under its own root (`RETRIEVAL_DIR`,
  planned), confined like the other paths, on the dedicated filesystem of #328 whose controller
  refuses a mount that shares a tree with `MEDIA_ROOT` or an undeclared library.

### Local cache policy boundary (#311)

`retrieval/cache-policy.ts` implements the pure ceiling and pressure decision. Volume values
are safe integer byte quantities measured on the cache volume; the 15% share of the reserve rounds upward.
Committed bytes include physical cache allocation and outstanding allocation promises. The
coordinator must hold its reservation lock while sampling and applying a decision.

A decision reserves, selects one owned generation for eviction, or reports pressure. After
eviction the coordinator must measure again; moving allocated cache bytes to free space does
not itself increase the ceiling. Requests larger than that ceiling cannot purge unrelated
titles. Unplayed prefetches precede idle played titles; timestamps and then identity resolve
ties. Recent unplayed sheets retain the five-minute protection from ACT-disk-pressure against
equal/lower-priority prefetches. Active readers, favourite-bearing entries and the requested
entry cannot be deleted whole. A playback pressure result requests verified sliding-window
release or pause; it never grants an allocation or performs deletion.

`retrieval/verified-ranges.ts` reuses the bounded single-file piece verifier of the earlier,
unmerged #311 prototype branch. It hashes actual descriptor reads, ignores corrupt/short pieces, joins adjacent valid
pieces and fingerprints the ordered layout. Cancellation and read errors invalidate the whole
observation. Such ranges are observations for reconciliation, not authorization for later reads
of a mutable file. Filesystem confinement, ownership, persistent generations, restart fencing,
pins and backend reconciliation are built by the ledger and coordinator below; no runtime
registers them yet, so retrieval stays disabled.

### Persistent cache ledger (#311)

The cache ledger uses the existing SQLite database. A generation binds one accepted preparation
attempt to its namespaced backend reference, source identity, expected logical length and layout
fingerprint. The cache's new tables use the `retrieval_cache_` prefix, separate from historical
trial tables. Physical allocation budgets and logical file length are distinct: a partial
prefetch may reserve less than the whole file, while filesystem blocks may exceed its length.

Every reservation holds an immediate SQLite transaction. Its synchronous sampler reads only the
held cache root, includes directory/orphan allocation and reports each owned generation's directory
and payload blocks. Committed allocation is physical cache allocation plus each generation's remaining
promise, `max(reserved allocation − current owned generation allocation, 0)`. This avoids counting
materialized bytes twice or losing outstanding promises. Missing or changed owned objects close
admission. An eviction result is a proposal only, never permission to unlink a pathname.

An explicit recovery epoch fences earlier coordinators in SQLite. Recovery clears historical
coverage and marks every retained generation unconfirmed, preserving its reservation and reader
pins. New reservations wait until all retained generations are reconciled. The trusted source
adapter must prove the same accepted attempt, backend reference, source, layout and VPN readiness
before descriptor bytes are rehashed. The epoch and coverage revision are compared again after
asynchronous reads, preventing stale observations from committing. Failed, cancelled or partial
recovery keeps admission closed. No submission or restart of a transfer happens in this module.

Recovery hashes every hinted piece of each owned generation. A refresh is resumable instead, so
that routine refreshes stay short on the Pi: each refresh of one generation hashes at most
128 MiB of pieces not yet verified in the current epoch (one piece always fits), lowest offset
first, and records the ranges reached; the next refresh continues from them. A scheduler tick
refreshes every owned generation, so its hashing grows with the number of generations that have
new pieces. A piece verified earlier in the
same epoch is kept, without hashing it again, while the engine still reports it complete. The
ranges only measure progress (start buffer, favourite third, readiness): playback hashes every
delivered piece again, so bytes changed on disk after their verification are refused at delivery.
A new epoch starts again from no verified range.

Reader pins are durable, explicit and opaque. Recovery never silently drops pins left by another
coordinator. A pin can be released only by its exact generation/token pair after its reader
closes. Clearing a pin abandoned by a crash requires an exclusive reader-shutdown proof in the
future coordinator, not a guessed timeout. Coverage metadata itself never authorizes playback.

The filesystem adapter holds a Linux directory descriptor, rejects symlinked root components,
and rejects overlap with the declared library root, including ancestor inode aliases. Generations
use UUID directories and a fixed payload name, exclusive creation and a persisted device/inode/
birth-time identity. Payloads must be regular, single-link files on the cache device. Replacing
a pathname never changes an already-open read descriptor. Unknown files are not adopted or
deleted. The deployment's dedicated-filesystem and mount-option proof remains owned by #328.

Owned generation directories consume their reservation alongside payload blocks. Shared cache-root
allocation remains charged globally. Provisioning uses the same configured owner limit as every
reservation, requires an explicit deployment-qualified metadata allowance and checks additional
shared-directory headroom before creation. An observed overrun retains the object/promise but
invalidates reconciliation and closes admission. The allowance is an assumption to qualify on the
supported filesystem, not a bound proved by `statfs.bsize`: sampling cannot prove that a transient
physical ceiling was never crossed. Production activation still needs an enforceable allocation
boundary or a qualified preprovisioned inventory. No default allowance or runtime activation is
introduced here. The 64 KiB used by disposable test fixtures is not an approved deployment value.

Threat boundary: backend metadata is untrusted until the adapter's admission proof. A persisted
range, logical sparse length, old process token or pathname alone is insufficient evidence.
Only trusted local coordination calls this ledger; no browser endpoint exposes backend references,
cache paths or these methods. Tests use disposable files and SQLite databases, without services.
Recovery ordering: [SEQ-cache-recovery](../diagrams/on-demand-retrieval/02-sequence-cache-recovery.md).
Record relationships: [cache design classes](../diagrams/on-demand-retrieval/04-class-cache-ledger.md).

### Cache coordination (#311)

`retrieval/cache.ts` composes the ledger and a trusted adapter for **existing** transfers.
It submits no job and exposes no HTTP endpoint. Construction fences the previous epoch.
Recovery resumes a retained eviction with fresh terminal proof, then rehashes each owned
generation. An empty cache still checks the epoch before reporting reconciliation; a fenced
coordinator cannot infer readiness from an empty list. Unprovisioned retained reservations
remain explicitly unresolved until their accepted request resumes provisioning.

Admission and growth re-run the pressure policy after each completed physical eviction.
The exact transfer must be terminal and its descriptors closed before ledger completion can
unlink the owned payload. An unknown proof preserves the durable intent and reservation.
Work is bounded per request (16 evictions by default); exhausting that budget is an explicit
retryable state. Larger retries require explicit promise growth instead of silently granting
more bytes than the existing reservation. Admission allocates storage, not playback permission.

Observations must match the requested generation, attempt, backend, source and upstream
reference before entering reconciliation. Provider hints remain inputs to descriptor-based
hashing, never usable-byte evidence by themselves. Pins and favourite metadata continue to
use the repository's transactional protections.

One asynchronous coordination operation occupies a slot; additional work receives `busy`.
The default 10 s deadline and caller/shutdown cancellation bound admission and growth. Recovery
and refresh hash retained bytes, so they have no overall deadline: each adapter call gets its
own 10 s signal, recovery skips rows already reconciled in the current epoch, releases promises
of an earlier epoch that never got an owned object and reports the first failed row. A timed-out
adapter retains its slot until its promise settles, so repeated requests cannot accumulate
detached work. Late completion checks cancellation before reconciliation or unlink. Shutdown
returns false when work has not drained; its owned file handles must then remain open.

When the engine creates the files (#566), recovery differs
([sequence](../diagrams/on-demand-retrieval/02-sequence-film-recovery.md)). The new epoch takes back
the one recorded film in the same transaction, without any verified byte. A reservation without a
recorded file is asked again, never released. A transfer started before the restart is stopped, and
its paused state is read back, before anything else.

This composes existing boundaries without registering an application runtime. The guarded
physical boundary, actual transfer adapter, startup configuration and playback/scheduler
integration still require their respective qualification and wiring. The fixture tests run
against real SQLite/files with a fake transfer adapter in `pnpm test`. `touch` records a sheet
opening and its priority, and a favourite flag that protects the generation from whole eviction.

### Effective eviction (#311)

> On the Pi the server has no writable retrieval bind since #566, so it cannot do the deletion
> described here. The server never evicts there: the close command deletes the
> film that the owner names ([SEQ-film-removal](../diagrams/on-demand-retrieval/02-sequence-film-removal.md)).

A single durable eviction intent serializes destructive work. Claiming it recomputes the pressure
policy inside the SQLite write transaction, then blocks new pins, growth and protection changes
on that generation. Every allocation waits while an eviction is unresolved. The source adapter
must prove the same transfer was removed and its descriptors closed before physical deletion.

Deletion requires a pre-provisioned private quarantine, on the same filesystem and outside every
backend-writable bind and `MEDIA_ROOT`. Its fixed empty `pending` directory is prepared before
activation. The adapter holds both roots and renames the entire generation over that empty slot.
It then validates the persisted directory and payload identities in the private namespace before
unlinking only the fixed payload. Unknown or substituted content is retained, never recursively
removed. The emptied generation directory becomes the next quarantine slot, so an eviction does
not create a new directory or insert a new quarantine name under disk pressure.

The intent commits before filesystem mutation. A crash after rename or unlink leaves its exact
directory identity and intent available for retry. The reservation is released only after owned
deletion succeeds and the intent/generation rows are deleted in one transaction. If that commit
fails, the empty bound quarantine directory proves the same authorized deletion on retry. Only
one intent may occupy the slot. Epoch changes fence old finalizers, and the new coordinator must
renew the stopped-transfer proof. `resumeEviction(epoch)` returns the retained claim without
authorizing deletion. Every retry completes the rename/unlink durability barriers even if the
bound directory is already empty. Cancellation is allowed only before the directory has moved,
and invalidates recovery evidence without freeing a reservation.

The declared backend-writable roots must come from the #328 verified bind inventory, not from
a browser. The current module does not establish that connected-service proof. The quarantine
layout and provisioning margin remain subject to the deployment allocation qualification above.
Ordering: [SEQ-cache-eviction](../diagrams/on-demand-retrieval/02-sequence-cache-eviction.md).

## 7. Version pick (ADR-0046)

1. Keep only sources whose files are all video or subtitle files and pass ffprobe with
   `localInputArgs` (REQ-55); reject the others whole.
2. Conformity per version: resolution ≥ profile quality (720p default), original audio, French
   audio, French subtitles (embedded or external file). Missing items are listed as reasons.
3. Pick the fastest conforming version (measured speed, then peers). None conforming → offer the
   degraded versions, fastest first, with their reasons; play one only on explicit choice.
4. "Other versions" lists every acceptable version with its verdict.

### Local admission and policy boundary (#437)

`versionVerdict` and `rankVersions` in `packages/shared/src/retrieval.ts` implement the pure
policy. Quality is the primary video's probed height, with a 720 minimum/default; a higher
profile target is an integer. Original-language metadata comes from the title, not a release
name. ISO language aliases and regional tags are canonicalized; missing, undetermined,
multiple-language, uncoded or invalid tags do not prove an audio requirement. Tags without a
name in the runtime's locale data are conservatively unknown as well. French original audio
satisfies both audio requirements. Missing French subtitles produce a degraded verdict until
an associated external subtitle is available (#186); this brick does not fetch subtitles.

Ranking uses measured bytes/s, then peers. Null, negative or non-finite observations are
unmeasured and follow measured zero. Complete ties preserve input order. Conforming and degraded
alternatives are returned separately; an empty conforming list always gives a null selection.
These functions do not measure throughput, admit files or authorize playback.

`createSourceAdmission` in `apps/server/src/retrieval/source-admission.ts` is the local process
boundary. Its caller supplies a complete transport manifest and an isolated, immutable local
snapshot of that source. Missing local files cannot be silently omitted from the manifest:
the complete directory tree must match it. Every file of an accepted source is probed serially.
An invalid source may be rejected before all probes finish. Supported files are the scanner's
video containers and SRT/WebVTT sidecars; other formats reject the whole source. Video calls
retain the existing `localInputArgs()`; subtitle calls use `localInputArgs('subtitle')`, allowing
only `file` and `srt,webvtt` as anticipated by ADR-0028.

Admission returns per-video probe evidence. Sidecars contribute only to the video explicitly
associated by trusted metadata; a language-looking filename is not evidence. Unassociated
sidecars are still probed but cannot satisfy a version's subtitle requirement. A source must
contain a real video. A subtitle file must probe as subtitles only.

The boundary is implemented and tested locally. The #310 search remains provisional; no
transport, cache-generation admission, automatic prefetch or playback route invokes it yet.
Those integrations must provide the complete manifest, freeze the snapshot during inspection,
and revalidate the selected generation/inodes and verified ranges (ADR-0034). An accepted
snapshot is neither a permanent file authorization nor playback readiness. This preserves
progressive playback: this boundary introduces no full-file-only playback latch.

### Admission threat model

Source-controlled names, filesystem objects and media bytes cross into ffprobe. The manifest
is complete transport evidence, not a filtered download list; subtitle association/language
comes from a trusted caller. No profile data enters this boundary. The server chooses the
snapshot root; it must never pass a library or `MEDIA_ROOT` tree.

- Paths: normalized relative manifest paths; no controls, traversal, links, special files,
  empty files or filesystem crossings. Linux directory descriptors are held while traversing
  every root component with `O_NOFOLLOW`; probes read held file descriptors through procfs.
- Substitution: compare file and directory identity/size/change timestamps after all probes;
  a changed snapshot rejects whole. In-place concurrent writes remain forbidden by the caller
  contract; future reads need their own verified-generation checks.
- Resource limits: 256 directory entries, eight directory levels, serial probes with the existing
  30 s timeout and 4 MiB output bound per file. A caller must schedule/limit concurrent admission
  operations; this component has no scheduler or public endpoint.
- Process input: ffprobe receives an argument array and explicit local demuxer/protocol lists;
  video and subtitle contents never become executable code or shell arguments.
- Disclosure: categorical rejection reasons only; no raw process stderr, filename, source URL
  or absolute path is logged or returned in an error. Accepted relative paths remain server-side.

Tests use synthetic manifests, temporary local trees and generated media only. Relevant process
and descriptor semantics are documented in the [ffprobe manual](https://ffmpeg.org/ffprobe.html)
and [Node.js 22 filesystem reference](https://nodejs.org/docs/latest-v22.x/api/fs.html).

## 8. Security and privacy

- Sources see a title identity only, never a profile, a wish or a history (NFR-18).
- Every read goes through the confined generation descriptor and verified pieces (ADR-0034).
- Every file is probed with `localInputArgs` before admission (ADR-0028); nothing is executed.
- Logs follow ADR-0021: event names, ids and reasons, no source URL, no file name from a source.

## 9. Measurements left to the owner

`m`, the 1 GiB / 10 % cap, the 100 GiB default and the max(15 %, 2 GiB) reserve are estimates. The owner
measures them on staging with real titles (NFR-16, NFR-17); the agent never triggers a real
retrieval. Any change goes through ADR-0044.

## 10. Reuse of the unmerged #306 branches

The branches of #310–#315 are not merged and are not touched by this conception. Each
re-planned issue states what it may reuse after review: the verified-read cache of #311
(`23b66eb`), the source search of #310. The VPN namespace of #328 is ported first
(empty installation and controller; migration and saved-transfer tooling dropped). The daily preparation of every
wish (#310, #314 A) is dropped.

## 11. Retrieval session (#564)

Design of the owner command chosen on 2026-12-23 (option B, 335/500). The owner then chose delivery C
(330/500) the same day, see [Effort finding and delivery](#effort-finding-and-delivery).

**State**: delivery 1 (start and close without a film) is implemented in `retrieval_session*.py` and
tested on this computer only. Delivery 2 (S8, S9) is implemented the same way (#580). Nothing was run on the Pi (#509). The two tables of
blockers describe the code of `8046877`, before this delivery. Facts 1 to 6 no longer block a session.

Sequence: [SEQ-retrieval-session](../diagrams/on-demand-retrieval/02-sequence-retrieval-session.md).

A **retrieval session** is one engine generation, one guarded client, one journal and one
single-use permit. It ends at the first engine stop, crash or reboot. It is never resumed.

### What blocks a start today

| # | Fact | Source |
|---|---|---|
| 1 | Nothing in production creates the journal or calls `prepare` or `launch`. | `retrieval_dispatch.py`, `retrieval_writer.py` |
| 2 | The permit must equal the ownership record, which holds the inode of the writer slice. That slice starts only after the engine, which first consumes the permit. The order is circular. | `retrieval_lifetime.py`, `retrieval_service.py` |
| 3 | The installation lock never waits. A launch from another process makes the engine's supervision refuse, and the engine shuts down. | `local_retrieval.py` `locked`, `retrieval_native_socket.py` `service_actions` |
| 4 | Creating the client requires storage without submounts. The engine requires a read-only parent with four writable binds. No tool changes from one layout to the other. | `retrieval_config.py` `storage_from_mount` |

### What blocks a second session

| # | Fact | Source |
|---|---|---|
| 5 | Once the slice is gone or the Pi has rebooted, the old client can no longer be fenced or retired: both need the original group and boot. Unless it was fenced before, it blocks every new client in that journal. | `retrieval_writer.py` `_parent`, `prepare` |
| 6 | Client creation requires an empty journal and empty downloads. Any provider retirement also blocks `prepare` for good. Nothing resets an existing installation. | `retrieval_creation.py`, `retrieval_writer.py`, `local_retrieval.py` `initialize` |
| 7 | Retrieval does not start, and the server runs without it (#579), while its ledger holds a provisioned film the new client does not know. | `movie-runtime.ts` `cache.recover` |
| 8 | **One client serves one film.** A second film is refused after the first promotion. | `retrieval_native_preparation.py` `apply`, `retrieval_promotion.py` |

### Separate blockers for a first film

This command alone does not make a film playable on the Pi. These come first:

- #562: the live quota is not readable by the engine.
- #563: no global download limit is set, so registration refuses.
- #566: the server creates the film in one folder and the engine expects it in another.
- #509: the owner's qualification on the Pi.

### Rules

- **S1** — First start and later sessions use the same path: a session starts from an empty journal,
  initial client settings and new containers. The installation identity, VPN file, password and
  Prowlarr settings are kept.
- **S2** — A generation is issued once. A durable root-owned marker is created before the permit,
  because the permit and its spent mark are in `/run` and vanish at reboot.
- **S3** — The permit becomes its own type: generation, installation, storage, client and boot. The
  group device and inode stay in the ownership record, written after the slice starts. Withdrawal
  still requires the full ownership record.
  The permit is spent or revoked by renaming the same file, so exactly one of the engine start and the
  closing wins. A refused permit aborts the start at once.
- **S4** — The engine alone launches the client, before it opens its sockets. It first verifies its
  own unit, the active slice and the installed files: a spent permit alone is not enough. Every
  exit after the launch intent stops the client.
- **S5** — The command never writes the qualification record or the network policy, and never
  derives that policy from the running gateway. It adds only what was
  observed after creation: the exact client and gateway container ids, and the gateway namespace id.
  The owner writes one record per generation, `<generation>.session.json`. It holds the full engine
  and server configurations without these three facts. A record that already claims one is refused.
- **S6** — Any failure after the issued marker spends the session. The only next step is to close it.
- **S7** — Closing first revokes the permit, then confirms that no start is pending and that the unit is
  inactive. It then requires every recorded container to be confirmed stopped. Each removal is recorded
  before and after it happens. A container that is missing without a recorded removal is a refusal,
  never a proof. A partial installation without `tracked.json` needs the
  owner to confirm the exact ids the command lists.
- **S8** — Cached films are not carried over. Closing lists the exact film, and changes nothing until the
  owner names it with `--delete-film`. It writes the film to delete in the archive, then deletes only
  that one ([SEQ-film-removal](../diagrams/on-demand-retrieval/02-sequence-film-removal.md)). An unknown
  entry is a refusal.
  The journal and client state are archived, never reused. The journal holds the last 64 finished client
  commands and the newest one, not the whole session (#614).
- **S9** — The server releases the rows of a closed session only when its root-owned configuration
  names their client as closed. A missing file alone is never proof. The start command adds
  `closedContainers`: the containers of the closed sessions, read from its root-owned history. It includes
  earlier installations, because a new one keeps the same server database. The list keeps the latest 192
  ids, so at least 64 sessions, ordered by closing time. The server then forgets the film and retires its download, in one transaction,
  before it reads its film records.
- **S10** — Root runs only an installed root-owned copy, never a checkout. Lifecycle steps run as uid
  1000. Secrets are never printed.
- **S11** — One start or close runs at a time, for all generations. A second one refuses at once.
- **S12** — `tracked.json` belongs to one generation. Closing binds its digest and archives it only after
  every container is removed. A new installation is refused until then.
- **S13** — A stop never settles an uncertain launch and never releases cache or quota. Files are
  deleted only after the exact containers are removed.
- **S14** — The engine gets no extra privilege to read namespaces. Linux refuses those of a root
  process to uid 1000 (measured 2026-12-23), so no check depends on them any more. The gateway tells its
  own network namespace from inside it (#583), and the root helper records those of PID 1 before the
  engine starts. The start reads the gateway as uid 1000 and stops if it cannot.
- **S15** — The owner sets up the Prowlarr source with one command, in a session with no film and before the server
  starts (#636, [SEQ-indexer-setup](../diagrams/on-demand-retrieval/02-sequence-indexer-setup.md)). It opens no port,
  keeps the login mandatory and never replaces an account or a source. It prints the number of the source, which goes
  in the record of the **next** session: the running server configuration is already written.
- **S16** — The owner replaces the installed engine with one command, only while no session is open
  (#643, [SEQ-engine-replacement](../diagrams/on-demand-retrieval/02-sequence-engine-replacement.md)). It holds the
  session lock to the end. The new engine is written and checked beside the old one, then shown by renames. The last whole
  engine is kept, and the same tool puts it back when the owner names it.
- **S17** — A session belongs to the engine it was planned with. The start compares the package digest of the
  record with the installed package and refuses before the session is spent.

### Cases

| Case | Result |
|---|---|
| First start | Plan, install the units, write the owner records, then start. |
| Engine stop, crash or client stop | Close, then start a new session. |
| Reboot | Nothing restarts alone. Close, then start a new session. |
| Ctrl-C or a lost connection | The current step stops its own containers before the lock is free. The answer says whether the session must be closed. Pressing Ctrl-C again changes nothing: the wait lasts 60 s at most. |
| Command killed while a step runs | The step keeps the lock until it ends. Other commands answer "busy". |
| Step still running 60 s after an interruption | It is killed. A Docker command it had started can go on for a moment with the lock free. Closing again checks every container. |
| Failed start | The session is spent. Close it, then use a new generation. |
| Two starts, or a start and a close, at once | One runs, the other refuses without any change. |
| Interruption before the engine consumes the permit | Closing revokes it. A late engine start is refused. |
| Interruption while systemd is already starting the engine | Closing does not cancel it. It waits: the revoked permit makes the start fail before the engine runs. |
| Failure before the issued marker | Nothing changed. The answer says that no close is needed, and the same generation can be used again. |
| Interruption between a removal and its record | Closing again sees "removing" and an absent id: it records the absence, and releases nothing without every other proof. |
| Container removed by something else | Refused, with the exact ids of the session. The owner confirms them all once, and closing goes on. |
| Interruption while archiving `tracked.json` | Closing again accepts the archived copy with the same digest. |
| Saved transfer state | Archived with the old session, never loaded by the new client. |
| Server running during the change | Refused. The server is stopped first and started last. |
| Source set-up interrupted | The request already sent ends within one minute. Run the same command again after that. A source that Prowlarr stores later is tested by the next run. |
| Source test without a clear success | An existing source is refused until a clear test. A new one counts only if Prowlarr stored it, because it stores only a tested source. |
| Engine code change | Close the session, run the replacement command, then plan a new generation (S16). The installer alone still refuses a different engine tree. |
| Replacement interrupted | The installed engine is whole or absent, never a mixture. Run the same command again, or `restore`. |
| Session planned before a replacement, not started | Refused by the start, not spent (S17). Plan a new one. |

### Effort finding and delivery

The effort is much higher than the estimate behind the 335/500 score. The command also changes the
permit, the engine start, the storage layout and the server ledger. The issue asks to return to
the owner in that case. Scores are estimates.

| Criterion (weight) | A — all at once | B — start only | C — start and close without film, then films | D — reusable client, several films |
|---|---|---|---|---|
| Unblocks the Pi test (30) | 3 | 4 | 4 | 2 |
| Effort before the first test (25) | 1 | 3 | 2 | 1 |
| Safety of each step (25) | 4 | 4 | 4 | 2 |
| Restart covered (20) | 4 | 1 | 3 | 5 |
| **Total /500** | 295 | 315 | **330** | 235 |

Sensitivity: with restart at 40 and the others scaled down, A 321, B 261, C 323, D 301. C still
leads, but A is then almost equal.

**Decision (owner, 2026-12-23): C.** Fallback: B, by leaving the close command out of the first
delivery.

C comes in two deliveries:

1. **Start and close without a film**: S1–S7, S10–S14. A failed first start can be closed and tried again.
2. **Close a session that held a film**: S8, S9 (#580).

Fact 8 stays true in A, B and C: a second film needs a new session and loses the first one. That
fits a supervised test, not daily use. It needs its own decision before production.

### What implementation changes

- **Permit and records**: `retrieval_lifetime.py`, `retrieval_native_lifetime.py`,
  `retrieval_native_config.py`.
- **Engine start**: `retrieval_native_main.py`, `retrieval_native_service.py`.
- **Command**: `retrieval_session.py` (root), `retrieval_session_steps.py` (uid 1000),
  `_config`, `_containers`, `_engine`, `_film`, `_files`, `_layout` and `_store`.
- **Source set-up**: `retrieval_indexer.py` (uid 1000, #636).
- **Engine replacement**: `replace_retrieval_engine.py` (root, #643), run from the checkout like the installer.
- **Server**: `server-config.ts`, `server-runtime.ts` and `closed-session.ts` (delivery 2).
- **Accepted rule to amend**: "create once, then reuse the exact ids" (2026-12-18) in ADR-0053, the
  lifecycle sequence, the local retrieval README and `retrieval_tracked.py`. The lifecycle
  sequence also shows `systemctl stop` and an engine restart, which this design replaces.

### To prove before relying on it

Proved on this computer with disposable user units: the slice stops before the engine on
`systemctl stop`, a queued start can be cancelled, and a start already running ends on the revoked permit.
Left to the Pi (#509):

- The whole command as root with system units, real containers, the VPN and ARM64.
- The namespace reads of S14.
- The space of deleted films returns to the project quota.

## Code map

Existing files and symbols the flow touches or extends, and planned ones. Paths are relative to
this file.

| Area | File and symbol | Change |
|---|---|---|
| Sheet (library) | [`DetailDialog`](../../../apps/web/src/catalog/DetailDialog.tsx) | starts the prefetch on open, renders the filling Play button, "Other versions" menu |
| Sheet (Discover) | [`TitleSheet`](../../../apps/web/src/discover/TitleSheet.tsx) | same for titles not in the library |
| Player | [`PlayerDialog`](../../../apps/web/src/playback/PlayerDialog.tsx) | failure pause, Retry, closing releases the lease |
| Bell | [`NotificationBell`](../../../apps/web/src/discover/NotificationBell.tsx), `notificationText` | "source found" and "degraded only" reasons (slice 3) |
| Playback decision | [`decidePlayback`](../../../packages/shared/src/playback.ts), `audioTracks`, `effectiveAudioIndex` | input becomes a retrieved generation as well as a library file |
| Start buffer rule | `startBufferTarget` in `packages/shared/src/retrieval.ts` | pure sizing, fill and cap warning (#312); runtime wiring pending |
| Version conformity | `versionVerdict`, `rankVersions` in `packages/shared/src/retrieval.ts` | pure verdict and selection policy (#437); runtime wiring pending |
| Playback sessions | [`registerSessionRoutes`](../../../apps/server/src/playback/session-routes.ts), [`SessionManager`](../../../apps/server/src/playback/session-manager.ts) | accept a retrieved generation, hold the playback lease |
| Transcode | [`createTranscoder`](../../../apps/server/src/playback/transcoder.ts), [`ffmpegArgs`](../../../apps/server/src/playback/ffmpeg-args.ts) | read from the verified-piece pipe (ADR-0034 item 4) |
| Complete-file serving | [`confinedPath`](../../../apps/server/src/playback/routes.ts), `registerPlaybackRoutes` | confine `RETRIEVAL_DIR` beside `MEDIA_ROOT` |
| Probe | [`createFfprobe`](../../../apps/server/src/library/ffprobe.ts), [`localInputArgs`](../../../apps/server/src/ffmpeg-input.ts), `createSourceAdmission` | complete local-source inventory and per-file confined probes (#437); video/subtitle demuxers separated |
| Wishlist | [`WishlistRepository`](../../../apps/server/src/discover/wishlist-repository.ts) | becomes « À venir » (slice 3) |
| Preparation requests | [`PreparationRequestRepository`](../../../apps/server/src/discover/preparation-request-repository.ts) | reused for shared, deduplicated retrieval requests |
| Notifications | [`NotificationRepository`](../../../apps/server/src/discover/notification-repository.ts), [`registerNotificationRoutes`](../../../apps/server/src/discover/notification-routes.ts) | new reasons; channels (slice 3) |
| Notice timer | [`availabilityEvents`](../../../apps/server/src/discover/availability-check.ts), `startAvailabilityCheck` | « À venir » search cadence (slice 3) |
| Timers | [`startSerialTimer`](../../../apps/server/src/timer.ts) | deletion and purge sweep |
| Retrieval scheduler | `apps/server/src/retrieval/scheduler.ts`, `scheduling-policy.ts`, `scheduler-routes.ts` | built (#438): priorities, quotas, bandwidth acknowledgements and authenticated demands; engine/UI integration pending |
| Retrieval cache | `apps/server/src/retrieval/cache.ts`, `cache-repository.ts`, `cache-files.ts`, `cache-policy.ts` | built (#311): generations, verified ranges, ceiling, eviction; no runtime registration yet |
| Retrieval source | `apps/server/src/discover/prowlarr-discovery.ts`, `MovieSourceSearch` | #310 [read-only sheet search](on-demand-source-search.md); version admission (#437), actual retrieval and reviewed VPN wiring remain separate |
| Deletion sweep | `apps/server/src/retrieval/sweep.ts` | planned: 6 h purge, 48 h deletion, favourite trim |
| Push and e-mail | `apps/server/src/notifications/channels.ts` | planned, slice 3 (ADR-0047) |
