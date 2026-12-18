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
  waits with a bounded deadline (REQ-18, REQ-19 kept).
- **Failure** (REQ-56, option B): the buffer keeps playing; at its end the player pauses with
  "source unavailable", retries with backoff, resumes by itself and offers Retry. The VPN kill
  switch ([ADR-0035](../decisions/0035-share-retrieval-vpn-namespace.md),
  [VPN retrieval spec](nordvpn-retrieval.md), #328) forbids any egress outside the VPN; a missing
  VPN is a failure, never a fallback.

### Verified decoder implementation boundary (#313)

`createVerifiedPreparationReader` in `retrieval/verified-ranges.ts` is shared by cache
reconciliation and decoder input. It validates and snapshots the single-file v1 piece layout,
reads an entire piece into a private buffer and returns that exact buffer only when its hash
matches. A short read, sparse hole or corrupt piece remains pending. Earlier coverage records
are observations, never read permission.

`verifiedPreparationStream` supplies sequential verified pieces with backpressure, a finite
per-piece wait and explicit timeout errors. Only complete verified coverage produces normal
EOF. A stalled local filesystem read cannot be forcibly cancelled: it retains its descriptor,
pin and capacity slot until it settles. Deadline/cancellation prevents its late bytes from
being emitted as successful input.

`createVerifiedGenerationSource` supplies a trusted internal `VerifiedSessionSource` to
`SessionManager.open`. It owns a playback pin until player close/idle, independently of the
descriptor pin held by its feeder. The feeder checks the attempt, layout fingerprint, size,
owned cache identity and current epoch; rechecks the startup window; then rehashes each
delivered piece. Epoch/cancellation is checked immediately before forwarding a destination
write. Already written private buffers are not retractable. Generator unwind completes
before descriptor closure and exact decoder-pin release.

The optional feeder extends the existing transcoder/HLS path. Its arguments still use
`localInputArgs`: verified input allows only `pipe` and the `mov` demuxer; library/subtitle
inputs retain their file-only allowlists. The candidate path accepts H.264/AAC from byte zero,
without partial seek/resume. A feeder failure kills decoding and cannot report clean EOF.
Its drain acknowledgement waits for both child stdio closure and source settlement.

Session ownership transfers on `open`, including release on rejected admission. Successful
decoding does not release the playback pin. Closing withdraws the session immediately, then
waits up to two seconds by default for actual drain. Unconfirmed drain remains charged against
the session limit and retains the lease; takeover returns busy instead of starting another
decoder. Shutdown reports unconfirmed resources rather than assuming release.

This is an internal decoder/session implementation. Before calling it, admitted-media
composition must authorize the account/profile, establish the accepted progressive media
profile (front-indexed unencrypted MP4, required usable audio and complete French captions),
derive the current startup target and acquire the matching accepted generation. These facts
cannot be supplied by a browser. The concrete inspector, player retry/seek UI and complete
retrieved-file handoff remain to be integrated. The authenticated admission/session linkage
is described below. Existing library complete-file playback retains its current path.
No real retrieval is enabled by these internal additions.

### Authenticated movie admission (#313)

`POST /profiles/:profileId/retrieval/movies/:tmdbId/playback` accepts only an optional
`audioIndex` (0–99). The server verifies profile ownership and explicit adult eligibility,
then resolves the movie through its one accepted preparation attempt and matching cache
generation. The browser never supplies a source, generation, path, layout, readiness flag,
bandwidth grant or partial seek offset. Missing configuration returns `not_configured`
without starting an inspector, transfer or decoder.

`RetrievedMoviePlayback` coordinates a fresh trusted inspector, cache reconciliation,
`startBufferTarget`, version conformity, scheduler priority and session ownership. The
inspector must qualify container indexing/encryption, original/French audio and the entire
French caption set against the exact generation. Its observations must be at most five
seconds old and match the accepted backend/reference/source/layout/size binding. Driver
responses must retain the existing bounded response contract; admission additionally caps
stream evidence at 128 entries, piece metadata at the verifier's limit and captions at 1 MiB.
Caption syntax checks do not prove language or completeness: these remain explicit inspector
responsibilities. Plain valid cues are normalized and timed against the movie duration.

Fresh locally rehashed contiguous coverage determines filling/readiness. Pending coverage
returns 202 with a bounded `fillRatio`, never a sparse media URL. A ready response is 201
with the existing HLS playback contract, duration, the cap warning (`playbackMayPause`) and
an authenticated French subtitle URL. Unsupported/unqualified media returns 422; busy,
VPN or admission failures return 503; disallowed accounts return 403. No source identity,
generation ID, transfer reference or filesystem path appears in these responses.

The service admits one start at a time with a 35-second response deadline. HTTP disconnection
cancels admission; an ignored cancellation keeps the admission slot occupied until the
underlying operation settles. Late successful opens are closed rather than orphaned. Durable
acceptance and policy are rechecked after asynchronous work. The scheduler consumer is
server-generated, receives playback priority only through this service and is withdrawn on
failed admission or player close. Closing withdraws retrieval before descriptor drainage;
its playback pin remains until drain completes. Shared consumers still retain shared work.

Captions use the fixed private session file `captions-fr.vtt`, served as WebVTT with `no-store`
through the existing session routes. Every session request checks account ownership and the
retrieved profile/adult policy; revoked access withdraws the session and answers 404. DELETE
returns 204 for confirmed cleanup or 202 for withdrawn sessions whose resources still drain.
Closing resources remain charged against capacity. Shutdown prevents an in-flight directory
or caption preparation from spawning a new decoder afterward.

`AppOptions.retrieval.playback` must explicitly supply the owned cache and qualified inspector;
it is never inferred from Prowlarr configuration. The normal executable still supplies neither
the retrieval engine nor this inspector. Actual source submission/probe composition and web
player integration remain necessary before an owner can retrieve and watch a real title.

The web API helper `startRetrievedMovie` sends only identity/audio choice, propagates
cancellation and validates response state/status pairs. It accepts ready URLs only when
the HLS playlist and caption paths match the same server-issued session UUID, then prefixes
the API origin.

### Sheet and retrieved player wiring (#313)

`MoviePlaybackControl` opens one profile/movie-owned prefetch when a non-library movie sheet
opens. Its button shows verified buffer progress and becomes Play after a readiness check.
An early click opens the preparation dialog and raises the same browser consumer to early-click
priority. `GET /profiles/:profileId/retrieval/movies/:tmdbId/readiness` reuses the bounded
admission checks without opening a decoder, acquiring a playback pin or creating playback
priority. It returns `buffered` only for freshly admitted verified coverage. Inspection and
opening share the same finite admission slot.

One serial client controller owns preparation, readiness polling and at most one session.
Polls wait two to five seconds and never overlap. Strict Mode effect replay retains the same
consumer; stale or cancelled responses cannot replace another profile/movie's state. Browser
consumers have a server-controlled 60-second lease and renew every 20 seconds through
`POST /profiles/:profileId/retrieval/consumers/:consumerId/heartbeat`. Renewal cannot revive
an expired consumer or alter the sheet-open timestamp. A lost DELETE or late accepted POST
therefore leaves bounded demand. Expiry withdraws scheduling interest and keeps cached bytes;
actual pause still requires the scheduler's normal acknowledged control cycle. Live queued
requests renew and keep their place. Private session-owned playback demand has no browser
lease and is released through the server session lifecycle instead.

`RetrievedPlayerDialog` reuses the native modal/video controls, history layering and HLS helper.
It plays only the returned session URL and complete French caption track, defaults captions
on and allows one heartbeat in flight. No library Media object or library progress ID is
fabricated. Successful handoff withdraws the browser consumer, leaving only the private
playback consumer. Closing, unmounting and page hiding withdraw preparation and stop known or
late-created sessions. A persisted browser-page restoration creates a fresh controller.
Restart continuations are fenced so closing during an acknowledgement cannot start hidden
playback afterward.
While the sheet remains open after player close, only readiness observation continues;
preparation is not registered again until another explicit Play/Retry action.

On a retrieved decoder failure, the server retains verified output and its viewer lease until
close or idle, allowing already-buffered frames to finish. The UI keeps the video and exposes
an explicit **Play from beginning** action. Accurate partial seek/resume and automatic recovery
from the previous time remain unimplemented; this UI never silently restarts from zero.
Tests and visual/browser acceptance remain deferred to the consolidated validation stage.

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
bounded exponential backoff and preserves unresolved operations after a timeout. It pauses
orphan running jobs and retains bytes on consumer close. A returned `buffered` state is a
display observation; it grants no access to sparse files. Verified playback reads, buffer
exhaustion/pause/resume and session-owned playback/seek requests remain #313 work.

The engine boundary must enforce actual rates before starting, own source admission, cache
reservations and VPN-only transport, and attest locally verified progress. The scheduler
does not convert upstream completion hints into verified byte ranges. Explicit adult policy
and profile ownership are required; role names never establish age or household membership.
`buildApp` accepts this boundary by injection and otherwise returns `not_configured`. The
executable requires explicit activation and a private adult profile policy.

`retrieval/qbittorrent-control.ts` implements private control of an already registered,
selected v1 payload. Each observation checks the installation/client/namespace/storage
identity, a fresh local authority proof, the exact generation path, attempt tag, size and
accepted piece-layout fingerprint. Upstream piece completion remains a hint; it never
replaces the cache's local byte hashes. Hybrid, unqualified multifile, moving, unknown or mismatched
jobs are refused without writes.

Running requires VPN and rate-policy proofs plus sequential mode. An unsafe running cap
is stopped and confirmed before installing a positive per-transfer byte/second limit.
Rate changes require exact readback, followed by confirmed start and bounded effective
rate. HTTP success alone grants nothing. One IO operation occupies the client; cancellation
cannot free its slot before the underlying operation settles. Uncertain writes fence later
control until externally fenced recovery. Draining this control channel does not attest
transfer removal or release cache allocation.

The authenticated transport remains an injected boundary: it must bound responses and IO,
revalidate ownership immediately before each POST and independently withdraw an unqualified
owned client. The ADR-0035 empty-installation controller is not yet this implementation.
No listener, Docker socket or new ingress is added. Source submission, provider metainfo fetching,
qualified nonempty-client transport and executable composition remain pending. Synthetic
control tests are written; execution is deferred to consolidated validation.

#### Metainfo admission before registration

The initial single-file v1 profile validates a private copy of at most 2 MiB of torrent
metainfo before registration. A bounded canonical bencode decoder checks depth, node count,
integer ranges, dictionary ordering and unique keys. SHA-1 over the original encoded `info`
span must equal the selected server-side reference; logical size and piece count must match
the selected size and the cache verifier's limits. This protocol digest identifies a source;
it is not an authenticity signature or media-conformity proof.

The default profile admits ordinary single-file info fields. Multifile, v2/hybrid, symlink/attribute,
external-file and unknown info extensions are refused. The original source basename is
validated as one bounded UTF-8 name; it is never used as a host path. Registration still
needs its write barrier and confirmed mapping to the cache's fixed `payload` path.

The optional private `archiveMovie` profile binds the archive identifier, v1 hash,
exact MP4 `filename` and selected file length in `payloadBytes`. The latter excludes
padding and unrelated files. The archive decoder accepts a flat file list with explicit
padding entries. The MP4 must start on a piece boundary. Only declared zero padding
may complete its last piece. Its length contributes to the layout fingerprint and
the verifier hashes these zeros without exposing them to the player.

The outbound metainfo envelope is rebuilt around the unchanged raw `info` bytes and exact
operator-allowlisted tracker URLs only. Other outer fields, including web seeds and DHT
bootstrap nodes, are discarded. No approved tracker means refusal. The URL allowlist does
not prove DNS/route safety: the private VPN transport must independently enforce destination
and namespace policy. Peer discovery remains disabled by the installation policy.

Threat boundary: providers control every metainfo byte, basename, endpoint and claimed hash.
Admission bounds parsing work, rejects ambiguous identity/path semantics and prevents outer
extensions from introducing extra endpoints. Neither parsing nor copying the admitted artifact
performs IO, reserves storage, creates an attempt or submits a transfer. Each outbound copy is
independent, preventing later caller mutation from changing the retained admitted bytes.
An artifact is not a lasting network authorization: registration must check the current
tracker policy and media/source admission again before dispatch.

#### Bounded VPN metainfo fetch

The inactive `MetainfoFetcher` performs one fixed HTTPS GET through the exact confined client
sharing the already qualified VPN namespace. A mandatory independent permit binds the server-side
source/indexer/reference/size, exact URL, canonical public IPv4 pin, short expiry and positive
metadata-rate grant to current native network/endpoint and exec/TLS policy. Exported network
comparison alone is insufficient. Only ASCII DNS names with alphabetic top-level domains and
port 443 are initially supported; numeric host forms, private/link-local/multicast pins,
credentials, fragments and config-injection characters refuse before fetch IO.

The URL and exact DNS pin are stdin configuration, never process arguments. Curl configuration
loading and URL globbing are disabled. The request keeps TLS verification, binds tun0, excludes
proxies, permits HTTPS only, follows no redirects and applies byte/time/rate limits. The private
executor bounds actual stdout independently of claimed HTTP size. The parser accepts one HTTP
200 response, a permitted binary content type, identity content encoding, unambiguous length/
transfer encoding and at most 2 MiB. No payload file or registration/cache row is created.

Typed process/view and network-profile evidence bracket the fetch under the lifecycle lock.
The installation manifest is rechecked after the permit; changed process/profile, expired
destination/handshake or withdrawn policy discards the response. The permit must include the
aggregate bandwidth allocation: curl's average-rate limit is not a standalone kernel-rate proof
([curl manual](https://curl.se/docs/manpage.html)). The returned immutable `FetchedMetainfo`
contains explicitly unadmitted bytes and must pass bencode/hash/layout/tracker admission before
registration. No host fetch, proxy, alternate resolver or failed-fetch fallback exists.
Source-locator acquisition, private IPC, actual destination/native policy qualification and
runtime wiring remain pending. See [SEQ-metainfo-fetch](../diagrams/on-demand-retrieval/02-sequence-metainfo-fetch.md).

#### Source preparation composition

`MovieSourcePreparation` joins fresh server-side search candidates, a fixed movie target and the
existing stopped-registration controller. New work requires fresh missing-file resolution and
current authorized adult demand. Existing attempts take lookup-only reconciliation before any
metainfo read. A new request selects one deterministic best-seeded valid candidate, captures its
scalar identity and passes an explicit current-fetch predicate to the qualified private reader.
The reader must recheck that predicate after its awaited native proofs, immediately before IO.
The coordinator rechecks current candidate, target, demand and attempt history after the read.
Changed or expired evidence refuses without submission. Only bounded copied bytes reach existing
metainfo admission/registration. Candidate metadata supplies no language or media-conformity proof.
The fetch predicate is revoked when its reader settles on every outcome; post-read validation is
separate. New metadata IO also requires a free private registration channel and no durable
unresolved dispatch on that client, including after restart. One occupied operation is retained
through cancellation until the actual private operation drains.
The first candidate does not automatically fall back to another source after uncertain registration.
No cache allocation, running transfer or playback permission follows from registered preparation.
See [SEQ-source-preparation](../diagrams/on-demand-retrieval/02-sequence-source-preparation.md).

#### Durable stopped registration

`QbittorrentRegistration` writes an uncertain preparation attempt and its exact registration
plan in one immediate transaction before private dispatch. A fresh `needs_preparation` local
resolution and a trusted live adult demand are mandatory. Transient sheet demand does not
create a wishlist entry. The existing wishlist-only claim retains its default behavior.
One active attempt per target and one active registration per v1 reference prevent duplicate
work across connections. A conflicting source/client binding is never substituted in place.
One uncertain dispatched registration blocks new dispatches on that immutable client until
positive acceptance or independently proved retirement. `pending(client)` discovers it after
restart without relying on a browser consumer or a remembered in-process attempt ID.

A compare-and-set marks the sole dispatch before the transport is called. Existing attempts
are lookup-only, including reserved attempts left by a crash; neither timeout nor an empty
lookup causes resubmission or retirement. Positive reconciliation requires the exact local
installation/client/namespace/storage, attempt tag, reference, size and layout; a fresh stopped
snapshot; zero payload progress; and independent write-barrier and dispatcher-finality proofs.
Acceptance records a registered source only. It grants no cache reservation, playback or run.

`reconcileRetirement` provides a separate inactive application recovery path for uncertain
registrations. Its mandatory local observer must independently prove permanently fenced dispatch
and provider finality, including saved-state/configuration non-reuse. An absent torrent, stopped
client, removed container or expired demand alone never proves this. The fresh proof must match
the entire original plan and dispatch timestamp. The application rereads that plan in an immediate
transaction and can retire only still-uncertain work, atomically resetting local availability.
A concurrently accepted attempt remains accepted. Both registration and recovery occupy the same
channel; cancellation retains the slot until the underlying observer settles and suppresses late
publication. Durable `not_accepted` lookup acknowledges a lost application reply without repeating
provider IO. History is retained; another claim needs fresh local resolution and authorized demand.
This path grants no cache reservation, playback or accepted-generation completion. Actual
provider/controller proof composition remains pending. See
[SEQ-registration-retirement](../diagrams/on-demand-retrieval/02-sequence-registration-retirement.md).

The read-only registration slot uses `/data/<attemptId>/payload` inside the qualified private
registration view. The transport must prove this view cannot write payload bytes, reject any
foreign/preexisting job or path, preserve the current tracker/source policy and confirm the
fixed filename mapping while stopped. This is not a cache generation. Only later accepted-
attempt cache admission may allocate a generation UUID; a qualified stopped relocation must
then prove that generation's fixed payload and write quota before rate/start control.

Threat boundary: a remote add receipt is not acceptance, and the client API does not prove
dispatcher finality. The private controller must fence and settle every possible registration
writer, including writers surviving a server restart, before returning positive finality.
Missing or replaced authority, nonzero progress, unproved read-only mapping or a late writer
leaves the attempt uncertain. Bounded public cancellation retains the occupied operation until
actual IO settles. No RPC listener, real source call, VPN operation or runtime activation is
introduced by this implementation. Sequence: [SEQ-stopped-registration](../diagrams/on-demand-retrieval/02-sequence-stopped-registration.md).

#### Operator-owned API channel

`scripts/retrieval_client.py` implements the authenticated Docker-exec loopback wire for the
private operator process, never the application container. It accepts only an immutable
container ID and requires a fresh authority callback before login and every exchange. Read
endpoints are fixed; stop/start/rate commands require one exact v1 reference and a separate
binding-specific permit immediately before execution. This channel creates no listener and
never connects to a provider or the VPN itself.

The subprocess boundary uses nonblocking pipes with bounded request/stdout/stderr sizes and
a finite deadline. Secrets are carried only in stdin configuration and private memory; no
password/cookie is placed in argv, environment, temporary files or diagnostics. Curl startup
configuration, proxy routing and redirects are disabled. HTTP status, cookie and bounded JSON
are checked; a successful command receipt is not a transfer-state acknowledgement.

Threat boundary: the caller must already prove the owned container, namespace, storage,
credential lifetime, VPN policy and actual job binding. This low-level channel does not
manufacture those proofs. A killed Docker CLI does not prove that the remote command or
server operation settled; timeout/overflow leaves writes uncertain and requires independent
controller fencing. Uncertain-dispatch recovery, allocation/relocation
proofs and the application/controller bridge remain separate implementation work. The existing
empty-installation controller is unchanged and does not adopt this channel automatically.

#### Binary stopped-add wire

The operator upload method sends one admitted metainfo blob (at most 2 MiB) and a bounded
session-cookie line through Docker-exec stdin. A fixed Bash helper reads that line, validates
the attempt UUID/cookie syntax, supplies curl configuration through an anonymous descriptor,
and forwards the remaining binary stdin unchanged as one multipart torrent part. An empty
environment and explicit interpreter/tool paths prevent startup-file or function injection.
No shell code, endpoint, filename or form field is supplied by the browser or source.

The fixed qBittorrent 5.3 request uses `stopped=true`, `seedMode=false`, `forced=false`,
`autoTMM=false`, `useDownloadPath=false`, sequential mode and no subfolder.
The stopped job starts with a 1 byte/s download fallback and a fixed 16,384 bytes/s
upload cap per torrent. The upload budget can include file data sent to peers.
Both torrent info and properties must confirm the cap before registration, rate
changes and start. Drift invalidates the rate proof during supervision. The native
controller can still issue a stop. The download destination is only `/data/<attemptId>` in the
private read-only registration view. No magnet/URL field is sent. A separately permitted
single-file rename can map the admitted basename to `payload`; it never chooses another
destination name or directory. For a pinned archive, registration first checks the
stopped file list, piece ranges and selected hashes. One `filePrio` request sets all
other client file IDs to zero priority. A second observation must confirm that only
the MP4 remains selected before rename. Subsequent observations recheck priorities
and project the selected piece hashes and states into file-relative coordinates.
These operations require current authority and binding/write-
barrier permission. A successful response proves neither rename nor stopped registration.

The coordinator must still re-read and confirm the exact job, fixed payload, zero progress,
read-only view and final dispatcher before acceptance. The Bash/proc-descriptor mechanism,
fixed executable paths and qBittorrent behavior must be qualified on each pinned image and
architecture before activation. Upload is not a cache generation, relocation or start grant;
the existing empty-controller lifecycle remains unchanged.

#### Operator dispatch journal

The operator journal is initialized once in a new private `dispatch` directory under the
owned installation. Initialization shares its existing `.lock` and requires a qualified
preflight proving that acquisition was never enabled or that all prior dispatchers are
fenced, with no retained uncertain work. An existing or partial directory is never reused
by initialization. Runtime operations require the existing database; absence never creates
a fresh history.

Each registration binds the installation, immutable client, namespace, storage, attempt,
source, logical size, layout, source basename and exact admitted-metainfo digest. Under the
same lifecycle lock, the journal durably commits `started` before any wire action. A retained
`started` row blocks further dispatch globally, including a replacement client. Each attempt
is one-shot; existing records are lookup-only. The SQLite database is private, uses DELETE
journaling and EXTRA synchronization, and is capped at 10 MiB without automatic pruning.

The action receives a process-bound scoped permit. It must return actual successful
foreground wire receipts for the expected add and optional fixed rename; a swallowed failure,
old receipt or normally returning callback is insufficient. The permit is revoked before
the read-only exact stopped/zero-progress qualification callback. Only then may `complete`
be committed. Current-authority receipt lookup rechecks this immutable completion under the
installation lock; it does not repeat the action or infer state from process absence.

This establishes settled operator dispatch only. The client-state, read-only view, VPN and
source-policy proofs remain separate and fresh. Abnormal foreground exit, callback error,
failed readback, storage failure or process death leaves uncertainty. No automatic clear,
negative provider proof, client replacement, restart or writable fallback is provided. Recovery
of `started` requires separately qualified old-client/writer fencing and provider reconciliation;
a free lock, expired timer, missing PID or empty client lookup is never that proof.
Any unresolved dispatch also suppresses fresh completion receipts for historical attempts;
their completed records remain intact.
`pending()` exposes the retained old binding for recovery without contacting or adopting its
client. The scoped write capability supplies a distinct one-use permit per wire operation;
its consumption precedes external policy evaluation and activity is checked again afterward.
Sequence: [SEQ-dispatch-journal](../diagrams/on-demand-retrieval/02-sequence-dispatch-journal.md).

#### Stopped controller composition

The operator controller composes the wire, scoped dispatch journal and strict client readback.
Its local authority provider must measure the exact binding, fresh VPN/rate/source policy and
the read-only registration view. It also supplies the complete other-job bindings from the
private ledger; the controller rejects foreign, duplicate, missing or remapped inventory.
These local proofs cannot be read from qBittorrent, a browser or publication metadata.

One bounded operation logs in under the lifecycle lock, checks peer-discovery/authentication
preferences and absence of the new slot, uploads once, waits for stopped metadata, optionally
maps the exact admitted basename to `payload`, and obtains fixed-payload/zero-progress readback.
Only genuine scoped wire receipts plus this readback let the journal complete. Existing journal
records never cause another add. Observation obtains a journal receipt and fresh client data
under the same lifecycle lock; current uncertainty suppresses publication.

The exported private transport envelope contains only validated client fields and independent
local proofs. Size, piece count, hashes and the exact layout fingerprint must agree; completion
hints are not file-byte evidence. Collection work, polling and response encoding are bounded,
and the oldest contributing authority observation must still be fresh at publication. Passwords
and raw exceptions are never included. No controller entry point or listener is enabled here;
real local-proof acquisition, abnormal-dispatch recovery and application bridge remain required.

#### Registration view observation

The first local-proof acquisition component inspects the read-only payload view without
opening payload files, credentials, the VPN input or a client API session. Under the existing
installation lock, it reads bounded Docker inspection for immutable client/gateway IDs and
the corresponding host `/proc/<pid>` observations. Kernel cgroup membership, process start
time, network/mount namespace identities and a second inspection fence PID/container drift.
It requires the exact private `/data` bind, a nonprivileged client, and a kernel mount marked
read-only, private, nodev, nosuid and noexec. Descendant/stacked mounts and filesystem aliases
that could expose the payload tree elsewhere refuse. Host and container-view device/inode
identities must agree with the dedicated filesystem UUID and the private downloads directory.
The initial process-membership check requires the unified cgroup v2 Docker identity; unsupported
layouts refuse. See [SEQ-registration-view](../diagrams/on-demand-retrieval/02-sequence-registration-view.md).

Collection is bounded and retains its starting timestamp. The resulting immutable observation
is only one input to the future authority provider: it grants no VPN/rate/source-policy or
credential proof, cache allocation, payload access, dispatch, start or activation. It neither
creates a view nor changes the writable legacy Compose model. Missing `/proc` permissions
refuse; no container execution, writable probe or privileged fallback is attempted. A caller
must keep the lifecycle lock held throughout inspection and the operation it protects.
Mount observation alone does not fence another host writer or a previously detached writable
descriptor. The qualified view-creation/client-lifecycle and writer-fencing procedure remains
required; this observation must never be converted directly into `payloadWritesBlocked=true`.
Docker device mappings and additional device grants refuse on both roles, since raw block I/O
could bypass an otherwise read-only bind. The legacy writable `/data` mapping must refuse.

The kernel checks distinguish per-mount read-only flags from filesystem-wide superblock flags,
as specified by [proc_pid_mountinfo(5)](https://man7.org/linux/man-pages/man5/proc_pid_mountinfo.5.html).
They inspect actual descendants rather than assume Docker's recursive read-only behavior across
kernel versions ([Docker bind mounts](https://docs.docker.com/engine/storage/bind-mounts/#recursive-mounts)).

#### Registration network observation

An inactive observer compares public WireGuard state and the complete exported IPv4/IPv6
iptables/routing policy against an independently reviewed immutable profile. The profile is
a required trusted input: no capture-to-approve, health-based approval or automatic replacement
exists. Exact matching detects drift; it does not establish that the supplied profile is safe.
The provider must separately qualify its semantics, pinned-image compatibility and fault cases.

Fixed read-only selectors obtain the local public key, one exact peer/endpoint, full IPv4
allowed IPs, firewall mark and a recent handshake. Private/preshared-key selectors, `dump`,
`showconf`, active traffic probes and policy mutations are excluded. Both firewall backends,
all available exported tables, full routing tables/rules, disabled IPv6 and local DNS must
match. Ordered rules remain ordered; only generated save-file comments, chain counters and
insignificant whitespace in route text are normalized. Missing tables, malformed data or
non-DROP filter defaults refuse even before comparison. Native nftables objects outside the
iptables export remain outside this observer's coverage and require separate qualification.

Two bounded fixed-helper reads are bracketed by fresh read-only view observations, including
both process generations. A changed client/gateway, namespace, profile or expired observation
refuses. The result retains the oldest timestamp and the profile fingerprint; it grants no
standalone `vpnReady`, payload write barrier, source/rate policy, credential or activation.
Writer lifetime qualification, profile acquisition and complete authority composition remain pending.
See [SEQ-registration-network](../diagrams/on-demand-retrieval/02-sequence-registration-network.md).
The fixed selectors follow [wg(8)](https://man7.org/linux/man-pages/man8/wg.8.html);
the full no-table-selection exports follow [iptables-save(8)](https://man7.org/linux/man-pages/man8/iptables-save.8.html).

#### Tracked writer retirement

The inactive retirement adapter requires a durable birth anchor recorded while the exact owned
client is still Docker-created and never started. It uses an independently provisioned persistent
cgroup v2 parent dedicated to that client incarnation. The anchor binds the installation/storage,
immutable container ID, configured parent, canonical kernel path, boot ID and directory identity.
It never discovers/adopts a running client as a new writer. The registration profile remains
read-only and nonprivileged; creating the parent or launching a container remains operator work.

Retirement commits a `fencing` intent before stopping only that immutable client ID. After a
bounded stop, Docker must report stopped with no pending exec IDs and the same persistent kernel
parent must positively report `populated 0`, including descendants. The adapter checks this twice
under the lifecycle lock and commits `fenced`; a disappeared parent, missing container, changed
boot/inode or timeout is unknown, never success. A pending stop can be retried against the same
tracked immutable client with fresh permission; no add/start/replacement operation is provided.

These records do not clear a pending registration, free cache storage, prove media/provider
state, drain unrelated host writers or acknowledge filesystem writeback. Birth/lifetime
confinement, persistent-parent compatibility and kernel behavior require separate qualification.
Existing untracked clients and existing journals without writer history refuse adoption. Legacy
startup refuses when private dispatch history exists, so it cannot bypass this new lifecycle.
Legacy status also refuses before its old preflight/automatic-cleanup path. Explicit legacy
stop remains available for emergency withdrawal, but supplies no writer-exit receipt.
Only newly initialized private journals contain the writer-history table; older history is
not recreated, upgraded or treated as an empty writer set. The normal executable remains
unwired, and provisioning, confined launch/lifetime and actual cgroup compatibility are unqualified.
The recursive observation follows [cgroup v2 populated notifications](https://docs.kernel.org/admin-guide/cgroup-v2.html#un-populated-notification).
See [SEQ-writer-retirement](../diagrams/on-demand-retrieval/02-sequence-writer-retirement.md).

#### Tracked registration launch

`WriterLifecycle` extends the pre-start/retirement protocol with one-way launch states:
`prepared -> starting -> running`, with a separate `unissued -> uncertain -> settled` launch
receipt. Before the sole exact-ID Docker start, it checks
the never-started confined profile, empty parent and saved queue, the private runtime files,
the exact generated authentication/discovery settings, and a mandatory independent fresh start
permit. It commits `starting` before IO. A genuine foreground command completion is separately
persisted as `settled`; a successful CLI response alone grants no readiness.

Fresh typed network/view evidence, matching process generation and populated parent are required
before `running`. Permission and process evidence are rechecked after asynchronous work. A
`starting/settled` or `running` lookup can only reobserve the same incarnation; it never resends
start. An uncertain launch is uncertain even if the client appears created or running: a late daemon
start cannot be excluded from a stopped/empty snapshot. This state therefore cannot produce
a writer-exit receipt without a separately qualified dispatcher/object-retirement procedure.
Best-effort withdrawal after failure keeps that uncertainty; it does not mint a fenced receipt.

Known-settled launch failures retain the tracked client for explicit retirement; no replacement
or repeated start occurs. Existing private history is not migrated automatically. The normal
executable remains disabled, and these APIs create no parent, container, gateway or host mount.
The separate trusted withdrawal permission must remain independent of startup health. The
start permit must prove current qualified gateway/profile policy before any launch; the typed
network/view callback must use the lock-aware observers. Initial settings are matched against
the native generated template and stored password; they are not inferred from later API hints.
Running PID/start ticks are persisted and cannot be replaced on lookup. `running_anchor_locked`
supplies only this tracked-lifetime gate to the future authority provider, not source permission.
Observation/handshake freshness is checked again after the running commit; a failed check
withdraws without returning readiness. New writer schema is required; old history is preserved.
See [SEQ-registration-launch](../diagrams/on-demand-retrieval/02-sequence-registration-launch.md).

#### Uncertain launch object retirement

An explicit inactive retirement API prevents a delayed start from reusing the old Docker
object. Its separate trusted removal permit must qualify the exact local daemon identity,
version and removal/start exclusion semantics. Birth history retains the daemon ID and immutable
client image, including for withdrawal after a reviewed image-pin update.

The operator journal commits `retiring` with the original request time and daemon scope before
stop/removal. Removal targets only the tracked immutable client ID, after stopped/no-exec and
recursive-empty checks; it uses neither force nor volume removal. A racing late start can make
removal fail; the record remains unresolved. Persistent bind files, images and the cgroup parent
are retained. No mount, payload or profile tree is deleted by this API.

Completion requires either genuine foreground success from the bounded exact-ID removal command,
or an exact positive local `container/destroy` event after the recorded intent. Event recovery
checks client ID, ownership labels, name and birth image. Both paths requalify the same daemon
scope, boot/parent identity and repeated positive empty-parent observations before committing
`retired`. A missing object, missing/expired event or lost reply alone is not success. Event
lookup is bounded and mutation-free; explicit retries may only remove that same old object with
fresh permission and full preflight. Unknown launch certainty remains historical evidence rather
than becoming a successful launch.

The design relies on the daemon rejecting starts during removal and after marking the object dead,
and emitting destruction only after removal. The reviewed upstream implementations illustrate
these contracts ([start](https://raw.githubusercontent.com/moby/moby/master/daemon/start.go),
[remove](https://raw.githubusercontent.com/moby/moby/master/daemon/delete.go)); they do not qualify
the actual deployed version. The mandatory independent removal permit must qualify that version
and local daemon context before use.

Reobservation uses the persisted destruction evidence and fresh empty-parent/daemon scope; it
cannot start or adopt the old client. Original uncertain registration attempts remain untouched.
Provider/application retirement, configuration archival, filesystem writeback and cache release
remain separate. Actual daemon-version semantics and host compatibility require qualification.



#### Stopped relocation into an owned generation

The stopped relocation adapter consumes an accepted original registration and one already
provisioned, pinned generation. Under the lifecycle lock it checks the exact completed original
operator dispatch, current independent accepted-generation/write-barrier/quota policy, original
zero-progress stopped state and the fixed destination payload identity. It journals relocation
intent before the sole exact-hash setLocation command. Only genuine foreground completion and
fresh exact generation-path/zero-progress readback complete it. Unknown outcomes never replay or
become success through observed path alone; they block later registration and writer creation.
Existing completed relocation is observation-only. This protocol opens no writable view and
grants no transfer start; the actual download-view/lifetime transition remains separate.
The private controller must retain the generation pin and exclude other writers/deletion while
this operation runs. Positive source APIs are not physical quota or inode-ownership proof.


`StoppedRelocationController` checks its independent permit and local authority before opening
the recoverable operator journal. A known successful foreground move may settle through at most
five read-only observations, accepting only the original attempt path as a transient location.
`moving`/checking states and old paths produce no proof. Every accepted snapshot still requires
the exact new generation path, original attempt tag, layout, zero progress and current write
barrier. Completed lookup does not enable this transient allowance. A lost reply before or after
effect remains unresolved even when a later location looks correct. Existing operator schemas
are preserved and refused instead of being migrated or reset. Source-cache ownership/birth time,
physical quota and retained generation pins remain independent prerequisites.
The [qBittorrent API contract](https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-%28qBittorrent-5.0%29)
defines setLocation; its HTTP success alone does not establish completion or stopped state.
See [SEQ-stopped-relocation](../diagrams/on-demand-retrieval/02-sequence-stopped-relocation.md).

#### Private retirement packet

`DispatchRetirementReceipt.transport_packet` emits a version-1 canonical UTF-8 packet capped at
16 KiB, after matching the application attempt context and fresh writer receipt. It carries the
complete immutable application plan and an observation timestamp. Operator metainfo digests,
filesystem paths, credentials and archived contents are not serialized. `createPrivateRetirementTransport`
accepts only exact canonical bytes for the captured dispatched plan: duplicate/unknown fields,
wrong versions/kinds, altered identities, alternate numeric representations, malformed UTF-8,
oversized bodies and expired observations refuse. Application proof flags are created only after
that validation. The configured reader must independently authenticate the private operator
boundary; packet syntax never proves provenance. No listener or executable endpoint is enabled.
An undispatched reservation requires separate independent finality and is not served by this
operator-dispatch packet contract. Python encoder and TypeScript decoder share one Unicode byte
fixture in both test suites, in addition to the actual provider-to-encoder composition case.

#### Preserved provider configuration and dispatch retirement

The inactive `RegistrationRetirement.reconcile` composes positive object retirement with
configuration non-reuse. Writer birth records the private same-device config directory's device
and inode; later inspection rejects replacement before launch. The mandatory independent archive
permit must qualify exclusive provisioning, no other config aliases/writers, supported local
filesystem/durability semantics and no accepted application/cache owners. An absent configuration
or a removed container alone is insufficient. No default permit is supplied.

Under the existing lifecycle lock, the provider requires the sole exact unresolved dispatch and
no other nonretired dispatch or active writer in the shared installation. It commits archive
intent before moving only `config` to `retired-config-<immutableClientId>` using same-root
`RENAME_NOREPLACE`, then fsyncs the containing directory. This operation neither overwrites an
archive nor reads/deletes its contents, creates new configuration or touches payload files.
Interrupted movement can resume only with the birth directory identity at the archive and
absence at the original location, followed by another successful directory sync. Missing both
endpoints, replacements, symlinks, permission drift or a recreated source refuse completion.
The [rename](https://man7.org/linux/man-pages/man2/rename.2.html) and
[fsync](https://man7.org/linux/man-pages/man2/fsync.2.html) contracts require actual host qualification.

Operator dispatch retirement and provider completion commit atomically. The original binding,
writer evidence, archive intent and archive directory remain intact. Fresh retired-writer and
archive observations are required again after commit before a receipt is returned. A lost final
reply can recover through durable history and fresh observation without repeating archive IO.
A terminal installation rotation barrier blocks every new writer preparation; a separate retired-
client barrier blocks dispatch/receipt reuse, and all new dispatches require separate configuration
rotation. There is no automatic new client/configuration,
history reset or schema migration. Qualified configuration rotation and the application transport
are unfinished. This receipt grants no application acceptance, cache release, filesystem writeback
or payload access. See [SEQ-provider-retirement](../diagrams/on-demand-retrieval/02-sequence-provider-retirement.md).

Authenticated HTTP routes are:

| Method | Path under `/profiles/:profileId/retrieval` | Contract |
|---|---|---|
| POST | `/movies/:tmdbId` | Open/refresh sheet prefetch with `{ consumerId }` |
| POST | `/movies/:tmdbId/play-intent` | Raise this consumer to early-click priority |
| GET | `/consumers/:consumerId` | Observe only this account/profile's demand |
| POST | `/consumers/:consumerId/retry` | Retry this demand without a body |
| DELETE | `/consumers/:consumerId` | Remove demand; retain shared transfers and cached bytes |

Open requests return 202 when registered, including queued work; capacity refusal returns
429 with `Retry-After: 1`; unconfirmed control returns 503. Missing configuration returns
200 with `not_configured`. Consumer IDs are opaque ASCII identities, fixed to one target
until close. Browsers cannot supply sources, transfer IDs, bandwidth settings or playback
priority. Playback and seek are server session operations, not public priority parameters.
Durable target creation follows authorization, identity and capacity checks synchronously;
rejected retargets/capacity refusals do not create rows. It reuses existing movie targets
without adding wishes, favourites, interests or retrieval attempts.

In-memory limits are 512 tracked targets, 4096 consumers, 64 pending consumers per account
and 64 consumers per target. Full queues explicitly refuse additional demands. Only stopped,
fulfilled targets can be forgotten under pressure; unfinished queued work is retained.
Demand lifecycle is in memory; after restart consumers must re-register, and owned running
orphans are paused. Persistent target retention remains part of the later lifecycle work.
The source engine and persistent owner policy/settings remain
integration work; writing the HTTP boundary does not activate film retrieval.

The retrieved sheet/player integration now uses these routes. Browser HTTP consumers expire
after `RETRIEVAL_CONSUMER_LEASE_MS` (60 seconds) without renewal; internal playback consumers
remain session-owned. Ownership mode cannot be changed by reusing a consumer ID. Heartbeat
renewal checks profile/account eligibility and never creates a durable target or a new transfer.

## 6. Cache ceiling and deletion (ADR-0044, ADR-0045)

- Ceiling = min(owner value, cache usage + free space of the cache volume − 15 % of the volume),
  owner value 100 GiB by default; recomputed before every reservation. The cache usage is added
  because its bytes already lower the reported free space: 15 % of the volume always stays free.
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
are safe integer byte quantities measured on the cache volume; the 15% reserve rounds upward.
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

`retrieval/verified-ranges.ts` reuses the bounded single-file piece verifier from the old #311
branch. It hashes actual descriptor reads, ignores corrupt/short pieces, joins adjacent valid
pieces and fingerprints the ordered layout. Cancellation and read errors invalidate the whole
observation. Such ranges are observations for reconciliation, not authorization for later reads
of a mutable file. Filesystem confinement, ownership, persistent generations, restart fencing,
leases and backend reconciliation remain the next integration work; these modules alone do
not establish a working cache or enable retrieval.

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
The default 10 s deadline and caller/shutdown cancellation bound the response. A timed-out
adapter retains its slot until its promise settles, so repeated requests cannot accumulate
detached work. Late completion checks cancellation before reconciliation or unlink. Shutdown
returns false when work has not drained; its owned file handles must then remain open.

This composes existing boundaries without registering an application runtime. The guarded
physical boundary, actual transfer adapter, startup configuration and playback/scheduler
integration still require their respective qualification and wiring. The fixture tests are
written against real SQLite/files with a fake transfer adapter; execution is deferred to the
owner-requested consolidated final validation.

### Effective eviction (#311)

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

`m`, the 1 GiB / 10 % cap, the 100 GiB default and the 15 % reserve are estimates. The owner
measures them on staging with real titles (NFR-16, NFR-17); the agent never triggers a real
retrieval. Any change goes through ADR-0044.

## 10. Reuse of the unmerged #306 branches

The branches of #310–#315 are not merged and are not touched by this conception. Each
re-planned issue states what it may reuse after review: the verified-read cache of #311
(`23b66eb`), the source search of #310. The VPN namespace of #328 is ported first
(empty installation and controller; migration and saved-transfer tooling dropped). The daily preparation of every
wish (#310, #314 A) is dropped.

## Prowlarr torrent-body acquisition

Discovery retains an optional private `metainfoPath` beside server-only candidate evidence.
The path must target the configured loopback Prowlarr origin and exact indexer download route;
only one opaque base64url protected link and one bounded filename are retained. The API-key
query parameter is removed and duplicate, foreign, malformed or ambiguous locators are refused.
The download path and token never appear in search status, playback responses or event logs.
Existing candidate JSON can omit the locator; no schema migration grants one retroactively.

`createProwlarrMetainfoReader` implements the existing selected-metainfo port. Its mandatory
native observer must independently qualify the exact Prowlarr instance, image, namespace,
source/path and VPN policy with finite metainfo byte/rate limits. The reader compares fresh
immutable scalar observations before and after HTTP, together with current source evidence,
fetch permission and the explicit API-key expiry. Discovery configuration alone cannot supply
that observation. Its real construction remains in the activation milestone; no permissive
observer is installed in `index.ts`.

The request always targets the fixed local proxy, authenticates only through headers and refuses
redirects. The private twenty-second HTTP operation bounds response data to 2 MiB and 4,096
chunks, checks type/encoding/declared length and drains actual fetch/body cleanup before releasing
its occupied slot. Public cancellation suppresses later submission while retaining that slot
through uncooperative underlying work. A private locator or proxy identity change withdraws the
result. Returned bytes remain unadmitted until the existing exact info hash, file geometry and
tracker checks run before stopped registration.

`MovieSourcePreparation` filters unsupported locators when the reader declares support, ranks
candidates deterministically and tries at most three while metainfo is unavailable. Each fetch
predicate is revoked at settlement and current target/demand/candidate evidence is rechecked.
Once bytes reach registration, an uncertain outcome never triggers another source or replay.
The conservative initial path accepts torrent-body HTTP 200 responses. HTTPS and magnet
redirects remain unsupported; this implementation does not prove support for magnet-only
indexers or the owner's real provider configuration. Prowlarr proxy egress qualification,
actual source availability and deployed playback still need separate runtime evidence.

### Relay through the native socket (ADR-0049)

[ADR-0049](../decisions/0049-relay-prowlarr-through-the-native-socket.md) replaces the direct-HTTP
reader, which could not reach an acquisition Prowlarr in the VPN namespace (loopback is per
network namespace):

- The engine (`scripts/retrieval_search.py`) serves `list_indexers`, `search` and
  `read_metainfo` (protocol version 7) on `search.sock`, with its own lock; `control.sock`
  refuses version 7 and keeps answering while a search is in flight. Version 6 `observe_source`
  is no longer called by the server.
- The engine builds every Prowlarr URL and reaches it through `client-prowlarr-guard` inside the
  client container (`docker exec -i`, key on standard input), bracketed by before/after network
  observations; a changed observation discards the answer. It rate-limits per credential and logs
  operation, indexer id and categorical result only.
- The server (`native-search-transport.ts`, shared frame code in `native-socket.ts`) holds no
  Prowlarr URL or key; `PROWLARR_URL` and `PROWLARR_API_KEY` are refused at startup, and
  `apiKeyExpiresAtMs`, `sourcePolicyFingerprint` and `metadataRateBytesPerSecond` left the
  retrieval configuration. `metainfoPath` is an opaque locator id (1,024 entries, 15 minutes).
- Validation of locators and URLs lives in Python; TypeScript checks answer shapes. Shared
  contract fixtures run in both suites.
- Without a qualified engine, search is unavailable and backs off; there is no HTTP fallback.
- Pending: engine entrypoint, key provisioning and Pi Compose wiring (#313, steps 3 and 4);
  owner-run qualification with a real indexer.

## Native stopped-registration transport

`createNativeMovieTransports` supplies both the existing control port and the concrete
`StoppedRegistrationTransport` over one serialized authenticated Unix socket. Version 1 control
frames keep their 16 KiB request bound. Version 2 registration frames carry at most 2 MiB of
already-admitted metainfo as canonical base64 inside a 3 MiB authenticated frame. The application
copies bytes before awaiting and rechecks its dispatch permit after socket identity validation
and immediately before sending. Dispatched operations retain their slot until actual response
close; cancellation does not fabricate remote finality.

The optional `NativeRegistrationBridge` reads a fixed operator-configured application database
in read-only WAL-aware mode. Bounded queries and private descriptor/path identity checks bind
selectors to the actual attempt, target, client, source, layout and committed dispatch timestamp.
A new add requires an uncertain plan with fresh missing-file evidence. The existing native
`StoppedRegistrationController` must still independently qualify source policy, credentials,
VPN, readonly payload barrier and exact client inventory. The matching application plan alone
is not native authority or a grant to download.

The native dispatch journal binds copied bytes by digest before the fixed guarded upload and
rename. Observation resolves an existing exact completed native binding, then performs fresh
stopped readback; it never adds, renames or reconstructs missing history. Versioned replies retain
request-bound authentication and are strictly checked before the application can accept them.
The real TypeScript/Python integration test uses actual migrations, journals and socket framing
with only private client HTTP responses substituted. This port is available to `createMovieRuntime`;
source fetching, native authority construction and startup activation remain unfinished.
The generation preparation transport below supplies stopped relocation and promotion. No live service or image changes follow from this implementation.

## Native generation preparation transport

`createNativeMovieTransports.relocate` supplies the existing movie engine port. It captures the
accepted plan and cache generation, sends separate version 3 relocation and promotion frames,
then obtains an actual native transfer snapshot. A successful response requires the exact
paused job, matching piece layout, sequential mode and current VPN/rate policy. All three
exchanges share one occupied preparation slot. Preflight cancellation dispatches nothing;
a dispatched private exchange retains its slot until actual response close. The engine retains
its durable writer barrier and operation pin through the entire awaited port, including failure.

`NativePreparationBridge` resolves the original completed dispatch from private native history.
The request contains only exact selectors and canonical descriptor identity strings. Its
relocation and promotion controllers must share the identical concrete `SourcePinInspector`
with the transfer controller. Every transition permit rechecks the accepted application source,
current epoch, retained reservation, durable writer barrier, nonempty pin set and actual
birth-time-bound payload descriptor. A matching path or caller receipt grants nothing.
Independent physical quota, all-writer, network and writer-incarnation qualification remains
mandatory inside the existing controllers.

Each transition retains its own existing native deadline and journal. Completed writable
preparation is freshly reobserved through the promotion controller, including repeated relocation
lookups, so no read-only move is replayed after mount promotion. An uncertain promotion blocks
later effects. Version 3 receipts identify the generation, operation and actual observation time;
these receipts precede a separate native control read and never authorize transfer start or
playback themselves. Failures after exact resolution trigger the existing exact-client withdrawal.

The local protocol tests execute fresh relocation and promotion with real application/cache
files and native journals over synthetic external IO. The cross-language socket actor starts
from completed writable preparation, as required by the existing writable supervisor, and proves
fresh readback, occupied-slot exclusion and no replay. Cold readonly-phase service supervision
and native startup construction remain in the activation milestone; no live runtime is enabled.

## First complete movie inspector

The first local composition (`createMovieRuntime`) joins source preparation, durable stopped
registration, cache admission, rate-before-start control and authenticated playback. It requires
explicit qualified native transports, inventory, relocation, physical reservation, current demand
and local-library status. Discovery alone grants no runtime.

The server defaults to disabled. Only `RETRIEVAL_ENABLED=1` loads
`/etc/popcorntv/retrieval-server.json` (root:1000, mode 0440, up to 64 KiB).
The [private schema](../../../apps/server/src/retrieval/server-config.ts) binds the client,
two named socket credentials (`credential` for `control.sock`, `searchCredential` for
`search.sock`, distinct names and keys, ADR-0049 amendment), cache limits, tracker list,
explicit adult profiles and rates. Startup requires a complete native inventory. One transfer
may run at a time. Torrent bodies come through the `search.sock` relay (version 7); the
version 6 `observe_source` request is retired and refused. The engine's production enforcement
reader measures source policy itself; without it the service declines the request. The local
fixture supplies synthetic measurements only. Installation and live qualification remain
owner-run. On the Pi, [ADR-0050](../decisions/0050-pi-retrieval-topology.md) fixes the topology
(two Compose projects, opt-in overlay `compose.retrieval.yml`, acquisition Prowlarr made by a
fixed creator, engine modules in the lifetime package, native ARM64 builds) and the
[lifecycle order](../diagrams/on-demand-retrieval/02-sequence-pi-staging-lifecycle.md).

The [complete movie sequence](../diagrams/on-demand-retrieval/02-sequence-complete-movie.md)
records this conservative initial profile, without replacing the progressive target contract.

`CompletedMovieInspector` starts bounded background work once the first 64 KiB or the entire file is reported available.
Telemetry only triggers inspection: the descriptor-bound readers hash the actual pieces before
use. The supported profile is a front-indexed, nonfragmented MP4 with one clear AVC video track,
AAC audio and an embedded French `mov_text` subtitle. Bounded structural parsing rejects protected
sample descriptions, encryption groups, external data references and unsupported boxes. Actual
FFprobe stream metadata must match that profile; pipe-only FFmpeg extraction must finish and the child must
close before normalized WebVTT is published. A verified prefix of up to 8 MiB suffices only
for a single plain tx3g track with one sample per chunk, matching size, offset and timing
tables, and all dialogue present. Only a final zero-duration two-byte sample may be absent.
The cue count must match the text-bearing samples. Otherwise extraction awaits the full file. Unsupported profiles
remain unavailable rather than receiving invented media/caption evidence.

Evidence is bound to the exact generation, file identity, layout and reconciled epoch. Each
readiness admission freshly hashes the startup window and obtains fresh private control policy;
subsequent decoder reads rehash their pieces. Operation pins retain descriptors and native IO
through actual drain and do not mark the movie as watched. Playback pins retain their existing
last-played semantics. Inspection runs outside the polling request; shutdown aborts and drains it
before closing application storage. A failed operation may be drained without being successful;
an unsettled underlying operation still occupies its slot.

The opt-in `movie-runtime.integration.test.ts` exercises real SQLite/cache/authentication, media
inspection, French caption extraction and HLS generation from a generated MP4. Only external
provider/native/physical edges are synthetic. It additionally damages bytes after initial
inspection and verifies readiness refusal before restoration. This proves local composition,
not provider acquisition, browser rendering, physical quota enforcement or Pi deployment.

## Code map

Existing files and symbols the flow touches or extends, and planned ones. Paths are relative to
this file.

| Area | File and symbol | Change |
|---|---|---|
| Sheet (library) | [`DetailDialog`](../../../apps/web/src/catalog/DetailDialog.tsx) | starts the prefetch on open, renders the filling Play button, "Other versions" menu |
| Sheet (Discover) | [`TitleSheet`](../../../apps/web/src/discover/TitleSheet.tsx), `MoviePlaybackControl` | local movie prefetch, verified filling/Play state and retrieved-player action; version menu remains planned |
| Player (library) | [`PlayerDialog`](../../../apps/web/src/playback/PlayerDialog.tsx) | existing library resume/progress remains unchanged |
| Player (retrieved) | `apps/web/src/playback/RetrievedPlayerDialog.tsx`, `movie-playback.ts` | local owned HLS/captions, preparation states, bounded heartbeats, explicit restart and close; previous-time automatic resume pending |
| Bell | [`NotificationBell`](../../../apps/web/src/discover/NotificationBell.tsx), `notificationText` | "source found" and "degraded only" reasons (slice 3) |
| Playback decision | [`decidePlayback`](../../../packages/shared/src/playback.ts), `audioTracks`, `effectiveAudioIndex` | input becomes a retrieved generation as well as a library file |
| Start buffer rule | `startBufferTarget` in `packages/shared/src/retrieval.ts` | pure sizing, fill and cap warning (#312); used by local admission and UI; real-engine validation pending |
| Version conformity | `versionVerdict`, `rankVersions` in `packages/shared/src/retrieval.ts` | pure policy (#437), checked by local admission; complete-file inspector implemented locally; native qualification pending |
| Playback sessions | [`registerSessionRoutes`](../../../apps/server/src/playback/session-routes.ts), [`SessionManager`](../../../apps/server/src/playback/session-manager.ts), `RetrievedMoviePlayback`, `registerRetrievedMovieRoutes` | local authenticated movie admission, verified HLS, session-owned captions, UI and lease; complete-file inspector and engine composed locally; startup/native activation pending |
| Transcode | [`createTranscoder`](../../../apps/server/src/playback/transcoder.ts), [`ffmpegArgs`](../../../apps/server/src/playback/ffmpeg-args.ts), `createVerifiedGenerationSource` | local verified-piece pipe, admitted routes and separate descriptor/playback ownership; local FFmpeg integration verified; deployed playback pending |
| Complete-file serving | [`confinedPath`](../../../apps/server/src/playback/routes.ts), `registerPlaybackRoutes` | confine `RETRIEVAL_DIR` beside `MEDIA_ROOT` |
| Probe | [`createFfprobe`](../../../apps/server/src/library/ffprobe.ts), [`localInputArgs`](../../../apps/server/src/ffmpeg-input.ts), `createSourceAdmission` | complete local-source inventory and per-file confined probes (#437); video/subtitle demuxers separated |
| Wishlist | [`WishlistRepository`](../../../apps/server/src/discover/wishlist-repository.ts) | becomes « À venir » (slice 3) |
| Preparation requests | [`PreparationRequestRepository`](../../../apps/server/src/discover/preparation-request-repository.ts) | reused for shared, deduplicated retrieval requests |
| Notifications | [`NotificationRepository`](../../../apps/server/src/discover/notification-repository.ts), [`registerNotificationRoutes`](../../../apps/server/src/discover/notification-routes.ts) | new reasons; channels (slice 3) |
| Notice timer | [`availabilityEvents`](../../../apps/server/src/discover/availability-check.ts), `startAvailabilityCheck` | « À venir » search cadence (slice 3) |
| Timers | [`startSerialTimer`](../../../apps/server/src/timer.ts) | deletion and purge sweep |
| Retrieval scheduler | `apps/server/src/retrieval/scheduler.ts`, `scheduling-policy.ts`, `scheduler-routes.ts` | local priorities, quotas, acknowledged bandwidth and expiring browser demands; engine composed and locally tested; native startup activation pending |
| Retrieval cache | `apps/server/src/retrieval/cache.ts` | planned: generations, verified ranges, ceiling, eviction (reuses #311 after review) |
| Retrieval source | `apps/server/src/discover/prowlarr-discovery.ts`, `MovieSourceSearch`, `createProwlarrMetainfoReader` | private key-free proxy locator and bounded qualified torrent-body reader composed locally through metainfo admission/HLS; native Prowlarr qualification and real acquisition remain inactive; magnet redirects unsupported |
| Payload view observation | `scripts/retrieval_view.py` | separate strict readonly registration and guarded writable kernel observations; immutable operator-supplied image/profile binding; no quota, complete runtime authority or activation |
| Guarded stopped creation | `scripts/retrieval_creation.py` | inactive first-installation metadata-only create; fixed name, immutable image, readonly payload and exact foreground CID/created readback; existing writer anchoring/launch remains separate; no automatic recovery or runtime activation |
| Phase-specific network observation | `scripts/retrieval_network.py`, `scripts/retrieval-network-read.sh` | inactive separately typed readonly/writable tunnel/exported-policy comparison against required independently reviewed policy; writable guard identity is retained; no profile-safety or complete authority grant |
| Stopped generation relocation | `scripts/retrieval_relocation.py`, `PrivateClientSession.relocate_stopped` | inactive accepted-source to pinned empty generation, write-ahead sole move and strict stopped/read-only readback; unknown effects block later activity |
| Payload process quota guard | `deploy/local-retrieval/client-guard/`, `client.Dockerfile`, Dockerfile `retrieval-runtime` | inactive supplemental filter with fixed build-time roles for client/server, healthchecks and private HTTP/metainfo/upload; preserves existing sandbox; physical quota and runtime qualification remain required |
| Writable mount promotion | `client-guard/cmd/client-view-promote/`, `scripts/retrieval_promotion.py` | inactive finite descriptor-bound transition with original dispatch/relocation, write-ahead intent, exact foreground receipt and separate writable readback; unknown effects block other native writes across restart; actual authority/IPC and guarded launch integration pending |
| Scheduler source composition | `MovieRetrievalEngine`, `MovieSourcePreparation`, `RetrievalCache`, `QbittorrentControl` | inactive linear source/cache/rate-before-start composition; actual hash progress, conservative absent media window, mandatory native inventory and writable-view boundaries; private executable wiring pending |
| Native authority composition | `scripts/retrieval_authority.py`, `create_native_control_service` | actual readonly/preparation/writable readers, private credentials and native/application job history construct registration/promotion/control providers; assembled authenticated service requires finite scheduler grants and an explicit independent enforcement reader with no default approval; production enforcement reader, process lifetime, Prowlarr qualification and application startup remain pending |
| Native transfer control | `scripts/retrieval_control.py`, `PrivateClientSession.control` | inactive exact generation and fixed stop/start/rate wire requiring matching completed mount promotion, durable one-shot intent, genuine foreground receipt and observed settlement; unknown effects block later native writes across restart; actual writable-view/authority construction and activation pending |
| Expiring scheduler grants | `RateGrantRepository`, `scripts/retrieval_rate_grant.py` | private transactional grants expire after 30 seconds; pending reductions retain the previous observed bound, confirmed complete plans renew atomically, and native source/epoch/descriptor inspection independently gates rate/start and exposes expiry to supervision; no physical or VPN qualification and no startup activation |
| Native control IPC | `scripts/retrieval_native_socket.py`, `apps/server/src/retrieval/native-control-transport.ts` | inactive authenticated bounded Unix-socket bridge to the actual native controller; requires concrete application source/pin inspection and resolves selectors through read-only completed history, drains private IO before releasing cache pins and independently attempts exact-client withdrawal on native failure; periodic native supervision and graceful withdrawal are composed; version 2 registration shares this channel; version 3 generation preparation also shares it; source fetching and runtime activation remain pending |
| Native source and pin inspection | `scripts/retrieval_source_pin.py` | actual accepted application registration, current reconciled epoch, retained writer barrier and non-evicting generation read from two fresh SQLite snapshots around descriptor-bound payload/directory identities and Linux birth timestamps; required by the socket controller, repeated before private IO; no quota, VPN, scheduler grant or continuous writer lease authority |
| Readonly startup supervision | `scripts/retrieval_readonly_runtime.py`, `NativeControlService.supervise` | concrete settled-writer, immutable guarded readonly view and exported network comparison before any promotion; no promotion requires this observer, incomplete promotion refuses, completed promotion retains writable supervision; inspection identity grants no source/cache/rate authority; operator startup construction remains pending |
| Writable runtime measurements | `scripts/retrieval_runtime.py`, `WriterLifecycle.running_incarnation_locked` | optional concrete native-controller composition binds settled PID/start ticks, exact guarded writable view, completed promotion origin, retained generation, exported network policy and two finite project-quota reads; preserves the oldest timestamp and refuses drift; inspection-only, with independent physical/all-writer/grant qualification and readonly helper artifact qualification still required |
| Pre-promotion quota measurements | `ClientQuotaReader(readonly=True)`, `ReadonlyPreparationInspector` | separate fixed GET-only helper requires strict readonly topology; tracked writer/view and actual accepted source/pin/epoch bracket two quota reads before promotion; limits, reservation and volume reserve checked; inspection-only, independent enforcement/all-writer qualification still mandatory |
| Fixed readonly quota transport | `scripts/retrieval_quota_reader.py`, `client-guard/cmd/client-view-promote/quota_linux.go` | runtime-default exact-client GET-only helper role, fixed descriptor/namespace/project, fresh UUID and canonical inspection-only foreground receipt, actual writer/view bracketing; no host quota capability, setters or automatic retries; new inactive artifact requires independent qualification |
| Writer lifetime barrier | `retrieval_cache_writers`, `CacheRepository.retainWriter`, `NativeControlServer.service_actions` | writer ownership survives ordinary unpin/pause/cancellation/recovery; reader pins still block eviction selection, exact terminal removal/descriptor proof clears the barrier during eviction; periodic native health checks need no application request, latch failures and retry withdrawal only; external process lifetime and physical enforcement still require qualification |
| Verified prefix metadata | `VerifiedGenerationProber`, `createVerifiedFfprobe` | inactive bounded freshly hashed prefix through fixed pipe-only MP4 probing; actual descriptor/child drain and operation pins; metadata only, without encryption/caption/readiness attestation |
| VPN metainfo acquisition | `scripts/retrieval_metainfo.py` | inactive fixed-client HTTPS/public-IP-pin fetch with mandatory independent source/native-policy/rate permit and bracketing observations; bytes remain unadmitted |
| Preserved provider retirement | `scripts/retrieval_retirement.py`, `scripts/retrieval_archive.py` | inactive exact-birth config archive with durable intent, atomic operator retirement and permanent rotation barrier; qualified permits and application transport pending |
| Application registration retirement | `QbittorrentRegistration.reconcileRetirement`, `RegistrationRepository.retireUnaccepted` | inactive exact-plan/fresh-finality recovery, atomic uncertain-only retirement and local-resolution reset, durable success lookup; provider composition pending |
| Tracked writer retirement | `scripts/retrieval_writer.py`, private operator writer history | inactive pre-start anchor, write-ahead stop intent and positive subtree-exit observation; no dispatch retirement or storage-release grant |
| Uncertain launch object retirement | `WriterLifecycle.retire_object`, `scripts/retrieval_removal.py` | inactive exact-ID removal with durable intent, positive foreground/event completion and fresh empty-parent proof; pending registration and cache ownership stay unchanged |
| Tracked registration launch | `WriterLifecycle.launch`, `running_anchor_locked` | inactive one-way start with optional immutable guarded image profile, genuine foreground settlement and strict readonly launch evidence; guarded live authority refuses unsettled execs; uncertain starts remain blocked |
| Deletion sweep | `apps/server/src/retrieval/sweep.ts` | planned: 6 h purge, 48 h deletion, favourite trim |
| Push and e-mail | `apps/server/src/notifications/channels.ts` | planned, slice 3 (ADR-0047) |
