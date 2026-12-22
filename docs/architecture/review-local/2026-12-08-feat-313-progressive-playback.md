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
- Private qBittorrent observation and confirmed pause/rate/start control check exact owned job and client authority; no executable transport or source submission is activated.
- Single-file v1 metainfo admission checks original info identity, selected length and piece geometry, then builds an independent artifact containing only approved tracker endpoints. Registration and media conformity remain separate requirements.
- Durable stopped registration persists exact plans with uncertain attempts, commits a sole dispatch marker and accepts only fresh exact stopped/zero-progress snapshots plus private write-barrier/source-policy/writer-finality proofs. Transient demand creates no wishlist entry; acceptance creates no cache generation.
- The operator-owned API channel implements stdin-only login/cookies, fixed reads and individually permitted stop/start/rate commands through an immutable container ID. Nonblocking pipes bound request/response/diagnostics and deadline; this adds no application ingress and does not change the empty-installation lifecycle.
- Binary stopped-add upload forwards at most 2 MiB of already-admitted immutable bytes through stdin. A fixed helper separates cookie configuration and binary data with anonymous descriptors; explicit stopped/manual/sequential/no-download-path settings and positive fallback caps are fixed. Separately permitted basename-to-payload rename is implemented; neither response grants acceptance.
- The operator dispatch journal commits an exact `started` binding before IO under the existing lifecycle lock. Genuine foreground wire receipts and qualified readback are required before `complete`; missing/partial history never initializes implicitly, and an unresolved record blocks replacement clients. Recovery discovery retains the old binding without adopting it.
- The stopped controller now composes that journal, private wire and strict readback. A mandatory independent authority provider supplies local policy/barrier facts and the complete known-job bindings. Unknown, duplicate, missing or remapped inventory refuses; fixed-payload layout and zero progress are checked before completion. Fresh observation runs under the same lifecycle lock and exports only validated fields to the private transport.

## Validation status

Historical entries below record earlier deferred checks. The 2026-12-13 first-journey
checkpoint supersedes that deferral for the explicitly listed TypeScript/FFmpeg and Python
suites only; other unrun gate and operator checks remain pending.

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
- Synthetic qBittorrent cases cover ownership/layout rejection, exact rate readback, pause before reduction, VPN/policy withdrawal, uncertain writes and cancellation retaining the occupied slot. They remain unrun.
- Static inspection found a write-rejection race before slot release. The recovery latch now precedes release; a deferred microtask regression is written. Known unsafe running readbacks trigger bounded compensating pause. Final static verification identified no remaining concrete findings in this adapter; runtime proof remains pending.
- Metainfo tests cover malformed canonical encoding, exact identity/size, unsupported path/extensions, tracker filtering and immutable retained bytes. Byte/depth/node/shared-buffer cases use otherwise admissible envelopes so each tested guard determines refusal. These cases remain unrun.
- Final static verification identified no remaining concrete findings in metainfo admission. This does not qualify provider fetching, media conformity, registration or connected operation.
- Stopped-registration integration cases use the real SQLite repository and metainfo admission with only the private transport doubled. They cover transaction rollback, independent connections, restart discovery, no redispatch, binding/policy changes, uncertain responses, cancelled IO retaining its slot and invalid positive receipts. All remain unrun.
- Migration `0015_retrieval-registration.sql` and its snapshot/journal were generated by the installed Drizzle Kit without applying a database migration. No database or running service was changed by generation.
- Initial stopped-registration inspection identified missing restart discovery. The bounded `pending(client)` accessor and independent-connection recovery case address it. Final independent static verification completed on 2026-12-09 and identified no remaining concrete findings in that tranche; execution validation remains pending.
- API-channel tests cover credential placement, fixed selectors, authority and binding permits, invalid rates, HTTP/JSON failures, failed reauthentication and bounded disposable local subprocesses. They remain unrun; no Docker, real API, tunnel or provider command was executed. Ruff formatting/lint pass. The module and tests are included in `just retrieval-check` and staged Python checks for final validation.
- Static verification of the operator API channel identified no remaining concrete findings in that tranche. Remote finality, multipart registration and application composition remain outside this result; execution validation remains pending.
- Stopped-add tests retain actual Bash descriptor handling while substituting the HTTP executable, check exact binary hash/length and fixed request fields, and prevent invalid-helper cases from contacting localhost even if guards regress. Full-frame runner limits, invalid names/UTF-8, permissions and unsuccessful receipts are covered by written cases. All remain unrun. Ruff and ShellCheck pass; final independent static verification identified no concrete findings in this inactive upload tranche.
- Journal cases use real private files/SQLite and the real wire receipt constructor with only the HTTP executor doubled. They specify commit-before-IO, no replay, durable uncertainty, replacement blocking, lost-history refusal, artifact ownership, real process lock exclusion and scoped capability revocation. They remain unrun; the operator journal was not initialized on any real installation.
- Static inspection identified a permit reused across add/rename and consumption after policy callbacks. Fresh per-operation closures, atomic consumption before policy and post-policy activity checks fix this. Deterministic stale-callback, reentry and revocation cases are written; final static verification identified no remaining concrete findings in this inactive journal tranche.

## Private qBittorrent control construction

Continue the existing private transport boundary from ADR-0035. The current installation
has no host port and verifies an empty queue; this work must not silently activate a new
ingress or reinterpret its empty-installation proof as an acquisition qualification.

| Criterion | Weight | A: bounded adapter over private control | B: expose another HTTP ingress | C: give the application Docker access |
|---|---:|---|---|---|
| Isolation | 40 | 5 — preserves reviewed private boundary | 3 — new ingress needs qualification | 0 — excessive control; excluded |
| Exact cache/source binding | 25 | 5 — generation/tag/layout checks | 4 — possible with more exposed surface | 2 — raw daemon privilege is unrelated proof |
| Reuse | 20 | 4 — adapts the retained snapshot protocol | 3 — new deployment route | 3 — uses CLI but widens authority |
| Effort | 15 | 4 — focused control adapter | 3 — network/auth/deployment changes | 5 — short but unsafe |
| Total /500 | 100 | **465** | 325 | 185 — excluded |

A is recommended. Sensitivity with isolation 20, binding 35, reuse 25 and effort 20:
A 455, B 335, C 245 (excluded). Implement observation and stopped/rate/start control for
already registered owned transfers first. The transport must authenticate privately,
bound responses/timeouts and revalidate client/namespace/storage authority before writes.
No browser-supplied URL/hash/path, `all` selector, Docker socket or new listener is introduced.

Sequence: validate binding → fresh owned snapshot → stop unsafe running limits → confirm
pause → install bounded positive rate → confirm actual limit → start → confirm resulting
state/rate. HTTP 200 is never an acknowledgement. Missing metadata or ambiguous state leaves
control unconfirmed; no new grant follows. New submission, provider metainfo fetching, qualified
nonempty-client transport and executable composition remain distinct required steps.

## Metainfo admission construction

Implement the accepted single-file v1 profile before source registration. The bounded decoder
is specific to this profile; no generic torrent library or additional runtime dependency is
introduced. Scores below are design estimates, not measured outcomes.

| Criterion | Weight | A: bounded v1 decoder | B: general bencode dependency plus guards | C: forward opaque metainfo |
|---|---:|---|---|---|
| Exact identity | 30 | 5 — raw info span and canonical validation | 4 — requires raw-span support | 0 — no admission proof; excluded |
| Accepted profile | 25 | 5 — explicit single-file fields | 3 — additional extension filtering | 1 — client decides after dispatch |
| Bounded work | 20 | 4 — explicit byte/depth/node limits | 2 — generic parse needs external qualification | 1 — no local parse bound |
| Maintenance | 15 | 3 — small protocol-specific decoder to maintain | 4 — parser maintained upstream | 5 — minimal local code |
| Reuse | 10 | 2 — deliberately narrow profile | 4 — general parser | 5 — immediate forwarding |
| Total /500 | 100 | **420** | 335 | 170 — excluded |

A is recommended under the current narrow profile. Sensitivity: identity 20, profile 20,
bounded work 20, maintenance 25, reuse 15 gives A 385, B 340, C 240 (excluded). B is the
fallback if broader formats justify a qualified general parser; it must still expose the
original raw info span and enforce parsing budgets. Protocol reference:
[BEP 3](https://www.bittorrent.org/beps/bep_0003.html).

## Stopped-registration construction

Preserve accepted-attempt cache admission: registration must not acquire writable payload
storage before acceptance. Use a private read-only registration view, followed by separately
qualified stopped relocation into an allocated cache generation. Scores are design estimates.

| Criterion | Weight | A: stopped read-only registration | B: reserve a cache generation before acceptance | C: add directly into writable storage |
|---|---:|---|---|---|
| Write isolation | 40 | 5 — no payload writes during registration | 4 — guarded provisional generation needed | 0 — unbounded unaccepted writer; excluded |
| Crash recovery | 25 | 5 — durable attempt and sole dispatch marker | 4 — additional provisional lifecycle | 1 — add receipt cannot settle writers |
| Existing cache contract | 15 | 4 — retains accepted-attempt admission | 2 — changes ledger acceptance semantics | 5 — simple call but bypasses admission |
| Construction effort | 10 | 3 — private barrier and relocation remain to qualify | 2 — new ledger lifecycle and recovery | 5 — shortest implementation |
| Storage identity | 10 | 4 — explicit registration/generation distinction | 5 — one generation from the start | 1 — no prior owned binding |
| Total /500 | 100 | **455** | 360 | 160 — excluded |

A is recommended. Sensitivity with isolation 25, recovery 30, cache contract 20, effort 15
and storage identity 10 gives A 440, B 340, C 215 (excluded). B is a design fallback requiring
an explicit cache-ledger lifecycle change; it is not a switch to enable during rollout.
The saved coordinator grants acceptance only, never payload allocation or start permission.

## Binary upload construction

Keep both the cookie and binary metainfo off argv, environment and temporary files. Use
ordinary anonymous pipes with fixed descriptor ordering; no source text becomes shell code.
Scores below are construction estimates; pinned-image compatibility is still unqualified.

| Criterion | Weight | A: separate anonymous descriptors | B: private metainfo staging file | C: interpolate credentials into argv |
|---|---:|---|---|---|
| Credential isolation | 30 | 5 — cookie only in private stdin/configuration pipe | 5 — stdin cookie remains possible | 0 — process-list exposure; excluded |
| Binary preservation | 25 | 5 — raw bytes go to curl stdin | 5 — ordinary binary file input | 2 — unsuitable mixed string representation |
| Bounded lifetime | 20 | 4 — bounded frame and pipe operation | 2 — orphan file cleanup/fencing required | 4 — bounded input possible |
| Compatibility | 15 | 3 — requires qualified Bash/proc descriptors | 4 — simpler curl file input | 4 — simple process invocation |
| Construction effort | 10 | 4 — one narrow helper | 3 — exclusive staging and verified cleanup | 5 — short but unsafe |
| Total /500 | 100 | **440** | 405 | 240 — excluded |

A is recommended. Sensitivity with isolation 25, binary 20, lifetime 15, compatibility 30
and effort 10 gives A 415, B 405, C 270 (excluded). B is a design fallback if descriptor
support cannot be qualified; it requires a separately reviewed staging/cleanup lifecycle,
never an automatic fallback to writable storage. qBittorrent 5.3 request fields were checked
against its [release source](https://github.com/qbittorrent/qBittorrent/blob/release-5.3.0/src/webui/api/torrentscontroller.cpp).

## Operator journal construction

Keep the independent privileged operator's write-ahead fence in its private installation
state, separate from the application's attempt ledger. The existing lifecycle lock serializes
both. Scores below are design estimates, not measured filesystem durability results.

| Criterion | Weight | A: private SQLite journal | B: atomic JSON history | C: PID/lock presence only |
|---|---:|---|---|---|
| Durable commit | 35 | 5 — explicit transactions and EXTRA synchronization | 4 — replacement and fsync protocol required | 0 — no persistent dispatch record; excluded |
| Crash recovery | 25 | 5 — immutable binding and started/completed distinction | 3 — history ordering and partial-state checks to implement | 0 — absence cannot prove remote completion; excluded |
| Privilege isolation | 20 | 5 — private operator state | 5 — private operator state | 2 — no exact persisted binding |
| Construction effort | 10 | 3 — bounded schema and scoped receipt checks | 3 — custom atomic file protocol | 5 — minimal local code |
| Bounded state | 10 | 4 — page cap, indexed unresolved record | 3 — explicit history inventory budget needed | 5 — little state but unsafe |
| Total /500 | 100 | **470** | 375 | 140 — excluded |

A is recommended. Sensitivity with durability 25, recovery 25, isolation 15, effort 20 and
state bound 15 gives A 445, B 355, C 205 (excluded). B is a design fallback requiring its
own atomic-write/history qualification; neither choice permits clearing uncertainty from a
timeout or process absence. SQLite/filesystem durability and qualified controller composition
remain prerequisites to activation.

## Required continuation

- Complete the private provider/controller transport around the composed stopped controller: bounded metainfo fetch, complete independent local-proof acquisition, provider reconciliation of abnormal dispatch, stopped relocation and application/controller bridge. Normal foreground completion, strict client readback, kernel view observation, exported network-policy comparison, tracked writer retirement, one-way confined-launch and uncertain-launch object-retirement protocols are implemented. Qualified parent/view provisioning, actual start-policy/lifetime/network-profile semantics/native nftables/fault qualification, complete authority composition, actual daemon removal/start-exclusion qualification, qualified provider archive/ownership policy, qualified configuration rotation, application transport mapping and actual pinned-image/filesystem qualification remain pending. The inactive provider now composes exact object retirement with birth-inode configuration archival and atomic operator dispatch retirement. The application now consumes explicit exact-plan finality in its existing serialized registration channel; it cannot manufacture that proof from a stopped or removed container.
- Supply the actual qualified inspector/source engine and owned cache composition in the executable. The admission service consumes explicit trusted media/track/caption evidence; it does not manufacture these facts from a publication match.
- Complete retrieved-file handoff, bounded missing-range seek and automatic recovery/resume at the previous time remain unfinished. Current retry is explicit from byte zero for the accepted MP4/H.264/AAC progressive profile.
- Require a qualified transcoder adapter that acknowledges verified source/child drainage; custom adapters must honor the optional-input contract.
- Run consolidated tests/typecheck/build and repair failures before delivery. Revalidate inherited #311/#438 code as part of that stage.
- #311 physical quota/container qualification and real source-engine wiring remain pending. No claim is made that an actual film is downloadable/playable through this checkpoint.
- No push, pull request, merge or deployment was performed.

## Stopped controller checkpoint — 2026-12-09

- Composed tests use the actual wire/session parser, scoped receipts, lifecycle lock and private SQLite journal, with only process I/O doubled. Cases cover positive completion, lookup without replay, unknown outcome, delayed rename, inventory ownership, stale/withdrawn authority, metadata/layout/progress/rate checks and changes during collection. Receipt tests also cover refusal to read during uncertainty and authority rechecking after readback. All are written and unrun.
- The component recipe and staged Python source inventory include the controller and its tests. Ruff lint/format and whitespace checks passed. Static production/test inspection found no concrete remaining findings in this tranche; it does not qualify the actual runtime or replace deferred execution validation.
- Owner steering: continue local implementation and flag a worthwhile staging candidate once the connected retrieval-to-playback journey is ready for consolidated validation. No staging deployment is requested or performed by this checkpoint. The real local-proof provider, bounded provider fetch, application bridge, physical storage qualification and abnormal-dispatch recovery still prevent that claim.

## Kernel view observation checkpoint — 2026-12-09

- Added inactive `RegistrationViewInspector.observe_locked` as one input to the future authority provider. It brackets exact owned Docker inspection with bounded host procfs observations, verifies process membership/start and namespace identities, and compares private host/container-view directory identities with the dedicated filesystem UUID.
- Docker and kernel must both report the exact private read-only payload mapping. Kernel mounts distinguish bind-level read-only from superblock writeability; aliases, descendant/stacked mounts, device grants, privilege drift, missing observations and changed identities refuse. No payload file, password, VPN input or API session is opened. Existing Compose/runtime behavior is unchanged.
- The immutable observation contains no `payload_writes_blocked`, VPN, policy or credential grant. Separate qualified creation/lifecycle and writer fencing must exclude old writable descriptors and other writers. This code creates no view, starts no service and enables no executable path.
- Synthetic tests retain the real inspector/parser and private installation files, with Docker/proc observations and the raw container-view stat replaced at OS boundaries. Cases cover positive inspection, writable mappings, malformed/aliased/stacked mounts, kernel privileges, device grants, PID/start and namespace drift, storage changes and collection expiry. No real bind mount or container is qualified by these fixtures; tests/typechecks/builds remain unrun.
- Static inspection identified a raw-device bypass of read-only bind mounts. Both roles now reject device mappings/requests/cgroup grants, with six specific regression fixtures. Final static verification found no remaining concrete findings in that scope. Ruff/format and whitespace checks passed; intact commit hooks check staged formatting/lint and secrets.

## Network comparison checkpoint — 2026-12-09

- Added inactive `RegistrationNetworkInspector.observe_locked` and a fixed public read-only helper. Two framed observations compare the exact public WireGuard identity/peer/endpoint, full IPv4 allowed IPs, firewall mark, recent handshake, both pinned backends, complete iptables-exported policies, routing tables/rules, disabled IPv6 and local DNS to a mandatory independent profile.
- Rules keep their order and exact text, including quoted whitespace. Only generated save comments and chain counters are ignored; routing whitespace normalization is separate. Profile identity, view/process identity, freshness and the handshake age are checked again before publication. View observations now also carry gateway PID/start ticks to detect a restart between observations.
- The profile is trusted input with explicit semantic/native nftables/fault qualification still required. No runtime capture creates or replaces it. The result grants no standalone `vpnReady`, payload write barrier or activation. Actual profile acquisition and old-writer fencing remain unfinished; no real runtime, VPN, credentials, source or Pi was contacted.
- Synthetic cases cover matching, backend/peer/route/DNS/IPv6/policy mismatches, rule order and quoted whitespace, malformed/oversized frames, publication-time handshake expiry, identity/profile drift and timeout. Helper integration cases are written with an isolated PATH containing disposable fake tools only. They are not executed now; tests/typechecks/builds remain deferred to consolidated validation.
- Static production and test inspection found no concrete remaining findings in this scope. Ruff lint/format, ShellCheck and whitespace checks passed. The Python component inventory and full-gate ShellCheck list include the new files; intact commit hooks retain staged formatting/lint and secret checks.

## Tracked writer retirement checkpoint — 2026-12-09

- Added inactive `WriterRetirement`: persist a never-started, confined read-only client and an independently provisioned persistent cgroup v2 parent; commit fencing intent before exact-ID stop; require stable boot/device/inode, stopped Docker/no exec IDs and repeated recursive empty observations before fenced. Restart discovery uses stored anchors, never live adoption. Unknown stops can be retried only against the same immutable client with fresh permission.
- The writer table is included only when a new private dispatch journal is initialized. Existing journals lacking it refuse writer operations; there is no automatic migration or reset. The original pending dispatch is untouched even after positive writer exit. No media/provider state, filesystem writeback, unrelated-writer exit or storage release is inferred.
- The shared pure profile validator now handles created/running/stopped phases. The private bounded database opener is shared by the two actual journal consumers. Legacy start/status refuse tracked history before preflight and cleanup, including dangling history links; emergency legacy stop remains available without claiming retirement proof.
- Synthetic tests use actual SQLite/files and shared profile validation, with only Docker/kernel metadata/time substituted. They cover durable intent before IO, process descendants after stopped Docker, uncertain stop before/after effect and same-ID retry, changed/missing parents and boot, pending execs, history compare-and-set races, permission withdrawal after pre-stop inspection, separate pending-dispatch and other-writer guards, old schema refusal and legacy entry-point guards. All tests/typechecks/builds remain unrun.
- Static inspection identified a test that named the other-writer guard while exercising pending-dispatch refusal. It was renamed and two otherwise-admissible, dispatch-free different-client cases isolate the missing guard. Final static verification found no remaining findings in the reviewed scope. Ruff/format and whitespace checks passed; intact commit hooks retain staged checks and secret scanning.
- Persistent-parent provisioning, qualified launcher/lifetime, driver-specific parent retention and kernel behavior remain prerequisites. This work performed no actual Docker stop, cgroup mutation, VPN operation, privileged storage experiment, source call or deployment.

### Persistent parent construction

The inactive adapter needs positive exit evidence that remains observable after Docker stops
its child scope. Scores are construction estimates; host/driver compatibility is unqualified.
This matrix does not authorize provisioning or activation.

| Criterion | Weight | A: persistent dedicated parent | B: Docker-managed leaf | C: PID/process-list absence |
|---|---:|---|---|---|
| Positive subtree exit | 35 | 5 — recursive kernel populated field | 4 — same field while leaf exists | 0 — no positive subtree proof; excluded |
| Observation survives stop | 25 | 5 — parent retained by qualified lifecycle | 1 — leaf may disappear during cleanup | 0 — PID reuse/absence is ambiguous |
| Construction effort | 15 | 3 — birth history and parent contract | 4 — existing leaf lookup | 5 — short lookup |
| Current profile fit | 15 | 2 — separate operator provisioning required | 5 — existing Docker scope | 5 — no profile change |
| Durable traceability | 10 | 5 — exact boot/device/inode/client anchor | 3 — anchor still needed | 1 — PID is not incarnation identity |
| Total /500 | 100 | **425** | 330 | 160 — excluded |

A is used for inactive construction. Sensitivity with exit 30, retention 25, effort 10,
profile fit 30 and traceability 5 gives A 390, B 350 and C 205 (excluded). B is a design
fallback only if a separately qualified lifecycle retains its leaf through acknowledgement;
it is not a missing-parent fallback. Provisioning/driver selection and actual activation
still require a concrete operator plan and qualification.

## Tracked launch checkpoint — 2026-12-09

- Extended the internal writer component to `WriterLifecycle`, adding the [tracked launch protocol](../specs/on-demand-retrieval.md#tracked-registration-launch). Preflight checks actual private runtime files, generated authentication/discovery settings and saved-queue emptiness under a separate mandatory start permit. Fresh network/view/process evidence is required before publishing running state. The normal executable and operator provisioning remain unwired.
- New private writer history separates launch intent from genuine foreground settlement and pins the running PID/start ticks. Lost start responses cannot replay or become exit proof from stopped/empty snapshots; failure withdrawal preserves uncertainty. Known-settled recovery is observation-only. Existing writer history is not migrated or reset automatically.
- Added component cases using the real lifecycle, network/view inspectors, native settings verifier and private SQLite/files, substituting only Docker/kernel/time boundaries. Cases cover positive launch, replay suppression, saved state/settings/credential rejection, unknown and late start, settled recovery, cancellation, withdrawal failure, process replacement and permission loss. All tests/typechecks/builds remain unrun by owner instruction.
- Static inspection identified a final-publication handshake-age gap. Shared freshness validation now runs after the running commit; separate regressions cross the age boundary during the final permit and the actual SQLite commit, using a trace callback without replacing SQLite. Process exit during the final permit is also rechecked before publication. Final static verification identified no remaining findings in the reviewed scope.
- Ruff/format and whitespace checks passed. The staged hook retains formatting/lint and secret checks. No real start/stop, VPN input, source, privileged storage or Pi operation ran; no push, pull request, merge or deployment occurred.


## Uncertain object retirement checkpoint — 2026-12-09

- Added inactive `WriterLifecycle.retire_object` and a bounded positive-evidence parser. Birth history now retains daemon identity and the immutable client image. A separate mandatory removal permit must qualify the exact local daemon/version and removal/start exclusion semantics. No default permit or executable activation is supplied.
- The private journal commits original removal intent and daemon scope before exact-ID stop/removal. Removal uses no force or volume deletion. Genuine foreground success or an exact matching destroy event after that intent is required, followed by repeated fresh empty-parent and unchanged daemon/boot/parent evidence. Missing objects and empty event queries never suffice. Explicit retry retains the original ID and intent; retired reobservation uses durable evidence without inspect, mutation or event lookup.
- Unknown launch certainty, pending registration history, mounted data/configuration, images and the persistent parent remain intact. This protocol supplies no provider/application reconciliation, physical writeback or cache-release grant. Existing journal formats refuse instead of migrating or resetting automatically.
- Added synthetic parser and composed lifecycle cases for positive completion, lost replies before/after effect, same-ID retry, absence without evidence, late start, exact ownership/time bounds, changed daemon/boot/parent, live descendants, separate permission, birth-image retention and stored-evidence corruption. Actual SQLite/files and production lifecycle/parsers are retained; only Docker/kernel/time boundaries are substituted. Tests/typechecks/builds remain unrun by owner instruction.
- Static inspection found a timestamp-boundary fixture whose inconsistent seconds/nanoseconds could mask a missing lower-bound check. Both affected cases now keep those fields consistent. A misplaced descendant-drain recovery assertion was moved to its intended case. Final static verification found no remaining concrete findings in the reviewed scope. Ruff lint/format and whitespace checks passed; intact commit hooks retain staged checks and secret scanning.
- Consolidated validation includes the new modules/tests through the retrieval recipe and Python source inventory. Actual daemon context/version semantics, persistent parent lifetime and physical storage qualification remain pending. No real Docker, VPN, source, privileged storage or Pi operation ran; no push, pull request, merge or deployment occurred.


## Application retirement reconciliation design — 2026-12-09

Continue the authorized local implementation by reconciling an uncertain registration only from
fresh independent provider/dispatcher finality. The application preserves the immutable plan,
serializes recovery with registration and resets local availability after positive retirement.
The provider implementation remains pending; this tranche adds no runtime activation.

Scores below estimate construction fit, using the existing single-flight controller and
immediate transactional preparation retirement. A extends that controller; B adds a separate
recovery controller; C deletes/recreates uncertain application rows from an absent lookup.

| Criterion | Weight | A: existing controller | B: separate controller | C: reset from absence |
|---|---:|---|---|---|
| Positive finality | 35 | 5 — explicit independent proof | 5 — same required proof | 0 — absence cannot exclude late IO; excluded |
| Registration serialization | 25 | 5 — existing occupied channel | 2 — cross-controller lock required | 0 — late acceptance can race reset; excluded |
| Durable binding/history | 20 | 5 — existing immutable plan and CAS | 5 — same repository required | 0 — removes original binding; excluded |
| Construction effort | 10 | 4 — one operation and repository transition | 2 — duplicate cancellation/channel wiring | 5 — short deletion |
| Restart recovery | 10 | 5 — durable retired-state lookup | 5 — same lookup required | 1 — original outcome lost |
| Total /500 | 100 | **490** | 395 | 60 — excluded |

A is used within the already authorized implementation. Sensitivity with serialization 15,
finality 45 and the other weights unchanged gives A 490, B 425 and C 60 (excluded).
The separate provider proof must cover saved-state/configuration non-reuse and permanently
exclude late dispatch, not infer finality from container removal alone. No cache reservation,
accepted generation or storage-release permission follows from this transition.


## Application retirement reconciliation checkpoint — 2026-12-09

- Added inactive `QbittorrentRegistration.reconcileRetirement` in the existing occupied channel. Its mandatory independent local observer supplies exact-plan dispatcher/provider finality covering delayed IO and saved-state non-reuse. Ordinary torrent lookup, container absence and expired demand never substitute for this evidence. Accepted attempts use their separate lifecycle and cannot be retired as unaccepted.
- `RegistrationRepository.retireUnaccepted` compares all selection/client/target/attempt fields and the dispatch timestamp against current durable history, validates a positive observation within five seconds and commits uncertain-only retirement with local-resolution reset in one immediate transaction. Original registration rows remain intact. Durable success lookup permits acknowledgement after a lost application reply without provider IO. A new attempt requires fresh local resolution and current authorized demand.
- Added real SQLite/repository/controller cases for successful retirement without cache allocation, preserved bindings, fresh retry eligibility, durable lookup through another connection, every plan-field mismatch, observation-time boundaries, missing finality, provider absence/failure, concurrent acceptance through a second connection, undispatched reservations, unknown/foreign/accepted refusal, cancellation with occupied-channel retention and transactional rollback on local-resolution reset failure. Only provider observation/time are substituted. Tests/typechecks/builds remain unrun by owner instruction.
- Static production inspection found no concrete findings. Test inspection identified an assertion changing both caller plan and proof, which could conceal missing caller-plan checks. The direct repository assertion now changes only the caller plan while retaining a valid original proof. ESLint, formatting and whitespace checks passed. Actual operator journal/configuration archival and provider-finality composition remain pending. No new runtime route, provider call, Docker operation, storage experiment, Pi operation or deployment is enabled or executed by this tranche.


## Provider finality construction — 2026-12-09

Continue the authorized local implementation with a qualified inactive provider-retirement
composition. Record the private config directory identity at writer birth. After positive
object retirement, durably journal archive intent, atomically rename only that directory to a
client-specific private archive and synchronize its parent. Recover an interrupted rename only
from the exact birth inode at the archive and absence at the original path. Never create a new
config directory, delete files or traverse archived contents. Retain a permanent installation
rotation barrier and retire only the sole unresolved operator dispatch, preserving its binding.

The mandatory independent archive permit must qualify exclusive provisioning, no other
configuration aliases/writers, supported local filesystem semantics and absence of accepted
application/cache owners. These facts cannot be manufactured from path observations. Rotation,
application transport wiring and actual host qualification remain separate work.

Scores are construction estimates. A is atomic no-replace rename on the same filesystem;
B is recursive copy then removal; C is deletion of saved state.

| Criterion | Weight | A: inode-preserving archive | B: recursive copy | C: delete saved state |
|---|---:|---|---|---|
| Interrupted-operation recovery | 40 | 5 — exact inode at one endpoint | 3 — partial copies need a manifest | 0 — partial destruction cannot restore history; excluded |
| Preservation | 25 | 5 — no overwrite or content traversal | 4 — copy fidelity requires qualification | 0 — contents lost; excluded |
| Construction effort | 15 | 4 — one syscall and journal | 2 — recursive walker and rollback | 5 — short deletion |
| Bounded IO | 10 | 5 — fixed path operations | 2 — proportional to tree size | 2 — proportional to tree size |
| Private history retained | 10 | 5 — original directory retained | 5 — separate original/copy lifecycle | 0 — removed |
| Total /500 | 100 | **485** | 320 | 95 — excluded |

A is used within the already authorized implementation. Sensitivity with recovery 30,
preservation 35 and other weights unchanged gives A 485, B 330 and C 95 (excluded).
Linux `RENAME_NOREPLACE` refuses an existing target rather than overwriting it
([rename manual](https://man7.org/linux/man-pages/man2/rename.2.html)); parent-directory
synchronization is separate from file synchronization
([fsync manual](https://man7.org/linux/man-pages/man2/fsync.2.html)). Actual filesystem and
power-loss durability still require qualification; no storage or runtime operation is run now.


## Preserved provider retirement checkpoint — 2026-12-09

- Added inactive `RegistrationRetirement` with mandatory independent retirement/archive policy and same-root `WriterLifecycle` composition. The archive permit must independently qualify aliases/writers, exclusive provisioning, storage semantics and absence of accepted application/cache owners. Local path observations never manufacture those facts. The normal executable and application transport remain unwired.
- Writer birth now pins the original config directory device/inode; changed directories cannot launch. The provider requires the sole unresolved exact operator dispatch, no other nonretired dispatch and no other active writer. It journals archive intent, preserves the config directory with atomic no-replace same-root rename and parent fsync, then atomically commits operator retirement and provider completion. Interrupted archives require the exact birth inode at the archive, absent source and successful repeat sync. Archived contents and payload files are not traversed or deleted.
- Fresh writer/daemon/parent observations run after the final commit, before publishing a receipt. A permanent rotation barrier blocks every new writer preparation, including independently authorized different clients. Retired-client history blocks dispatch/receipt reuse, and the installation barrier also refuses dispatch to independently authorized new client IDs. No fresh configuration, history reset or old-schema migration is introduced. Physical writeback, cache release, qualified configuration rotation and application transport mapping remain pending.
- Added real private-file/SQLite/lifecycle cases for preserved inode/content, no-overwrite races, ambiguous/missing/replaced/symlink endpoints, lost archive replies, repeated directory-sync failure, final transaction rollback, changed history, other active registrations/writers, archive permission loss, descendants after commit, durable reobservation and changed birth config before launch. Only OS/daemon/kernel/time/policy boundaries are substituted. Tests/typechecks/builds remain unrun by owner instruction.
- Static production inspection found no concrete findings. Test inspection requested explicit directory-sync failure recovery; the case now preserves uncertainty through repeated sync failure, verifies the birth inode/archive contents and completes only after restored sync. Self-verification also corrected a new-client barrier fixture to independently grant that client's permission, ensuring it exercises the history guard. The separate final inspection could not complete because of a tool usage limit; these last additions received local static self-inspection only. Ruff/format and whitespace checks passed; intact staged hooks retain formatting/lint and secret checks.
- Component recipes and the Python source inventory include both new modules and tests. No real Docker, VPN, provider, storage experiment or Pi operation ran. No push, pull request, merge or deployment occurred.


## Staging candidate integration plan — 2026-12-09

Owner instruction: continue through a worthwhile staging candidate, keeping real runtime/storage
operations operator-owned and deferring execution checks until consolidated validation. Candidate
means a connected acquisition-to-verified-playback journey, not isolated protocol readiness.
Continue with the private retirement packet contract, bounded admitted metainfo acquisition,
qualified configuration rotation, actual source/cache/control composition and runtime wiring.
Then execute consolidated local validation, prepare exact ARM64/operator qualification and
staging commands and request only missing concrete operator actions. Existing staging stays intact.

For the private retirement contract, A uses a bounded canonical versioned packet; B passes
unvalidated provider JSON; C shares an application/operator database directly. Scores estimate
construction fit within the existing separate private journals.

| Criterion | Weight | A: strict private packet | B: provider JSON | C: shared database |
|---|---:|---|---|---|
| Exact original binding | 35 | 5 — reconstruct every immutable field | 1 — response shape can drift | 5 — direct row association |
| Boundary separation | 25 | 5 — original journals stay separate | 2 — remote hints can become proofs | 1 — app gains operator-state access |
| Bounded parsing | 20 | 5 — byte cap and canonical exact schema | 1 — unknown fields and duplicates | 4 — bounded queries required |
| Implementation effort | 10 | 4 — codec and local reader seam | 5 — one JSON decode | 1 — lifetime/locking rework |
| Interruption recovery | 10 | 5 — existing durable receipt lookup | 2 — uncertain contract | 3 — cross-service transaction policy |
| Total /500 | 100 | **490** | 175 | 320 |

A is used within the authorized implementation. Sensitivity with binding 25, separation 35
and remaining weights unchanged gives A 490, B 185 and C 280. Private reader authentication,
process framing and real operator proof qualification remain mandatory; a valid packet alone
never authenticates its source.


## Private retirement contract checkpoint — 2026-12-09

- Added bounded canonical versioned retirement encoding to the actual provider receipt and a TypeScript decoder/adapter for a separately qualified private reader. Every original plan field and dispatch timestamp is reconstructed and compared. The codec rejects ambiguous JSON, unsupported versions, malformed UTF-8, unknown fields, oversized bytes and stale observations. No packet syntax authenticates its source; endpoint/process framing and authentication remain required.
- Both languages consume one exact Unicode byte fixture. Additional cases cover context/writer mismatch, every plan field, freshness boundaries, duplicate/extra fields, alternate numeric representations, unsupported kinds/versions, undispatched/accepted refusal, plan capture across caller mutation and cancellation. The composed provider also encodes its actual receipt. Tests/typechecks/builds remain unrun by owner instruction.
- Static inspection found a combined mutation/cancellation test that could pass by freezing the caller object and throwing before cancellation. It is split into successful uncancelled capture verification and a separate late-reply cancellation case. Formatting/lint and staged checks apply to this checkpoint. The candidate goal remains active; next work is bounded VPN-only metainfo acquisition and actual first-generation source/cache composition. Qualified host actions remain operator-owned.


## First-candidate scope and metainfo transport design — 2026-12-09

The first connected staging candidate uses the existing MP4/H.264/AAC progressive profile and
a fresh isolated installation. Existing abandoned-client recovery stays fail-closed and operator-
owned; automatic rotation and wider formats are later work, not prerequisites for a first clean
happy-path rehearsal. No requirement or production guarantee is waived by this candidate scope.

A is this constrained connected candidate; B completes all automatic recovery/formats first;
C is a playback-only fixture without actual acquisition. Scores estimate construction readiness.

| Criterion | Weight | A | B | C |
|---|---:|---|---|---|
| Actual acquisition-to-playback | 40 | 5 — complete supported path | 5 — same path plus extensions | 0 — acquisition absent; excluded |
| Implementation effort | 25 | 4 — existing profile and clean start | 1 — all recovery and wider formats | 5 — existing playback fixture |
| Controlled failure | 15 | 5 — uncertainty blocks and requires operator | 4 — larger recovery surface | 5 — no acquisition mutations |
| Validation surface | 10 | 4 — one codec/profile | 2 — all transitions and profiles | 5 — playback only |
| Feature breadth | 10 | 3 — initial supported profile | 5 — full scope | 1 — fixture only |
| Total /500 | 100 | **445** | 355 | 260 — excluded |

Sensitivity with effort 15, actual journey 50 and others unchanged gives A 455, B 395 and C 210
(excluded). A keeps physical storage/VPN/namespace and media-evidence qualification mandatory.

Metainfo is fetched only through a fixed confined client's already qualified VPN namespace,
not the server host or a Prowlarr download-client action. A mandatory independent permit binds
the exact source/reference/size and HTTPS destination to a public IPv4 pin and fresh native
network/endpoint policy. Curl uses stdin config, TLS verification, a fixed tun0 interface,
no proxy, no redirect, no host resolver fallback and bounded stdout/time. Typed network/view
observations bracket the fetch; changed identities/profile or expired grants discard bytes.
The result remains unadmitted until the existing bencode/hash/layout/tracker admission succeeds.
The [curl manual](https://curl.se/docs/manpage.html) documents destination pinning with resolve,
proxy exclusion and transfer limits; actual image/tool/namespace semantics require qualification.


## Bounded VPN metainfo fetch checkpoint — 2026-12-09

- Added inactive `MetainfoFetcher`: one fixed-client HTTPS GET inside its qualified VPN namespace, stdin-only exact URL/public IPv4 pin, no proxy/redirect/host resolver fallback, tun0 bind and explicit positive metadata-rate limit. The separate mandatory permit must qualify exact source/destination, current native endpoint/routing/exec/TLS policy and aggregate bandwidth. Network exported-state matching is only one input. No default permits or executable activation were added.
- Actual stdout is bounded separately from HTTP claims. Strict response parsing rejects wrong status/content type, compression, ambiguous headers/lengths and oversized bodies. Two real typed network/view observations bracket the fetch under the lifecycle lock; identity/profile changes, grant/handshake expiry and policy withdrawal discard bytes. The immutable result remains unadmitted until the existing bencode/hash/layout/tracker admission succeeds. No registration or cache mutation is performed by this API.
- Added cases retaining actual launch/view/network validation, substituting only Docker/kernel/time/policy and raw fetch IO. They cover command construction and private URL placement, URL/numeric-host and public-pin bounds, missing permit, post-fetch expiry/process/profile/time/policy drift, response ambiguity/budgets, failed IO without fallback and literal glob syntax. Tests/typechecks/builds remain unrun by owner instruction.
- Static inspection found curl URL globbing could turn one approved literal path into several requests. `--globoff` now follows `--disable`; a brace/bracket regression verifies literal stdin URL and sole exchange. Final static verification found no remaining findings in that fix. Ruff/format and whitespace checks passed; intact staged checks and secret scanning remain enabled. Source locator, private IPC and actual first-generation source/cache composition still prevent claiming a connected staging candidate.


## Source preparation composition checkpoint — 2026-12-09

- Added `MovieSourcePreparation` joining actual fresh server-side search candidates, movie-target identity, private metainfo reading and the existing stopped-registration controller. New work requires fresh missing-file resolution and authorized demand. The original attempt is discovered and reconciled before any new source IO. One deterministic valid candidate is selected by seed count, reference and indexer ID; only captured scalar fields reach the reader.
- The private reader receives a current-fetch predicate covering target, source freshness/identity, demand and client resource availability. A local lifetime flag now revokes that predicate in finally on success, missing/oversized/malformed bytes and rejection. Post-read coordinator revalidation is separate. Real metainfo admission still precedes durable registration. No cache reservation, running transfer or playback permission is created by this service.
- `canPrepareSource` blocks new metadata IO while the private registration channel is occupied/stopped or its client has a durable unresolved dispatch. A fresh controller after restart obeys the same barrier. The source operation retains its slot through cancelled private IO; drain treats a settled cancelled rejection as drained and then drains the owned registration channel.
- Integration cases retain real SQLite/search/target/registration repositories and registration controller, replacing private metainfo and stopped HTTP boundaries. They cover successful admitted registration without cache allocation, replay-free old attempts, target/demand/freshness rejection, bounded/malformed metadata, predicate withdrawal on all reader outcomes, concurrent reservations, cancellation, ranking/ties/invalid scalars and another target's unresolved dispatch across a fresh controller. Tests/typechecks/builds remain deferred to consolidated candidate validation.
- Static inspection found a retained fetch callback could remain true after failed metadata IO. The lifetime flag and failure-path regressions close that gap; ranking cases were also added. Final static verification found no remaining concrete findings in those changes. Formatting/lint/whitespace and intact staged secret checks apply. The actual private IPC endpoint, cache/download-view transition, source engine, executable wiring and operator storage/VPN qualification remain pending; the candidate goal stays active.


## Stopped generation relocation checkpoint — 2026-12-11

- Added inactive `StoppedRelocationController` and a fixed exact-hash setLocation wire operation. The controller requires a completed original registration dispatch, current read-only authority, an independently accepted/pinned/quota-qualified generation and its exact private empty payload/directory identities. It qualifies before opening the recoverable operator journal. No default permits, writable view, payload access or start grant are introduced.
- A separate relocation table commits intent before the sole one-shot POST. Only genuine foreground settlement plus fresh exact generation path, original attempt tag, unchanged layout and zero-progress readback complete it. Unknown before/after-effect outcomes never replay or become complete from a matching path; pending relocation blocks new dispatch and writer creation. Existing complete relocation is reobserved without another POST. Old operator history is preserved and fails closed without automatic schema migration.
- Shared strict stopped readback now supports a separately authorized generation directory. Only after known foreground settlement may at most five observations tolerate the original attempt directory and moving/checking states as pending. Nonzero progress refuses, and only the exact stopped generation yields proof. Completed lookup stays strict. Final publication repeats the observation after commit.
- Added real private-file/SQLite/wire/parser cases for positive relocation, lookup without replay, unknown before/after effect, denial before journal access, original/destination/progress/policy/ownership rejection, generation collisions, post-move changes, used and unused permit revocation, short moving-state settlement and persistent moving-state exhaustion. Docker/client IO and independent policy remain boundary substitutes; no actual quota, generation pin or writable-view qualification is claimed.
- Static inspection requested qualification before journal recovery and focused negative settlement/unused-permit cases. All were added; final static verification found no remaining concrete findings in those fixes. Ruff lint/format and whitespace checks passed. Tests/typechecks/builds remain unrun by owner instruction and are included in consolidated candidate recipes. The actual private transport, owned-cache/download-view lifetime transition, source engine, executable wiring and operator storage/VPN qualification still prevent a connected staging-candidate claim.

## Native quota writer design — 2026-12-11

The selected project-tree quota needs an inherited restriction on the actual native client;
the existing Python-only qualification guard cannot attest that client. Add a fixed-init
supplemental seccomp guard to a separately built derivative client image, without activating
it or changing any reviewed runtime pins. A reuses the already pinned Go toolchain and x/sys
module; B introduces a C/libseccomp build/runtime dependency; C maintains a replacement Docker
default seccomp profile. Scores estimate implementation fit, not qualification evidence.

| Criterion | Weight | A: static Go guard | B: C/libseccomp guard | C: replacement profile |
|---|---:|---|---|---|
| Retain existing sandbox | 30 | 5 — stack a supplemental filter | 5 — stack a supplemental filter | 2 — maintain the complete default policy |
| Native client inheritance | 30 | 5 — install before fixed init | 5 — install before fixed init | 5 — installed by runtime |
| Existing build integration | 25 | 4 — reuse pinned builder and module | 2 — new compiler and library pins | 3 — runtime-version profile coupling |
| Small auditable surface | 15 | 4 — bounded native BPF program | 4 — library ABI plus small program | 2 — full syscall allowlist drift |
| Total /500 | 100 | **460** | 410 | 315 |

Sensitivity moving ten points from build integration to inheritance gives A 470, B 440,
C 335. A is the implementation recommendation within the approved scope. Further analysis
remains available to the owner. The guard refuses root, extra arguments, unsupported ABI,
missing inherited sandbox and any thread-sync failure. Only the fixed /init can follow it.
It denies project-tag-changing ioctls, file_setattr, quota-control and io_uring calls; foreign
architectures and x32 terminate. Normal payload IO remains subject to all pre-existing filters.

The [seccomp manual](https://man7.org/linux/man-pages/man2/seccomp.2.html) defines filter
inheritance and all-thread synchronization, including positive thread-ID failure returns.
The implementation must treat every nonzero return as failure. The
[sequence diagram](../diagrams/on-demand-retrieval/02-sequence-client-quota-guard.md) records
the startup boundary. Unit tests interpret filter instructions without installing a filter;
real runtime inheritance, client compatibility and physical quota escape experiments remain
separate operator qualification. Docker exec is outside descendant inheritance and must never
be granted writer authority merely because the container's initial process was guarded.

## Native quota writer checkpoint — 2026-12-11

- Added a standalone static Go guard and separately named derivative client images for AMD64 and ARM64. The guard checks non-root native startup, inherited no-new-privileges and existing filter mode before installing its supplemental native-only filter on all threads. It executes only fixed /init; arbitrary arguments, unsupported architectures, installation errno and positive unsynchronized-thread returns refuse startup. Project-tag mutation, quota-control and io_uring calls deny; foreign architectures/x32 terminate. Existing Docker restrictions are retained.
- Added instruction-interpreter tests for both ABI tables, decorated ioctl requests, allowed ordinary IO, getter preservation, foreign architecture/x32 refusal, startup ordering, prerequisite failures, filter pointer/size and exact-zero installation, and fixed-init exec failure. Only OS effects are replaced; the tests install no filters and start no client. The thin live syscall/main paths require separate runtime qualification.
- Added pinned offline test/vet/format build stage with an 80% coverage floor, separate build/export recipes, Dockerfile lint inventory and consolidated local gate inclusion. A runner regression asserts that failure of the guard checks prevents attestation. Reviewed image pins/Compose are unchanged; their current /init entrypoint must not be used to activate the derivative image.
- Gofmt 1.27.4 formatting, Hadolint 2.15.1 and whitespace checks passed. Only the formatter was extracted from a temporary official toolchain archive after SHA-256 verification; no shared tool installation was changed. Go tests/vet/coverage, Python regression, image builds/scans and runtime qualification remain unrun by owner instruction and are part of consolidated validation. This is not a staging candidate: writable-view transition, private transport/source engine, executable wiring and real storage/VPN qualification remain pending. Continue the connected download/playback path; no staging service was changed.

## Scheduler source-engine design — 2026-12-11

Compose the actual existing source preparation, cache and exact qBittorrent control. A composes
them; B rewrites their behavior inside the scheduler; C maintains a separate transfer ledger.

| Criterion | Weight | A | B | C |
|---|---:|---|---|---|
| Preserve acceptance and verified-read contracts | 40 | 5 — use existing owners | 3 — duplicate guards | 3 — synchronize ledgers |
| Durable identity and interruption behavior | 35 | 5 — original attempt and generation | 3 — new scheduler state | 2 — cross-ledger uncertainty |
| Implementation effort | 25 | 4 — bounded composition | 1 — domain rewrite | 2 — extra persistence |
| Total /500 | 100 | **475** | 250 | 240 |

Sensitivity moving ten points from effort to identity gives A 485, B 270, C 240. A is used
within the approved implementation; further analysis remains available. The
[sequence diagram](../diagrams/on-demand-retrieval/02-sequence-scheduler-source-engine.md)
defines the composition. Missing complete native inventory is an error, never an empty inventory.
Only a current accepted attempt can allocate; physical reservation size is a mandatory measured
boundary, not logical bytes. A held generation pin spans relocation/control/hash IO and is released
only after underlying settlement. Existing incomplete moves are not retried. Rate-before-start
and actual pause readback remain owned by QbittorrentControl. Progress uses actual cache hashing;
without a qualified media startup window it remains conservative until full completion. The
first connected profile supports linear prefetch/early-play/playback; search/favourite and seek
priority are not silently treated as linear download grants.

## Scheduler source-engine checkpoint — 2026-12-11

- Added `MovieRetrievalEngine`, implementing the scheduler's actual engine contract with the existing source-preparation, accepted-registration, cache and exact qBittorrent-control services. A new granted target resolves its original movie ID, prepares one source, allocates a mandatory measured physical reservation, pins the exact generation and requires native relocation/writable-view qualification before rate-before-start. Existing generations never replay source registration or incomplete relocation. Exact client, acceptance, file birth identities and current cache epoch are rechecked.
- Complete native inventory is mandatory before and after bounded serial work; uncertainty throws rather than acknowledging an empty/stopped inventory. Progress comes from actual cache refresh/hash verification. Missing qualified startup-window evidence keeps buffer readiness conservative until full completion. Unsupported search/favourite/seek-priority controls do not become linear download grants, and existing transfers require actual pause confirmation. Real private inventory/writable-view implementations and executable activation remain pending.
- Added operation pins that retain allocation through IO/cancellation without recording playback. Playback pins retain their existing timestamp behavior. The engine preserves the durable favourite mark. Pins stay held until underlying relocation/control/hash work settles; cancellation alone never releases them or the occupied engine slot.
- Added integration cases retaining the actual scheduler, movie/source/registration repositories, metainfo admission, registration controller, cache/files/hashes and rate/start/stop controller. Doubles cover private native/metainfo HTTP, independently qualified inventory/relocation/physical/media boundaries only. Cases include request-to-start/close-to-stop, telemetry versus partial/corrupt/full bytes, unchanged playback age during polling, real playback pin history, incomplete inventory, cross-client refusal, cancelled pending relocation, retry after incomplete relocation, uncertain rate writes without replay, missing media-window evidence, VPN withdrawal, unsupported goals, whole-batch validation and undersized physical reservation. No real source, VPN, Docker or privileged storage action was performed.
- Prettier, ESLint and whitespace checks passed; intact staged static checks apply. Tests/typechecks/builds remain unrun by owner instruction and are discovered by the existing consolidated server suite. The live issue #313 was reread and remains open. Next: implement and qualify the private native writable-view/control transport and actual media/caption inspection, connect executable options, then execute consolidated validation and prepare the concrete operator/ARM64 staging candidate. The current staging remains unchanged and is not claimed to support acquisition.

## Native control transport design — 2026-12-11

The TypeScript control coordinator already confirms pause/rate/start observations, but its
in-memory uncertainty latch cannot fence a delayed native writer across process restarts.
The native boundary must journal intent before each exact-hash POST, preserve unknown effects
and require genuine foreground settlement plus fresh exact readback. A extends the existing
private journal; B relies on the in-memory latch alone; C lets the web server use Docker directly.

| Criterion | Weight | A | B | C |
|---|---:|---|---|---|
| Durable uncertainty fence | 45 | 5 — commit before IO | 0 — lost on restart | 1 — no provider receipt history |
| Existing ownership boundary | 35 | 5 — exact private binding and generation | 4 — existing coordinator | 0 — Docker access in application |
| Implementation effort | 20 | 4 — reuse lock, wire and journal | 5 — no native work | 3 — new privilege boundary |
| Total /500 | 100 | **480** | 240 | 105 |

Sensitivity moving ten points from effort to uncertainty gives A 490, B 190, C 85. A is used
within the approved scope; further analysis remains available. The native provider accepts only
stop/start/set-rate against an original completed dispatch and exact completed relocation.
It requires independently qualified accepted-source/pin/quota/guarded-view/writer authority,
bounded complete inventory and fresh credentials. A grant is revoked after every write outcome.
Pending control prevents later dispatch, relocation and writer launch; no matching lookup clears
unknown write finality. Read-only observations remain available for diagnosis without completing
a pending write. No listener or runtime activation is authorized by this component alone.

## Native control transport checkpoint — 2026-12-11

- Added `NativeTransferController` over the real private session, existing lifecycle lock and bounded operator SQLite journal. Exact completed original dispatch/relocation, fresh independent writable-view/source/pin/quota/guard/writer authority and complete bounded job inventory are required. The controller normalizes exact generation/layout snapshots, supports observed running/progress/failed states and keeps the original stopped-registration path strict and empty.
- Every fixed stop/start/positive-rate command commits a unique request intent before its one-shot permit and sole exact-hash POST. Only a genuine in-process foreground receipt plus bounded desired-state readback completes it. Completed request lookup is read-only; any uncertain command blocks new commands, dispatch, relocation and writer birth across fresh controller instances. Read-only diagnosis never clears uncertainty. History is capped at 1024 requests within the existing database budget; old journals are preserved and fail closed without implicit migration.
- A zero current rate grant withdraws starts/rate changes while retaining ownership-qualified observation and stop. Missing VPN/rate policy likewise blocks new starts and still permits confirmed cleanup. Command permits are revoked on every outcome; attempted, denied or reused permits cannot produce a valid foreground completion. Wire success bodies are checked exactly and credentials stay in stdin.
- Added real file/SQLite/dispatch/relocation/session/parser integration cases with native policy and HTTP boundaries doubled. Coverage cases include positive rate/start/stop, progress telemetry without byte-access claims, completed lookup without replay, unknown before/after effects across restart, bounded unsettled readback, policy withdrawal, unsupported/malformed paths/layout/progress/inventory, false/unused/reused permits, exact request rebinding refusal, pending-command barriers and unchanged stopped-registration strictness. The writer-birth barrier uses the actual existing validated profile fixture and checks the specific history refusal before any Docker/kernel command.
- The [qBittorrent 5.3.0 API source](https://raw.githubusercontent.com/qbittorrent/qBittorrent/release-5.3.0/src/webui/api/torrentscontroller.cpp) and [torrent implementation](https://raw.githubusercontent.com/qbittorrent/qBittorrent/release-5.3.0/src/base/bittorrent/torrentimpl.cpp) were inspected read-only: API acknowledgement is distinct from the asynchronously observed transfer state. This source inspection does not qualify the pinned image or read-only relocation behavior.
- Ruff lint/format and whitespace checks passed. The module/test are included in the existing consolidated Ruff/mypy/pytest/coverage recipes. Tests/typechecks/builds remain unrun by owner instruction; staged hooks remain intact. Private IPC, actual writable-view/authority construction, media/caption inspection and executable wiring are still pending. No real Docker/client/VPN/Pi operation, source acquisition or staging change was performed. Continue those pending runtime connections toward the candidate; this checkpoint is not a staging-ready claim.

## Verified media-probe design — 2026-12-11

Probe a bounded private copy of the exact generation's freshly hash-verified prefix through
pipe-only MP4 input. A uses that prefix; B waits for the full verified file; C opens the sparse
path directly. No option changes the required verified-read contract.

| Criterion | Weight | A | B | C |
|---|---:|---|---|---|
| Verified-byte confinement, required | 45 | 5 — rehash before copying | 5 — rehash full file | 0 — missing bytes exposed; excluded |
| Progressive metadata readiness | 35 | 5 — front metadata before completion | 0 — requires completion | 3 — may parse sparse bytes; excluded |
| Bounded existing-process integration | 20 | 4 — bounded pipe with existing probe mapper | 4 — full verified feeder | 5 — existing path prober; excluded |
| Total /500 | 100 | **480** | 305 | 205 — excluded |

Sensitivity moving ten points from progressive readiness to confinement gives A 480, B 355,
C 175 (excluded). A is used within the approved first MP4 profile; further analysis remains
available. One operation retains its pin and slot until descriptor and child close, including
after cancellation. Capture at most 8 MiB plus one bounded hashing piece, stop at the first
missing/corrupt piece, and never pass bytes beyond the prefix budget to the decoder. A complete
front moov must be structurally present after a supported ftyp and before mdat; no substring
search or prefix-length-as-EOF assumption is allowed. FFprobe uses fixed pipe input, no shell,
30-second SIGKILL timeout and bounded stdout/stderr. Probe output supplies metadata only; it
does not attest encryption absence, complete captions, playback readiness or version conformity.

## Verified media-probe checkpoint — 2026-12-11

- Added `VerifiedGenerationProber` over the actual owned cache/files and existing piece-hash reader. It captures the exact movie/generation/layout, holds an operation pin and descriptor, copies at most 8 MiB of contiguous freshly verified bytes and stops at the first missing/corrupt piece. Complete front metadata framing is required; size-zero boxes cannot treat a truncated prefix as EOF, and 64-bit sizes/top-level box count are bounded. Source, birth identities and cache epoch are rechecked before publication.
- Added `createVerifiedFfprobe` using the existing library metadata mapper with validated bounded output fields. Its actual process receives a private copy through stdin, fixed pipe-only MP4 arguments, no shell, a 30-second SIGKILL timeout and 4 MiB stdout/stderr bounds. It waits for actual child close after rejection/cancellation and checks cancellation/input failure again after drain. An uncertain pin release fences future probes. No plaintext/encryption, complete-caption or playback-conformity proof is invented from metadata.
- Added process-boundary cases for stdin isolation, fixed arguments/budgets, delayed close, cancellation during drain, malformed/oversized output, missing input, early metadata EPIPE versus real input failure, and box-framing edge cases. Integration cases retain actual SQLite/cache/owned descriptors/piece hashing and verify partial/corrupt prefixes, refusal to stitch across an unverified middle piece, wrong source/layout, cancellation pin lifetime, epoch withdrawal and failed-release fencing. A separate opt-in real FFmpeg/FFprobe synthetic-MP4 case is included in the existing FFMPEG_IT=1 consolidated suite; it has not been run.
- Static inspection found cancellation could arrive while process close was still pending after JSON decode; publication now checks again after actual drain, with a focused regression. Prettier, ESLint and whitespace checks passed; intact staged checks apply. Tests/typechecks/builds/FFmpeg remain unrun by owner instruction. [Node 22 process documentation](https://nodejs.org/docs/latest-v22.x/api/child_process.html) was consulted for the promisified child handle, stdin and close lifecycle; exact runtime validation remains in the final gate.
- Branch remains dedicated to #313; no push, merge, runtime/client operation or staging deployment. Next: actual guarded writable-view transition/private IPC, caption/encryption evidence and executable composition, followed by consolidated validation and concrete operator/ARM64 qualification. The metadata component is not a staging-candidate claim.

## Writable mount primitive design — 2026-12-11

The accepted generation still needs a real kernel transition before payload writes. A changes
only MOUNT_ATTR_RDONLY on an independently captured /data descriptor; B uses legacy bind remount
flags; C recreates a writable client and adopts saved state. All options require operator-qualified
authority; this design does not authorize running a privileged operation.

| Criterion | Weight | A: descriptor mount_setattr | B: legacy remount | C: replace client |
|---|---:|---|---|---|
| Exact mount identity | 35 | 5 — held FD and mount ID | 3 — resolve a path again | 2 — new process and mount identity |
| Preserve unrelated restrictions | 30 | 5 — clear only readonly | 3 — reconstruct all flags | 3 — requalify a new view |
| Existing lifetime/registration fit | 20 | 5 — retain immutable client | 5 — retain immutable client | 1 — saved-state adoption policy |
| Implementation/qualification effort | 15 | 4 — fixed helper and kernel prerequisite | 4 — older syscall | 1 — new launch and adoption protocol |
| Total /500 | 100 | **485** | 355 | 195 |

Sensitivity moving ten points from preservation to effort gives A 475, B 365, C 175. A is the
implementation recommendation within the approved scope; further analysis remains available.
The [Linux mount_setattr interface](https://man7.org/linux/man-pages/man2/mount_setattr.2.html)
supports descriptor targeting with AT_EMPTY_PATH and independent flag clearing. Unsupported
kernels or denied capabilities fail closed, without a legacy or privileged generic-command fallback.

Build a separate fixed helper inside the inactive derivative client image. It accepts no command
line arguments or arbitrary paths, runs only as an explicitly privileged root exec after future
operator approval and exits on a five-second independent deadline. It opens only fixed /data,
matches namespaces, owner, device/inode and held descriptor mount ID, requires a private ext4/XFS
view without aliases/submounts, verifies existing project inheritance and preserves root readonly
and all unrelated mount options. It neither creates quota nor changes project tags or files.
The [Linux fs attribute ABI](https://raw.githubusercontent.com/torvalds/linux/v7.0/include/uapi/linux/fs.h)
defines the read-only project query used here. Root helper execution is outside the startup guard's
descendant tree; it never becomes a payload writer. Normal client startup stays non-root.

Actual use still requires a write-ahead promotion journal, genuine helper-exit evidence and a
fresh separately typed writable-view observation. Uncertain transitions may not be replayed or
adopted. The physical quota qualification must cover every payload-capable writer: the application
and its media children need the same inherited project-tag guard before a candidate can activate;
the client guard alone is insufficient. Neither current staging nor default application images
are changed by this inactive primitive.

## Writable mount primitive checkpoint — 2026-12-12

- Added the fixed non-setuid `client-view-promote` helper to the separate inactive client artifact. The helper uses a held descriptor, canonical bounded grant, independent five-second exit deadline and expiry checks before effects, immediately before mutation and before its receipt. It verifies project inheritance, UID/mode, namespaces, mount ID and complete topology, clearing only readonly with `mount_setattr`. No generic executable, path, namespace entry, file creation or project-tag mutation is accepted.
- Added synthetic boundary tests for request canonicality/budgets, expiry at each stage, OS failures, identity changes, unsupported topology/aliases/submounts, bounded proc reads and post-transition drift. Existing pinned builder checks include the new package. Actual privileged syscall behavior and cross-process mount visibility remain unqualified; no runtime command has invoked the helper.
- The helper does not replace the required write-ahead promoter, independent typed writable observation or operator qualification. Server descendants, healthchecks and private Docker execs also require project-tag protection before activation. Tests/vet/builds remain deferred to consolidated validation. Current staging, image pins and Compose remain unchanged.

## Payload writer entrypoint design — 2026-12-12

Docker healthchecks/private execs do not descend from container PID 1; startup inheritance alone
cannot cover every writer. A reuses the supplemental guard with fixed build-time roles; B replaces
the daemon's default seccomp profile for the whole container; C guards only the main client.

| Criterion | Weight | A: fixed guarded roles | B: replacement profile | C: startup only |
|---|---:|---|---|---|
| Cover every payload-capable entrypoint, required | 45 | 5 — explicit startup and fresh-exec roles | 5 — container-wide policy | 0 — fresh processes escape; excluded |
| Retain existing sandbox | 30 | 5 — supplemental filter | 2 — version-coupled policy replacement | 5 — unchanged |
| Bounded implementation and qualification | 25 | 4 — same filter, fixed argv | 2 — whole syscall profile | 5 — existing code; excluded |
| Total /500 | 100 | **475** | 335 | 275 — excluded |

Sensitivity moving ten points from preservation to coverage gives A 475, B 365, C 225 (excluded).
A is used within the approved implementation scope; further analysis remains available. Each
role has a fixed executable and argv selected when building the artifact, never by process
arguments or environment. The upload role additionally validates one canonical attempt UUID
before passing it to its image-owned script; no caller-supplied shell source crosses exec.
Unknown roles, extra args and missing inherited sandbox fail before exec. Server init, both
healthchecks and private HTTP/metainfo/upload use separate fixed roles. The default application
target remains unchanged; a separate inactive retrieval runtime selects the guarded entrypoint.

## Payload writer entrypoint checkpoint — 2026-12-12

- Reused the existing supplemental filter for seven fixed build-time roles. Client/server startup, fresh healthchecks and native HTTP/metainfo/upload execs must install it after checking non-root identity and the inherited no-new-privileges/seccomp sandbox. Each exec uses an absolute executable and fixed arguments; registration alone passes one validated UUID to an image-owned read-only script. There is no generic command, caller-selected shell source, role environment variable or unguarded fallback.
- Packaged the guarded health/private binaries and upload script in the separate `5.3.0-guard.3` client artifact. Added the explicit application `retrieval-runtime` target and separate AMD64/ARM64 Bake targets; the final default runtime and existing staging recipes retain their previous behavior. The guarded application launches tini/Node under the filter, inherited by media children, and guards fresh healthchecks separately. No image was built or activated.
- The native Python wire now selects fixed guarded entrypoints; cookies, request bodies and binary metainfo remain in bounded stdin frames. Metainfo rate moves into the validated stdin configuration alongside its pinned destination. Existing typed read-only view/network and admission checks remain; the current unguarded client cannot satisfy the new executable requirement. Native image/profile support and independent guard evidence are still required before activation.
- Added fixed program/argv, startup-order/failure, unknown-role, argument-injection, upload-UUID and immutable argv tests. Python process-boundary cases verify exact guarded commands and stdin secrecy; existing upload-script tests still exercise the actual script with only the HTTP process replaced. Gofmt 1.27.4, Ruff lint/format, Hadolint 2.15.1 and whitespace checks passed; Go vet/tests, Python tests, typechecks/builds and real runtime qualification remain deferred to the final validation. The formatter archive matched the previously recorded SHA-256 before extraction; only gofmt was extracted.
- Remaining: journaled promotion with independently typed writable-view/authority, private IPC, actual caption/encryption evidence and executable acquisition-to-playback wiring. This checkpoint does not establish a staging candidate or alter the deployed version. No real Docker/client/provider/VPN/Pi operation, push or deployment occurred.

## Writable observation design — 2026-12-12

A keeps separate registration-readonly and payload-writable result types over the same bounded
observer; B adds a phase boolean to the existing public result; C relabels a readonly observation.

| Criterion | Weight | A: separate types | B: public phase flag | C: cast existing proof |
|---|---:|---|---|---|
| Keep readonly consumers strict, required | 45 | 5 — sibling types | 2 — every consumer must branch | 0 — false proof; excluded |
| Fresh kernel and process evidence, required | 35 | 5 — actual bounded observer | 5 — actual bounded observer | 0 — no new observation; excluded |
| Reuse without policy drift | 20 | 4 — shared private mechanics | 5 — one result | 5 — no implementation; excluded |
| Total /500 | 100 | **480** | 365 | 100 — excluded |

Sensitivity moving ten points from strict consumers to reuse gives A 470, B 395, C 150 (excluded).
A is used within the approved implementation scope; further analysis remains available. Writable
observation requires an independently supplied guarded client profile with exact image ID and
qualification-record digest, fixed guard entrypoint, empty command, guarded healthcheck and
guard/helper labels. Host Docker mount metadata must retain the original readonly bind; the
kernel view alone changes. PID 1 must retain no-new-privileges, no capabilities, seccomp mode 2
and at least two filters. Filter count alone is not policy proof: the immutable guarded image,
trusted qualification record and later all-writer lifetime authority remain mandatory. Existing
registration/network consumers must reject the sibling writable result. No helper is invoked by
observation, and no observation creates quota or transfer authority.

## Writable observation checkpoint — 2026-12-12

- Added sibling `RegistrationViewObservation` and `WritableViewObservation` types over shared bounded private observation mechanics. The former still requires the actual readonly kernel view; the latter requires an independently supplied `GuardedClientProfile` and actual private writable view. Docker bind metadata remains readonly after the kernel-only transition; changing it to writable is rejected. Neither observer invokes any container exec or mount operation.
- The guarded profile binds the exact Config/Image ID and operator qualification digest. Fresh Docker observations require the fixed guard entrypoint and actual startup path, empty command/arguments, guarded healthcheck, helper/guard labels and non-root identity. Host proc evidence retains exact PID/start/cgroup/namespaces, no capabilities, no-new-privileges, seccomp mode and at least two filters. Owner/mode, kernel mount restrictions, no payload aliases/submounts, gateway exclusion, storage identity and before/after stability stay mandatory. Filter count and profile strings are not independent qualification or quota authority.
- Added raw-boundary integration cases for initial readonly and post-transition writable phases, preserved binding types, missing/mutable profiles, image/entrypoint/health/label drift before and during observation, Docker/kernel phase disagreement, seccomp absence/loss, owner/mode, aliases/submounts, namespace/deadline withdrawal and profile rotation. The real readonly network comparator rejects a deliberately mistyped writable sibling before any process egress. Tests remain written and unrun; Ruff/static formatting and whitespace checks passed.
- Next: journal the sole promotion intent and genuine foreground effect, integrate guarded launch/writer profiles and a separately typed writable network observation, then construct native authority/private IPC and executable media inspection/playback composition. No real Docker/client/provider/VPN/Pi operation, push or deployment; the staging candidate is still pending.

## Journaled mount promotion design — 2026-12-12

A adds promotion to the existing bounded operator SQLite journal; B creates a separate intent
file; C relies on the helper receipt alone. The helper is an operator-only privileged effect,
not an application command or an automatically authorized deployment action.

| Criterion | Weight | A: shared write-ahead journal | B: separate file | C: receipt only |
|---|---:|---|---|---|
| Durable uncertain-effect fence, required | 45 | 5 — commit before sole exec | 4 — extra durable protocol | 0 — lost on restart; excluded |
| Fence other native writers | 35 | 5 — existing lock and history | 3 — cross-store checks | 0 — no durable barrier; excluded |
| Bounded existing integration | 20 | 4 — existing limits and durability | 2 — another store | 5 — no store; excluded |
| Total /500 | 100 | **480** | 325 | 100 — excluded |

Sensitivity moving ten points from integration to cross-writer fencing gives A 490, B 335,
C 50 (excluded). A is used within the approved implementation scope; further analysis remains
available. Each client incarnation gets at most one promotion, bound to its completed original
dispatch/relocation, exact generation, operator-qualified image/project policy, writer anchor
and actual readonly process/mount identity. Require strict stopped-zero inventory immediately
before journaling. A one-shot permit guards the fixed exact-CID helper invocation; an exact
canonical receipt and successful foreground completion must precede independently typed writable
readback and fresh authority. Completed lookup reobserves without replay; started/unknown never
adopts a matching mount or retries. Pending promotion fences dispatch, relocation, controls and
new writer birth. Existing incomplete journals fail closed without an implicit schema migration.
Only code and synthetic-boundary tests are authorized here; no real privileged exec is run.

## Journaled mount promotion checkpoint — 2026-12-12

- Added `MountPromotionController` using the existing lifecycle lock, bounded private SQLite journal and actual strict stopped-registration inventory. It requires completed original dispatch/relocation, fresh independent source/pin/physical-quota/all-writer/network authority, exact guarded image/project identity and the recorded running writer's anchor/PID/start ticks. One canonical five-second grant and original process/mount identity are committed before the sole fixed exact-CID privileged helper invocation.
- The real private wire consumes a one-shot permit, uses bounded stdin/foreground exchange and requires the helper's exact canonical receipt without extra bytes and before expiry. Only independently typed fresh writable readback, unchanged original identities and fresh authority complete the intent. A completed lookup only reobserves; started/unknown never retries or adopts matching telemetry. At most 1024 client records are retained within the existing 10 MiB database cap. Existing journals missing the table are preserved and refused without implicit migration.
- Pending promotion fences new dispatch, relocation, control writes and writer birth across controller restarts. Native stop/start/rate mutation now additionally requires the exact source/generation's completed promotion record; a writable-view boolean alone cannot authorize it. Qualified read-only control diagnosis remains available and does not resolve an uncertain promotion. Existing native-control tests now compose the real original dispatch, relocation and promotion before control.
- Added component cases with actual files, SQLite, stopped inventory and private wire, substituting only policy/view/process boundaries. Cases include intent visibility on a separate connection before effects, positive completion, read-only durable lookup, before/after-effect loss, malformed/expired receipt, missing actual effect, independent gate withdrawal before/after, post-effect process/mount/policy/deadline drift, original source/writer mismatch, cross-component pending barriers, missing/foreign promotion refusal for controls, bounded history and old-schema preservation. A separate composition case retains both real bounded view inspectors over raw synthetic Docker/proc observations; no privileged or network operation is executed by these tests.
- Ruff lint/format and whitespace checks passed. The new module and tests are included in staged static checks and consolidated retrieval Ruff/mypy/pytest/coverage recipes. Tests/typechecks/builds remain unrun by owner instruction; normal commit hooks remain intact. [Docker exec documentation](https://github.com/docker/cli/blob/master/docs/reference/commandline/exec.md) was consulted for the fixed foreground command boundary; exact daemon/kernel/image behavior remains operator qualification.
- Current implementation baseline before this increment: `d581f9c` on `feat/313-progressive-playback`. No real Docker/client/provider/VPN/Pi operation, push, merge or deployment occurred. Next: guarded launch/writer profile integration and independently typed writable network observation, source locator/destination qualification and actual native authority/private IPC, then media/caption inspection and executable acquisition-to-playback wiring. The first staging candidate remains pending; default images/staging were not activated.

## Guarded writer and writable network design — 2026-12-12

Preserve the accepted sibling-phase proof decision for network observations. A shares the
bounded comparator behind statically typed readonly/writable facades; B duplicates its policy
algorithm; C casts an existing readonly result to writable.

| Criterion | Weight | A: shared typed comparator | B: duplicated comparator | C: cast result |
|---|---:|---|---|---|
| Keep phase consumers strict, required | 45 | 5 — sibling view/result types | 5 — separate types | 0 — wrong proof; excluded |
| Fresh independent exported policy, required | 35 | 5 — actual bounded comparison | 5 — actual bounded comparison | 0 — no new observation; excluded |
| Avoid policy drift | 20 | 4 — one algorithm, typed facades | 3 — two algorithms to maintain | 5 — no implementation; excluded |
| Total /500 | 100 | **480** | 460 | 100 — excluded |

Sensitivity moving ten points from drift to strict phases gives A 490, B 480, C 50 (excluded).
A is used within the approved implementation scope; further analysis remains available. The
writable facade must reject readonly evidence before gateway IO, retain guard-profile identity
through both observations and keep the existing policy/handshake/deadline rules. The readonly
facade remains strict and cannot authorize a writable phase.

The writer lifecycle optionally requires the existing independently qualified guarded image
profile, binding its exact image ID before preparation and retaining fixed startup/healthcheck
validation for every tracked observation. Guarded running-authority reads refuse unsettled
client execs; this is a fail-closed availability constraint to qualify on the actual daemon.
Launch still requires readonly network evidence. A writable network result does not authorize
launch/replay or replace source, pin, quota and operator policy. No runtime is activated.

## Guarded writer and writable network checkpoint — 2026-12-12

- Added sibling `RegistrationNetworkObservation` / `WritableNetworkObservation` results and statically specialized public inspectors over one private generic comparator. The readonly interface remains strict; the writable interface requires actual writable views with a valid stable guard-profile identity. Both retain the existing independently reviewed firewall/routes/resolver/peer comparison, two exported observations, oldest evidence timestamp, fresh handshake and five-second budget. No writable result is cast from a readonly proof.
- `WriterLifecycle` optionally accepts the existing trusted immutable guarded client profile, selects its exact image ID for preparation and records it in the writer anchor. The common guarded startup/healthcheck validator is shared with the view inspector. Tracked observations require matching image, guard entrypoint, empty command/arguments, startup path and guarded healthcheck. Guarded live-authority reads also refuse unsettled client execs. Actual record validation remains the caller's independent responsibility; these checks do not qualify physical enforcement.
- Added component cases for actual guarded launch without replay and current-incarnation observation, mutable image/profile and startup/health/image bypass refusal, profile replacement and unsettled execs. Network cases cover the writable sibling result, readonly rejection before gateway IO, guard/PID/phase drift, missing guard identity, policy/handshake failure and deadlines. A combined case retains the actual lifecycle plus bounded view/network inspectors across synthetic kernel phase change, proving the readonly interface refuses that later writable phase. Only raw process/kernel/policy boundaries are substituted; no real client or mount is used.
- Ruff lint/format and whitespace checks passed; existing consolidated recipes already include all affected modules/tests. Tests, typechecks and builds remain unrun by owner instruction; normal staged hooks remain intact. Baseline before this increment: `6ca86cf` on `feat/313-progressive-playback`. No real Docker/client/provider/VPN/Pi operation, push, merge or deployment occurred.
- Next: guarded candidate container creation, source locator/destination qualification and actual native authority/private IPC composition, followed by media/caption inspection and executable acquisition-to-playback wiring. Existing Compose/controller creation still selects the legacy reviewed profile; no image pin or active service was replaced. Actual daemon behavior, including quiescent-exec availability, remains operator qualification. The staging candidate is still pending.

## Guarded container creation design — 2026-12-12

A creates one stopped container under the fixed installation name, then reuses the existing
never-started writer anchor; B adds another durable creation journal; C uses Compose up/start.

| Criterion | Weight | A: stopped create and existing anchor | B: separate creation journal | C: combined start |
|---|---:|---|---|---|
| Never start before qualified writer anchor, required | 40 | 5 — create only, no PID | 5 — create only, no PID | 0 — starts early; excluded |
| Exact identity and uncertain-effect refusal | 35 | 5 — foreground ID, fresh created inspection, fixed name | 5 — foreground ID plus another store | 1 — service/name selection; excluded |
| Bounded existing integration | 25 | 4 — existing writer journal | 2 — duplicate history protocol | 5 — existing legacy command; excluded |
| Total /500 | 100 | **475** | 425 | 160 — excluded |

Sensitivity moving ten points from integration to identity gives A 485, B 455, C 120 (excluded).
A is used within the approved first fresh-installation scope; further analysis remains available.
Creation cannot launch a process: pull never, no restart, fixed name and immutable guarded image,
private readonly payload bind, exact gateway ID, non-root UID/GID 1000, bounded resources and
fixed guard entrypoint/healthcheck. Fresh installation files and an empty native journal/cache
are mandatory. Unknown creation never retries, adopts a name lookup, removes or starts anything;
the fixed name excludes another live object with that name. A delayed create cannot become a
payload writer without the separate exact-CID writer anchoring and one-way launch protocol.
The operator retains unknown objects for diagnosis. Creation is not VPN/quota/source authority.
Actual invocation remains operator-owned; implementation and synthetic tests do not activate it.

## Guarded container creation checkpoint — 2026-12-12

- Added `GuardedClientCreator`, `ClientCreationPlan` and metadata-only `ClientCreationReceipt`. The creator validates the exact installation/storage/image/gateway/cgroup plan under the existing lifecycle lock, fresh private credentials/settings, an empty native journal/cache and actual storage identity. The first fixed profile requires operator UID/GID 1000 and a canonical safe bind path. The guarded image and qualification record remain independently supplied trusted operator input.
- The sole actuator is Docker create with pull never, fixed name, no restart, non-root/no capabilities/no-new-privileges, private cgroup namespace and parent, bounded memory/CPU/PIDs/logs/tmpfs, fixed guarded entrypoint and inherited guarded exec-form healthcheck. Payload/resolver binds remain readonly and private; no generic command, shell source, external download or service launch is exposed. Exact foreground CID and never-started configuration/readback are mandatory; current gateway PID/start/membership/namespace and local permission/state are checked around creation.
- Unknown effects are returned without automatic retry, name adoption, cleanup or launch. The creator latches an issued attempt; fresh invocations refuse an occupied fixed name. No durable creation-finality claim is made across processes. Creation cannot start a writer, and only the separate existing exact-CID empty-parent anchor and one-way launch can do so. This retains the accepted first fresh-installation scope without another payload-write journal.
- Added component cases with actual installation files, storage parsing, native history, guarded metadata validation and a receipt-to-real-writer-anchor/launch composition; only Docker/proc/clock boundaries are substituted. Cases cover before/after-effect loss, malformed foreground receipt, occupied-name refusal, no retry/remove/start, nonempty cache/queue/history, foreign installation/storage/profile/gateway membership, resource/startup/health/network/readonly drift, gateway replacement, deadlines, permission withdrawal including the final gateway read and mount-option injection paths. Tests remain written and unrun.
- Ruff lint/format and whitespace checks passed; new module/tests are included in staged static checks and consolidated retrieval Ruff/mypy/pytest/coverage recipes. Tests/typechecks/builds remain deferred to final validation. [Docker create reference](https://github.com/docker/cli/blob/master/docs/reference/commandline/container_create.md) and option/parser source were consulted read-only; exact daemon/image semantics remain operator qualification. Baseline before this increment: `cf7b71e` on `feat/313-progressive-playback`.
- No real Docker/client/provider/VPN/Pi operation, push, merge or deployment occurred. Legacy Compose and active images are unchanged. Next: source locator/destination qualification and concrete native authority/private IPC composition, then media/caption inspection and executable acquisition-to-playback wiring. The staging candidate remains pending; creating the stopped candidate during later operator qualification is not itself a delivery claim.

## Native control IPC design — 2026-12-12

IPC means inter-process communication. Connect the existing TypeScript control transport directly
to the native controller through an authenticated local channel. A uses one length-prefixed Unix
socket message per connection; B adds HTTP over that socket; C launches privileged host commands
from the application container, which violates the accepted privilege boundary.

| Criterion | Weight | A: framed Unix socket | B: HTTP Unix socket | C: application child process |
|---|---:|---|---|---|
| Independent native trust and identity, required | 40 | 5 — native history resolves selectors | 5 — same resolver | 0 — host authority in application; excluded |
| Bounded cancellation and remote drain | 35 | 5 — one half-close exchange | 4 — extra HTTP lifecycle | 4 — child drain only; excluded |
| Small interoperable protocol | 25 | 4 — fixed frame and standard HMAC | 3 — additional parser surface | 4 — existing process API; excluded |
| Total /500 | 100 | **475** | 415 | 240 — excluded |

Sensitivity moving ten points from protocol effort to drain gives A 485, B 425, C 240 (excluded).
A is used within the approved implementation scope; further analysis remains available.
HMAC is a keyed message authentication code: SHA-256 authenticates requests and replies under
distinct versioned domains, with replies bound to the request UUID. A separate named 32-byte
credential has an explicit expiry of at most 90 days. The socket directory/file require owner
UID 1000 and modes 0700/0600; Linux peer credentials add a server-side UID/GID check. No TCP,
HTTP endpoint, caller-provided path, authority boolean or Docker command is accepted.

Frame: four-byte big-endian byte length, UTF-8 JSON, 32-byte HMAC. Request JSON is canonical,
versioned, limited to 16 KiB, valid for at most five seconds and half-closed before dispatch;
trailing bytes refuse. Replies are limited to 4 MiB. Read/start/stop/set-rate are the sole
operations; exact client/binding selectors are resolved against completed native dispatch and
relocation history through a read-only database connection, then independently revalidated by
the actual native controller. Mutation UUIDs use its existing durable journal; no retry is added.
Native proof objects are never accepted from the application.

Caller cancellation before connection prevents dispatch. After dispatch, the TypeScript private
operation retains its slot until response EOF and socket close, even after public cancellation;
an absolute 45-second bound produces uncertainty, never remote finality. Server serialization,
short framing deadlines, bounded backlog and existing native lifetimes bound work. Disconnected
callers do not cancel a native journal transition. Credential/identity/freshness are rechecked
before publication. This control-only bridge is inactive until independently qualified native
authority/configuration is constructed; it does not yet expose source preparation or playback.


## Native control IPC checkpoint — 2026-12-12

- Implemented actual TypeScript Unix transport and Python service/server around the existing native controller. Frames have fixed versioned HMAC domains, a request UUID, canonical request JSON, explicit credential expiry, strict field/size limits and a private authentication key supplied outside application requests. Replies are bound to their request. Linux socket identity uses private owner modes and peer credentials ([Unix socket reference](https://man7.org/linux/man-pages/man7/unix.7.html)). The actual socket is inactive; no runtime listener was launched.
- Native source/client/generation selectors resolve only against completed dispatch and relocation history through a read-only database connection. Requests carry no local paths, inode identities, authority flags or generic HTTP/host commands. Existing native mutation intent/receipt/readback and replay refusal remain the only effect protocol. Read/start/stop/set-rate are the sole operations.
- The service requires an independent `WriterLifecycle` rooted at the same installation. After resolved native failure or withdrawn VPN/rate authority, it attempts exact-client fencing outside controller locks. Unconfirmed withdrawal is logged categorically and remains uncertainty; replies grant no cache eviction/finality proof. Credential expiry after native work also attempts withdrawal before refusing publication. Continuous independent policy supervision is still required before activation.
- Server framing has an absolute two-second deadline, bounded backlog and one native handler. Application exchange has an absolute bounded deadline, retains dispatched IO through public cancellation and publishes only after response EOF and socket close. Source-engine cancellation now retains its owned generation pin until actual private control idle; local timeout/disconnect still does not establish remote finality.
- Added real Unix socket component cases, native journal/controller integration, canonical authentication/identity/expiry/bounds/refusal cases, completed-command replay protection, unknown-effect fencing, peer/mode/drain cases and actual writer-lifecycle withdrawal under synthetic OS boundaries. Added a TypeScript-to-Python integration actor using the real socket/controller/journal and only synthetic Docker/policy edges, plus a real-cache pin-lifetime regression. Test actor refuses withdrawal before any real Docker execution on unexpected failure. Tests are written and unrun.
- New native code/test/actor are registered in consolidated static/typecheck/test recipes as appropriate. Python lint/format, TypeScript lint/format and whitespace checks passed; executable tests, typechecks and builds remain deferred by owner instruction. Baseline `c8b316a` on `feat/313-progressive-playback`; local checkpoint only, no push/PR/merge/deployment or real Docker/client/provider/VPN/Pi operation.
- Next: independently constructed native authority and ongoing withdrawal supervision, source locator/destination qualification and private stopped-registration/mount-promotion transport, then real media/encryption/caption inspection and application runtime wiring. Consolidated validation and operator physical/VPN/image qualification remain mandatory before a staging candidate. The bridge alone does not make a retrieved movie playable.

## Native source/pin inspection design — 2026-12-12

The native bridge must independently read accepted source and retained generation ownership.
A reads the existing application SQLite ledger and descriptor-bound cache identity; B mirrors a
second source/pin ledger in native state; C accepts application request attestations.

| Criterion | Weight | A: existing ledger and descriptors | B: mirrored ledger | C: request attestations |
|---|---:|---|---|---|
| Original source and actual retained object, required | 45 | 5 — exact durable joins and kernel identity | 4 — reconcile two stores | 0 — caller selects proof; excluded |
| Freshness and restart refusal | 35 | 5 — fresh snapshots and current epoch | 3 — cross-store uncertainty | 1 — request freshness only; excluded |
| Bounded existing integration | 20 | 4 — fixed read-only queries | 2 — new write protocol | 5 — smaller request; excluded |
| Total /500 | 100 | **480** | 325 | 135 — excluded |

Moving ten points from integration to freshness gives A 490, B 335, C 95 (excluded).
A follows the approved existing-ledger design; further analysis remains available.
The independently configured application database path is never supplied by a socket request.
Native authority brackets actual generation/payload descriptors with separate fresh SQLite
snapshots. Accepted original registration, current reconciled epoch, a retained UUID pin,
non-evicting generation, reservation and exact file identities must agree. Birth timestamps
are read with descriptor-bound Linux statx and compared in nanoseconds with the existing Node
ledger; unsupported birth timestamps refuse. This observation grants no source fetch, physical
quota, VPN, scheduler rate, active process lease or eviction finality. The application must keep
its operation pin through private drain, and each native authority refresh repeats inspection.


## Native source/pin inspection checkpoint — 2026-12-12

- Added `SourcePinInspector` and point-in-time `SourcePinObservation`, with operator-configured absolute paths, private UID 1000 ownership/modes, readonly SQLite connections, two independently fresh WAL-aware snapshots, bounded SQLite row/SQL/instruction/elapsed budgets and no application schema mutation. Exact accepted registration and original native binding, full first-scope linear reservation, reconciled current UUID epoch, retained UUID pins and absent eviction intent are required. No filepath/proof is accepted from a socket caller.
- Generation/payload descriptors are opened without following symlinks, with same-volume device/inode, owner/modes, single-link regular-file and size checks. Linux statx reads actual descriptor-bound birth timestamps matching the existing Node nanosecond ledger; missing support refuses without ctime substitution. Named entries and private configured roots/database are revalidated before publication. Source observation is not payload verification, a live process lease, quota, VPN, scheduler grant or eviction finality. [Linux statx reference](https://man7.org/linux/man-pages/man2/statx.2.html) and pinned Python sqlite3/ctypes documentation were consulted read-only.
- `NativeTransferController` can compose this concrete inspector and retains the oldest source/policy timestamp on each authority refresh, including private wire permits. The application socket requires that concrete composition; a standalone native controller still accepts its existing independently constructed authority callback. Source loss therefore refuses before subsequent private transfer IO, and the existing bridge independently attempts writer withdrawal. Actual writable/quota/network/grant construction is still unfinished.
- Tests use actual application SQL migrations and real private SQLite/WAL/cache files together with the existing actual native controller/journal fixture. Added acceptance/binding/state/epoch/reservation/pin/eviction refusals, malformed/oversized identity and pin budgets, actual file/folder/database replacement, symlink/hardlink/mode/size refusal, fresh WAL unpin and concurrent barrier/root replacement, deadline, missing kernel birth support and source withdrawal after actual private login. The cross-language socket case now compares Python statx identities to real Node bigint stat birth timestamps. Only external OS/HTTP boundary behavior is substituted where fault injection is needed; no real client/provider is contacted. Tests remain written and unrun.
- Ruff lint/format, changed TypeScript ESLint/Prettier and whitespace checks passed. New module/test/helper are included in consolidated recipes and staged static checks. Executable tests, typechecks/builds and FFmpeg remain deferred to final validation by owner instruction. Baseline `d18812a` on `feat/313-progressive-playback`; local implementation only, with no push/PR/merge/deployment or Docker/client/provider/VPN/Pi operation.
- Next: connect actual writable network/writer and qualified physical-quota evidence plus reconciled rate authority. Continuous supervision must compose writer lifetime and generation pin/retirement correctly: an operation pin is released after private drain and cannot be advertised as an idle writer lease. Then complete source locator/destination and stopped-registration/promotion transport, real media/encryption/caption inspection and application runtime wiring. Operator physical/VPN/image qualification and consolidated execution remain required before a staging candidate.

## Writer lifetime and periodic supervision design — 2026-12-12

A adds a dedicated durable per-generation writer barrier alongside existing reader pins; B adds
writer roles to every reader pin; C retains only short operation pins.

| Criterion | Weight | A: separate writer barrier | B: typed reader pins | C: operation pins only |
|---|---:|---|---|---|
| Writer lifetime and terminal release, required | 45 | 5 — survives commands; exact terminal proof | 5 — survives commands with role checks | 0 — disappears while writer lives; excluded |
| Reader safety and eviction progress | 35 | 5 — readers block selection; writer requires retirement | 4 — every pin operation becomes role-aware | 2 — idle writer not protected; excluded |
| Bounded existing integration | 20 | 4 — one small table and fixed methods | 2 — reader API/migration changes | 5 — no extra state; excluded |
| Total /500 | 100 | **480** | 405 | 170 — excluded |

Moving ten points from integration to reader safety gives A 490, B 425, C 140 (excluded).
A follows the approved durable cache/terminal-retirement design; further analysis remains available.
The barrier is not process-birth or payload authority. Reader pins still block eviction selection;
a writer barrier permits claiming an otherwise idle generation, but only the existing exact
transfer-removal/descriptor-closure proof may release it during successful eviction. Ordinary
unpin, pause, cancellation, recovery and local drain cannot clear it.

Native source inspection requires that retained writer barrier even when operation pins are
absent. The native server checks the recorded owned writable client periodically between bounded
serialized requests, independently of application traffic. It refuses unresolved mutation
histories, lost source/barrier/credentials or withdrawn policy/rate grants and independently
attempts exact-client fencing. Failed supervision latches the listener unavailable. This is
process-local periodic supervision, not a hard real-time deadline or protection against the
operator process dying; external runtime lifetime qualification remains required before activation.


## Writer lifetime and periodic supervision checkpoint — 2026-12-12

- Generated migration `0016_retrieval-writer-barrier` with the pinned Drizzle Kit generator; no database was migrated and no build/test ran. A separate `retrieval_cache_writers` row retains potential writer ownership per generation. Engine private generation work retains it before temporary operation pins. Ordinary unpin/pause/cancellation/local drain/recovery cannot delete it; existing terminal eviction proof is required before successful payload removal clears it. Reader protection and eviction selection remain unchanged. No token is exposed to browser requests or treated as process-birth authority.
- Native source inspection now requires the durable writer barrier, even with no temporary reader/operation pins. Fresh snapshots compare source/object/epoch/writer identity; legitimate ordinary reader churn does not revoke a stable writer. The existing physical reservation, actual descriptor/birth identities and no-eviction requirements remain intact.
- `NativeTransferController.supervise` reuses actual source, policy, inventory and client observation, requires completed promotion and no unresolved native mutation, refuses withdrawn VPN/rate authority or a running unlimited/excessive rate. `NativeControlService.supervise` derives the sole incarnation from private native history without application selectors, releases the installation lock before independent writer fencing and never replays a torrent command. The actual configured authority provider is still independently required; this loop cannot create quota/network/grant evidence.
- The socket qualifies before activation and performs periodic checks between bounded serialized requests, independent of application traffic. Failure latches new connections unavailable; later ticks retry withdrawal only. Graceful close requires private drain, attempts independent owned-writer fencing and records `withdrawal_confirmed`; operator runtime must treat false as uncertain. The durable writer barrier remains until full terminal retirement, including after positive fencing. This loop cannot preempt a bounded native operation or survive process death; external lifetime coupling remains operator/runtime qualification.
- Added real SQLite/cache cases for durable writer retention, restart/reconciliation, ordinary unpin refusal, reader exclusion, pending/cancelled eviction and terminal-proof-only release. Engine tests cover start/inspect/pause retention. Native tests cover idle supervision without operation pins, VPN/rate/grant/source/credential/unknown-command withdrawal, failure latch and positive exact writer fencing through the actual existing lifecycle with synthetic Docker/kernel boundaries. Source cases cover ordinary reader churn and durable writer identity replacement. Tests remain written and unrun by owner instruction.
- Ruff, changed TypeScript ESLint/Prettier and whitespace checks passed; existing consolidated recipes already cover affected files. Baseline `32248d2` on `feat/313-progressive-playback`; local implementation only. No real Docker/client/provider/VPN/Pi operation, push/PR/merge/deployment or executable test/typecheck/build/FFmpeg run occurred. The only generator action produced reviewable SQL/schema metadata.
- Next: actual writable-view/network/writer and qualified physical-quota evidence plus reconciled expiring rate authority, external process lifetime coupling, source locator/destination and stopped-registration/promotion transport, then real media/encryption/caption inspection and application runtime wiring. Consolidated execution and operator physical/VPN/image qualification remain mandatory before a staging candidate.

## Writable runtime measurement design — 2026-12-12

A composes the existing concrete writer/view/network/source/quota readers before native IO;
B duplicates their raw inspections in the controller; C trusts only the existing policy callback.

| Criterion | Weight | A: compose concrete readers | B: duplicate inspection | C: callback only |
|---|---:|---|---|---|
| Exact current process, mount and generation | 45 | 5 — bracketing typed observations | 4 — repeated implementations can drift | 1 — measurement is implicit |
| Preserve independent physical qualification | 35 | 5 — observation remains inspection-only | 4 — additional proof surface | 4 — caller still responsible |
| Bounded existing integration | 20 | 4 — existing readers and journal | 1 — duplicate kernel protocols | 5 — no new reader |
| Total /500 | 100 | **480** | 340 | 285 |

Moving ten points from integration to identity gives A 490, B 370, C 245.
A follows the approved concrete-observer composition; further analysis remains available.
The inspector must bind actual PID/start ticks to the settled native writer journal, guarded
image/profile and exact completed mount promotion origin. Source and quota reads bracket the
network observation. Current finite limits and inherited project tags are measurements, not
physical enforcement/all-writer qualification. Existing independent policy/rate/credential
qualification remains mandatory; no measured boolean replaces it and no runtime starts here.


## Writable runtime measurement checkpoint — 2026-12-12

- Added `WritableRuntimeInspector` and inspection-only `WritableRuntimeObservation`. Concrete source, writer and writable-view instances must share the exact installation root; the inspector creates the existing real network comparator internally from that concrete view reader and independently supplied expected policy. It accepts no request authority, paths or client-reported proof objects.
- `WriterLifecycle.running_incarnation_locked` now returns the exact settled PID/start ticks with the durable anchor after the existing actual process/cgroup checks; `running_anchor_locked` retains its compatibility behavior. Source observations additionally expose descriptor-observed payload-root identity and the retained physical reservation, checked across fresh snapshots.
- The comparison binds that live process, guarded image/profile and completed native promotion policy/origin to the actual network/view observation. Real project GETXATTR/Q_GETQUOTA inspection brackets the network read; configured owner/volume reserve, finite inode/byte limits and retained reservation must agree. Writer/source/promotion are re-read before publication, the oldest timestamp is preserved and drift/deadlines refuse. Usage may grow within stable finite limits; inspection never claims all-writer or physical enforcement qualification.
- `NativeTransferController` optionally composes this actual inspector on each authority refresh/private permit and requires its identical source-inspector instance. It still requires the separate independently qualified physical/policy/credential/rate callback. No application main/factory activation was introduced. Current readonly quota GET access can refuse for the unprivileged operator; an independently qualified readonly privileged adapter remains a concrete prerequisite where required, not an implicit escalation or completed physical proof.
- Added `test_retrieval_writable_runtime.py`, preserving the existing Docker-contract `test_retrieval_runtime.py` unchanged after a filename collision was identified before validation/commit. New cases compose actual guarded launch, source ledger, stopped observation, journaled promotion, network/view/quota readers and native control over synthetic process/kernel/helper/HTTP edges. Cases cover positive exact binding, project/unlimited/exceeded quota, reservation/volume reserve, process/guard/network/source/promotion loss, changes during collection, raw kernel permission refusal, cross-root and cross-instance composition. Only the raw quota syscall adapter is substituted; finite-limit/project/policy comparisons remain real. Tests remain written and unrun.
- Synthetic source fixtures now use a fixed monotonic clock; explicit production deadline cases retain their own controlled clock. The new reader/test are registered in consolidated Ruff/mypy/pytest/coverage recipes and staged static checks. Ruff lint/format and whitespace checks passed; no executable test, typecheck, build or FFmpeg run occurred by owner instruction. Baseline `a850847` on `feat/313-progressive-playback`; local implementation only, with no real Docker/client/provider/VPN/Pi/privileged storage operation or push/PR/merge/deployment.
- Next: a qualified readonly quota-access adapter and verified physical/all-writer records, reconciled expiring rate grants and external process lifetime coupling; source locator/destination plus stopped-registration/promotion transport, real media/encryption/caption inspection and application runtime wiring still follow. Consolidated execution and operator physical/VPN/image qualification remain mandatory before a staging candidate.

## Readonly quota helper design — 2026-12-12

A compiles a fixed readonly role from the existing descriptor-bound helper package; B duplicates
its mount/identity parser in a separate program; C grants host quota privileges to the controller.

| Criterion | Weight | A: fixed readonly helper role | B: duplicated parser | C: host capability |
|---|---:|---|---|---|
| Finite GET-only privilege boundary | 50 | 5 — fixed descriptor and GET command | 5 — same restriction | 1 — broader controller authority |
| Exact existing identity checks | 30 | 5 — shared bounded parser | 3 — duplicate drift | 2 — host path selection |
| Implementation scope | 20 | 4 — fixed role and adapter | 2 — duplicate program | 4 — external privilege setup |
| Total /500 | 100 | **480** | 380 | 190 |

Moving ten points from implementation to identity gives A 490, B 390, C 170.
A follows the approved finite-helper boundary; further analysis remains available. The readonly
role accepts no argv/path/command, binds a fresh request UUID to the exact descriptor/mount/
namespace/project identity and performs Q_GETQUOTA only. It cannot invoke the promotion operation.
The candidate artifact changes; active image pins and runtime remain unchanged. Actual privileged
exec and physical qualification remain operator-owned and are not executed during implementation.


## Readonly quota helper checkpoint — 2026-12-12

- Added a separately compiled `quota-read` role from the existing finite descriptor helper package, reusing its strict canonical grant and mount/namespace/project topology checks. It accepts no arguments/path/command, opens fixed `/data` readonly, uses only `Q_GETQUOTA` through `quotactl_fd` on that captured descriptor, validates ABI/units/integer bounds and rechecks identity/expiry before a canonical inspection-only receipt. Its kernel interface has no setter or mount-transition method. The existing five-second helper process deadline applies. Promotion rejects quota nonces; quota reading requires one and cannot accept a promotion request.
- Added `ClientQuotaReader` around the existing bounded exact-CID Docker executor and concrete writer/view inspectors. A UUID4 nonce, exact request echo, canonical bounded JSON, strict quantity strings and fresh matching process/mount identity are mandatory. No retries, user-supplied helper path, shell or host quota capability is introduced. `WritableRuntimeInspector` uses it by default; the direct standalone host inspector remains unchanged. The existing finite privileged-exec exception is reused without launching it during implementation.
- Packaged `client-quota-read` and its label in inactive candidate `5.3.0-guard.4`; active image pins/services are unchanged. No image build, Go test/vet, typecheck or runtime command ran. Go pure cases cover exact readonly GET/receipt, role separation, root/argument/architecture/schema/expiry refusals, kernel failure, identity drift and overflow without any promotion call. Python cases use real writer/view/source/promotion readers with a synthetic fixed-helper executor and cover nonce/identity/type/budget/expiry/process mismatch. Existing quota policy comparisons remain real; host quota syscall unit cases are preserved separately.
- Ruff lint/format, pinned gofmt, pinned Hadolint and whitespace checks passed. New Python module/tests are registered in consolidated recipes and staged checks; existing Go Docker check stage automatically includes the new package tests. Executable validation remains deferred by owner instruction. Baseline `2cc3f34` on `feat/313-progressive-playback`; local implementation only, with no Docker/client/provider/VPN/Pi/privileged-storage operation, push/PR/merge or deployment.
- Next: verify pinned physical/all-writer qualification records, reconciled expiring rate grants and external process lifetime coupling; finish source locator/destination and stopped-registration/promotion transport, real media/encryption/caption inspection and application runtime wiring. New helper image/privileged-role semantics and physical enforcement still require operator qualification and consolidated execution before a staging candidate.

## First complete movie journey design — 2026-12-12

The priority is one demonstrated MP4/H.264/AAC movie journey with actual French captions.
A first admits a completely verified file using real media/caption inspection; B adds partial
caption/sample-window inference first; C supplies placeholder media readiness.

| Criterion | Weight | A: complete verified file first | B: partial inference first | C: placeholder evidence |
|---|---:|---|---|---|
| Reach a real first playback | 50 | 5 — concrete complete-caption path | 4 — more timing/readiness work | 1 — no real admission; excluded |
| Preserve existing admission evidence | 35 | 5 — actual bytes and complete extraction | 2 — completeness still unresolved | 0 — bypasses contract; excluded |
| Reuse existing verified feeder/player | 15 | 4 — compose current boundaries | 4 — same boundaries | 5 — trivial callback; excluded |
| Total /500 | 100 | **485** | 330 | 125 — excluded |

Moving ten points from reuse to evidence gives A 495, B 310, C 75 (excluded).
A follows the owner's explicit first-journey priority; further analysis remains available.
This conservative first inspector waits for complete verified coverage, bounds front-moov parsing,
accepts only clear avc1/mp4a/tx3g descriptions without fragmentation/protection/external data
references, probes verified bytes and extracts complete French WebVTT through the existing
hash-verifying feeder. It never sets encryption/caption evidence from provider telemetry.
Consolidated executable validation follows completion of the journey, not each component.


## First complete movie journey checkpoint — 2026-12-13

- Baseline: `e691fc2` on `feat/313-progressive-playback`. Added `createMovieRuntime` composition and `CompletedMovieInspector`, bounded clear-MP4 structural inspection, actual verified-prefix FFprobe and complete verified-pipe French WebVTT extraction. Fresh startup-window hashing supplies internal admission evidence without rehashing an entire large film on each poll. Application shutdown drains the optional retrieval runtime after its consumers.
- The real local journey now reaches authenticated HLS and French captions from a generated H.264/AAC/`mov_text` MP4. Source selection/metainfo admission, registration ledger, cache generation, rate-before-start, metadata inspection, caption extraction, playlist and actual H.264/AAC segment verification run together. Provider download/native/physical boundaries remain synthetic. Post-inspection payload damage returns unavailable; restoring exact bytes restores readiness. This is not a real-provider, browser or staging acceptance result.
- Consolidated execution found and fixed settled-rejection drain reporting in control, registration and playback admission; source/scheduler drains now distinguish settled failed work from actual timeout. Narrowing fixes make server TypeScript checks pass without casts. Internal operation pin release no longer records a watched timestamp; durable deletion barriers remain unchanged and unknown historical token release conservatively retains playback semantics.
- Corrected old test boundaries to expect the explicitly filtered tracker envelope, the fixed `client-upload-guard` selector and complete cookie name/value. Native fixture failures now expose bounded synthetic diagnostics. No production policy or admission guard was weakened.
- PASS: `FFMPEG_IT=1 mise x -- pnpm exec vitest run apps/server/src/retrieval apps/server/src/playback` — 38 files, 644 tests, including real local FFmpeg and actual TypeScript/Python Unix-socket integration. Sandbox initially blocked Unix sockets, `mkfifo` and FFmpeg; the same local tests passed with approved escalation. Earlier failures are superseded by this final run.
- PASS: `.venv/bin/python -m pytest scripts/tests/test_retrieval_registration.py scripts/tests/test_retrieval_control.py -q` — 70 tests. PASS: shared TypeScript build, server `tsc --noEmit`, changed TypeScript ESLint, Python fixture Ruff; formatting and final staged hooks recorded by the local commit. The tests use temporary fixtures and no real Docker/client/provider/VPN/Pi/privileged storage operation.
- NOT RUN: complete signed gate, other Python/Go suites, browser playback, actual provider/native integration, ARM64 helper build, physical/all-writer and VPN qualification. No push, PR, merge or deployment. `index.ts` still supplies no retrieval runtime. Current branch changes add no staging capability until native source/registration/relocation/promotion transport, authority/grant construction and startup wiring are complete and qualified.
- Next priority: finish those native registration and source-to-generation transport edges for this same MP4 journey, then connect startup with explicit qualification. Retain the successful Node media/caption/HLS proof as the regression boundary; do not substitute placeholder authority or provider telemetry for missing native evidence.


## Native registration transport design — 2026-12-13

Continue the first movie journey through the existing authenticated private socket. A adds
versioned registration messages to the same serialized channel; B creates a separate listener;
C invokes an application shell command for registration.

| Criterion | Weight | A: existing private channel | B: second listener | C: application shell |
|---|---:|---|---|---|
| Retain bounded authenticated lifetime | 45 | 5 — one framing/drain implementation | 3 — duplicated protocol/lifecycle | 1 — process permission surface |
| Independent source and native authority | 40 | 5 — persisted application plan plus existing gated controller | 5 — same proof still needed | 2 — ad-hoc transport proofs |
| Reach the current movie composition | 15 | 4 — supplies its existing registration port | 2 — another installation endpoint | 3 — quick but wrong boundary |
| Total /500 | 100 | **485** | 360 | 170 |

Moving ten points from implementation to authority gives A 495, B 390, C 160.
A continues the approved native boundary; further analysis remains available. Registration
selectors must match the fixed private application database, uncertain dispatched plan and
fresh local-resolution evidence before native registration. Actual independent source/policy,
readonly mount, VPN and credential qualification remains the existing controller's duty.
A read request only resolves existing exact native dispatch history and never replays add.
Upload bytes are bounded, canonical base64 in the authenticated frame, copied before awaits
and bound by digest to the native dispatch. No caller path, controller proof, shell command,
new listener or runtime activation is introduced. Existing control messages retain version 1;
registration uses a distinct version 2 schema. Final verification uses synthetic local fixtures.


## Native registration transport checkpoint — 2026-12-13

- Baseline `3c1fa55`, same issue/branch. Added version 2 registration/observation to the existing authenticated Unix channel through `createNativeMovieTransports`; both ports share its occupied slot, socket identity, credential and actual-close semantics. The legacy control export/protocol stays compatible. Uploads are copied before awaits, bounded at 2 MiB and checked by a fresh application permit immediately before frame send.
- `NativeRegistrationBridge` binds the fixed private WAL-aware application database to exact persisted selectors, uncertain committed dispatch and fresh missing-file resolution. Bounded read-only queries and filesystem identity/permission checks never take a caller-selected path or authority flag. Actual native source/policy, VPN, credential, readonly-barrier and inventory proofs remain independently required by `StoppedRegistrationController`. Native journal/digest checks precede guarded upload and rename. Observation only resolves exact existing completed history; no replay or timeout retirement was added. Registration results are versioned, request-authenticated and strictly parsed in TypeScript.
- PASS: TypeScript/Python socket integration proves an actual dispatched application plan reaches the real native registrar/journal and readback with one add and one rename; withdrawn permits, accepted-add attempts and changed source selectors refuse. External HTTP/process/kernel policy edges are synthetic; no Docker/provider/VPN/Pi operation occurred.
- PASS: `FFMPEG_IT=1 mise x -- pnpm exec vitest run apps/server/src/retrieval apps/server/src/playback` — 39 files, 645 tests. PASS: Python native registration/socket/registration/control suites — 127 tests. PASS: client/dispatch/network/writer/relocation suites — 205 tests. An old writer fixture initially rolled back its pending-control row on close; explicitly committing the fixture restored the intended refusal assertion. Earlier failing results are superseded by these final runs.
- PASS: server TypeScript check, changed TypeScript ESLint, Python Ruff and strict mypy for the three registration/socket modules plus their imported dependencies. Five pre-existing dependency typing errors exposed by that check were corrected: optional pipe cleanup variable, redundant legacy SQLite autocommit keyword (pinned Python retains the same default), generic callback annotation, explicit boolean relocation comparison, and refusing a non-string configured writer image. No type-ignore or weakened checker was introduced. Strict fixture-import checking additionally exposed dynamic dataclass replacement types and an implicit imported clock; those test mutations now name their typed fields and patch the clock directly. Their registration/promotion/socket regression suites pass 103 tests. New modules/fixtures are included in the existing local retrieval recipes and staged checks.
- Full signed gate, other Python/Go suites, browser playback, real provider acquisition, physical/all-writer/VPN qualification, ARM64 helper build and deployment remain NOT RUN. The native registration port is implemented and locally verified; it is not activated in `index.ts` and no image/service changed. No push/PR/merge/deployment or adversarial review occurred.
- Next: stopped generation relocation and guarded promotion over this same channel, then qualified authority/grant construction, source locator/fetch composition and explicit application startup wiring for the first MP4 journey. Keep provider metadata separate from native source authority and retain operation pins through actual drain.


## Native generation preparation design — 2026-12-13

Milestone 1 binds an accepted stopped registration to its allocated cache generation and guarded
writable view. A composes existing relocation/promotion controllers over two private messages;
B duplicates their journals in a combined command; C trusts an application success flag.

| Criterion | Weight | A: compose existing controllers | B: combined duplicate | C: application flag |
|---|---:|---|---|---|
| Exact source, pin and native transition | 50 | 5 — actual descriptor checks and journals | 3 — repeated transition rules | 0 — no native proof |
| Bound each private operation | 30 | 5 — separate existing 30-second budgets | 2 — combined lifetime exceeds channel budget | 1 — no remote drain proof |
| Integrate the current engine | 20 | 4 — supplies its existing relocation port | 2 — new native implementation | 5 — trivial but excluded |
| Total /500 | 100 | **480** | 250 | 130 — excluded |

Moving ten points from integration to source/pin identity gives A 490, B 260, C 80 (excluded).
A continues the approved first jalon; further analysis remains available. The engine already
retains its durable writer barrier and operation pin before relocation. Reuse its actual
`SourcePinInspector` for accepted plan, epoch, reservation, pin and birth-time descriptor checks
inside every native controller permit. Independent physical/all-writer/network qualification
remains mandatory; no source observation replaces it. Separate relocation and promotion messages
retain existing per-operation deadlines; final native control read must observe the exact paused
writable job. Completed native transitions reobserve, uncertain history never replays effects.
Native startup/readonly-phase supervision construction remains in the third activation jalon;
this transport adds no running service or physical qualification.


## Native generation preparation checkpoint — 2026-12-13

- Baseline `80e0af1`, same issue/branch. Implemented the first staging milestone's local transport: `NativePreparationBridge` resolves actual completed native registration, compares exact request selectors and composes the existing stopped relocation and mount promotion journals. `createNativeMovieTransports.relocate` now supplies the movie engine's existing port with separate version 3 exchanges and a final exact paused native control read. No request path, native authority flag or transfer-start permission is accepted.
- Both controllers can now compose the same actual `SourcePinInspector`; the private bridge requires identical concrete instances across relocation, promotion and transfer control. Their internal permits recheck actual accepted source/epoch/reservation, retained writer barrier, nonempty pin set and birth-time-bound cache descriptor. Independent physical/all-writer/network/writer qualification remains required. The existing engine already retains its writer barrier and operation pin throughout this call, including underlying cancellation drain.
- Separate per-transition deadlines retain the existing bounded native lifecycle. One preparation slot excludes concurrent registration/control between exchanges. Completed writable history is freshly reobserved through the promotion controller, rather than replaying a readonly move; uncertain promotion history refuses. Failure after exact native binding resolution invokes existing withdrawal. The final client snapshot/layout/policy is required beside authenticated transition receipts.
- PASS: real native protocol cases exercise a new stopped move, new mount promotion, repeated completed lookup without new effects, source/epoch/writer-barrier/pin loss, descriptor mismatch, independent physical qualification failure and pin loss during/after IO. The TypeScript/Python socket actor starts from completed writable preparation to satisfy the existing supervisor and proves current readback, shared-slot exclusion, pre-cancellation and no replay; it does not prove cold readonly startup. All external HTTP/helper/kernel policy edges are synthetic.
- PASS: `FFMPEG_IT=1 mise x -- pnpm exec vitest run apps/server/src/retrieval apps/server/src/playback` — 40 files, 646 tests. PASS: Python native preparation/socket/registration/relocation/promotion/source-pin/control suites — 210 tests. PASS: server TypeScript, changed ESLint, Ruff and strict mypy on the four touched native modules plus the integration fixture and imported dependencies. New module/tests/fixture are registered in local retrieval recipes and staged checks.
- No real Docker/client/provider/VPN/Pi/privileged storage operation, image build, browser playback, push/PR/merge/deployment or adversarial review occurred. Full signed gate and independent physical/ARM64 qualification remain pending. No runtime is enabled in `index.ts`.
- Remaining staging milestones: (2) actual selected-source locator/metainfo acquisition, (3) qualified native authority/grant construction, cold readonly-phase supervision and application startup activation, (4) complete local/ARM64/operator staging qualification and explicit replacement approval. The first preparation transport milestone is implemented and locally verified; it does not itself qualify the deployed environment.


## Selected-source acquisition investigation — 2026-12-13

- Primary source inspected: Prowlarr `SearchController.MapReleases` rewrites both download and magnet URLs to proxy links. `NewznabController.GetDownload` may download a torrent body inside Prowlarr or redirect to HTTPS/magnet depending on indexer configuration. The existing public-HTTPS-only native metainfo reader cannot directly consume the normal search response. Sources: https://github.com/Prowlarr/Prowlarr/blob/develop/src/Prowlarr.Api.V1/Search/SearchController.cs and https://github.com/Prowlarr/Prowlarr/blob/develop/src/Prowlarr.Api.V1/Indexers/NewznabController.cs (read through Context7 and raw source; no local service contacted).
- The current server discards download locators. A private canonical Prowlarr download path must be retained without its API-key query parameter and never returned to the browser. Actual torrent-body retrieval needs an independently qualified Prowlarr proxy instance and its VPN egress, not an inference from the application's local HTTP connection or discovery configuration. Following magnet redirects would require additional metadata acquisition and remains unsupported by the current bounded torrent-bytes admission.
- Next source-acquisition implementation must preserve that distinction; retaining a URL alone or calling the unqualified existing proxy does not complete milestone 2. No source-acquisition code or running-service change follows from this investigation yet.


## Prowlarr torrent-body acquisition design — 2026-12-13

A retains a private key-free proxy locator and reads bounded torrent bodies through an explicitly
qualified Prowlarr instance; B treats search links as public HTTPS; C implements magnet metadata
bootstrap before any torrent-body path.

| Criterion | Weight | A: qualified fixed proxy | B: public HTTPS assumption | C: magnet bootstrap first |
|---|---:|---|---|---|
| Match the actual search API | 50 | 5 — proxy path retained | 1 — search URLs are rewritten | 5 — relevant but different native protocol |
| Preserve independent VPN/source qualification | 30 | 5 — mandatory qualified instance observation | 2 — client VPN does not qualify Prowlarr egress | 4 — new stopped metadata phase needed |
| Reuse current admitted-bytes pipeline | 20 | 4 — feeds existing metainfo admission | 4 — existing fetch but incompatible locator | 1 — additional bootstrap lifecycle |
| Total /500 | 100 | **480** | 190 | 390 |

Moving ten points from implementation to qualification gives A 490, B 170, C 420.
A continues the first concrete torrent/MP4 path; further analysis remains available. The private
locator must match the configured loopback origin and exact indexer download route, retain only
the opaque protected link and filename, and remove the API-key query parameter. It never becomes
a public source response. An independently qualified, fresh Prowlarr container/image/namespace
observation bound to that source is mandatory before and after the request; discovery config
and a successful local HTTP request alone are insufficient. Native qualification construction
remains milestone 3 and no permissive observer or live service is added here.

HTTP redirects, including magnets, are refused. Only bounded torrent-body responses proceed to
existing exact info-hash/layout/tracker admission. A bounded candidate fallback can skip sources
without a supported locator or whose bytes are unavailable; it never falls back after uncertain
registration. Qualification/cancellation and fresh source evidence are checked immediately before
IO and after real underlying work drains. This completes the torrent-body acquisition adapter,
not magnet metadata support or qualification of the owner's installed sources.

Primary mapping verified: `DownloadMappingService.ConvertToProxyLink` base64url-encodes a protected
link and generates `/{id}/download?apikey=...&link=...&file=...`; the protected query token is not
a literal `prowlarr://` URL. Source: https://github.com/Prowlarr/Prowlarr/blob/develop/src/NzbDrone.Core/Download/DownloadMappingService.cs.


## Prowlarr torrent-body acquisition checkpoint — 2026-12-13

- Baseline `cdb123a`, same issue/branch. Added canonical private locator capture to Prowlarr discovery and optional server-only candidate JSON. Only the exact configured origin/indexer proxy route, one protected base64url token and one bounded filename survive; the API-key query value is discarded. Existing route/log tests now retain a real supported private path and prove it stays absent from public status and events. No database migration or browser contract change is required.
- Added `createProwlarrMetainfoReader`, implementing the movie runtime's selected-metainfo port. It resolves fresh exact candidate evidence, requires independently qualified source/proxy/VPN observations before and after HTTP, captures scalar proof values against mutation, checks current fetch permission and key expiry, uses header-only authentication and refuses all redirects. The private twenty-second read caps output at 2 MiB and 4,096 chunks, checks declared length/type/encoding and retains its occupied slot through actual uncooperative fetch/body cleanup after cancellation. No native qualification observer/default is created or activated by this adapter.
- Source preparation can filter unsupported locators and try at most three deterministically ranked candidates while metainfo is unavailable. Every scoped predicate is revoked at settlement; source/target/demand evidence is rechecked after IO. Once registration is attempted, uncertainty never triggers fallback or redispatch. Three old ranking expectations initially assumed one unavailable attempt; they now explicitly assert the complete deterministic fallback order and revoked permits. The native uncertainty assertions remain intact.
- The complete generated-MP4 integration journey now uses this real bounded HTTP reader and real private candidate repository before original hash/layout/tracker admission, stopped registration, cache retrieval, actual media/French-caption inspection and authenticated HLS. Only Prowlarr HTTP, native qualification, transfer and physical edges are synthetic; no real Prowlarr instance, provider or VPN was contacted.
- PASS: `FFMPEG_IT=1 mise x -- pnpm exec vitest run apps/server/src/discover apps/server/src/retrieval apps/server/src/playback` — 52 files, 903 tests. PASS: server TypeScript and changed-file ESLint/Prettier, whitespace checks; intact staged hooks run with the local commit. Cases include malformed/foreign/key-bearing locators, private status/logs, missing/stale/drifting authority, expired key, locator changes, oversized/truncated/encoded/redirect responses, cancellation/private drain, scalar proof mutation, fallback bounds and no fallback after uncertain registration. Earlier failing results are superseded by this final run.
- This implements the torrent-body acquisition path of milestone 2 locally. HTTPS/magnet redirects and magnet-only metadata bootstrap remain unsupported. The actual independently qualified Prowlarr source/VPN observer, authority/grant construction, cold readonly native supervision and application startup remain in milestone 3. No configured source or staging availability claim follows from local fixtures. Full signed gate, other Python/Go suites, actual image/runtime/physical qualification and browser/deployed acceptance remain NOT RUN; there was no push/PR/merge/deployment or adversarial review.
- Next: construct the mandatory native authority and Prowlarr instance/egress qualification for this exact supported path, reconcile finite grants, compose readonly/writable startup phases and wire `index.ts` without permissive proof defaults. Preserve explicit refusal for magnet-only sources and qualify a supported torrent-body source before claiming first-film staging readiness.


## Expiring scheduler grant design — 2026-12-13

Milestone 3 needs real scheduler authority before startup wiring. A persists finite grants in
the private application ledger; B duplicates planning in a new native RPC protocol; C uses a
permanent configured native rate as permission.

| Criterion | Weight | A: private finite ledger | B: duplicate RPC planner | C: permanent cap |
|---|---:|---|---|---|
| Exact current source and cache epoch | 40 | 5 — joins the existing actual ledger | 4 — another binding protocol | 3 — source callback only |
| Expiry and conservative aggregate budget | 40 | 5 — transactional bound and native expiry | 4 — duplicated planning state | 0 — stale permission; excluded |
| Integrate existing serial scheduler | 20 | 4 — explicit renew after reconciliation | 2 — extra protocol and persistence | 5 — simple but excluded |
| Total /500 | 100 | **480** | 360 | 220 — excluded |

Moving ten points from integration to budget gives A 490, B 380, C 170 (excluded).
A continues the activation milestone; further analysis remains available. Pending native writes
retain max(previous observed rate, requested rate); only confirmed readback lowers that bound.
The complete stable plan renews confirmed grants for at most 30 seconds; unsupported/expired/
unconfirmed work cannot renew itself. Native inspection independently joins actual source,
cache identity/epoch and the fixed operator ceiling. Expiry withdraws starts and is visible to
the existing native supervisor even without application traffic. Stop remains ownership-gated.
No physical/all-writer/VPN qualification is inferred from this ledger and no listener or runtime
is activated by adding it. Actual policy construction and readonly-phase startup still follow.

## Expiring scheduler grant checkpoint — 2026-12-13

- Baseline `ca69b54`, same issue and branch. Generated Drizzle migration `0017_retrieval-rate-grant` adds the private per-generation grant ledger. `RateGrantRepository` binds actual accepted attempts, current cache identity/epoch and authorized demand; immediate transactions retain old observed bounds during pending reductions, enforce the aggregate fixed ceiling, and renew only a complete confirmed nonexpired plan for 30 seconds. Fresh confirmed pause releases a bound; a mere paused observation cannot clear an uncertain pending write.
- `MovieRetrievalEngine` publishes before native control, settles only exact readback, and reconciles confirmed pauses under the retained operation pin. The scheduler renews a stable successful cycle without replaying transfer commands; failed inventory or uncertain work cannot renew. The composed movie runtime now requires an explicit payload ceiling and uses the real ledger. `index.ts` remains inactive.
- `NativeRateGrantInspector` reads the real private WAL-aware SQLite ledger between actual source/pin/descriptor observations, validates finite lifetimes and independent aggregate ceiling, and supplies zero authority for missing/expired grants. Native rate/start writes recheck the grant immediately before the one-shot private operation. Existing native supervision sees expiry without application traffic; ownership-gated stop remains available. This is scheduling intent, not physical, all-writer, image or VPN qualification.
- Added a real cross-language integration: the TypeScript repository writes the same SQLite WAL read by the Python inspector, and actual authenticated Unix-socket control performs rate/start/stop with exact settlement. Native client/kernel policy boundaries remain synthetic. Added repository, engine, scheduler and native refusal/expiry/conservative-budget cases; registered the module and tests in the existing local retrieval checks.
- PASS: consolidated Discover/retrieval/playback suite with generated-media FFmpeg integration — 54 files, 913 tests. PASS: native grant/control/source/socket/registration/preparation/relocation/promotion suite — 223 tests. PASS: server TypeScript; changed-file ESLint/Prettier; Ruff formatting/lint and strict mypy for the modified native modules/actor; whitespace check. Earlier intermediate test failures recorded in the working session were corrected before these final runs. The full signed gate and other component suites remain NOT RUN.
- Milestone 3 is still incomplete: independently qualified native authority and Prowlarr instance/egress construction, cold readonly/writable startup supervision, process lifetime coupling and application activation remain. No actual provider, Docker lifecycle, VPN, privileged storage, Pi/SSH, browser QA or deployment was exercised. No push, PR, merge or adversarial review was performed. The next implementation is phase-specific native startup composition; operator physical/image/source qualification remains a separate required boundary before a staging candidate.

## Readonly startup supervision design — 2026-12-13

A adds a concrete readonly observer to the existing native service; B starts a second registration
socket and hands it off after promotion; C disables supervision until the first promotion.

| Criterion | Weight | A: phase-specific observer | B: separate sockets | C: delayed supervision |
|---|---:|---|---|---|
| Continuous exact-client withdrawal | 50 | 5 — same lifecycle latch | 3 — ownership handoff required | 0 — missing before promotion |
| Preserve source and writable gates | 30 | 5 — typed readonly network/view only | 5 — separate but same checks | 1 — gap before promotion |
| Existing serialized controller reuse | 20 | 5 — same lock and history | 2 — second listener and drain | 4 — short but excluded |
| Total /500 | 100 | **500** | 340 | 110 — excluded |

Moving ten points from reuse to withdrawal gives A 500, B 350, C 70 (excluded). A continues the
accepted activation plan; further analysis remains available. The readonly inspector binds an
operator-configured inspection identity to the actual tracked writer, immutable guard profile,
readonly mount and independently reviewed exported network policy. Its source-shaped inspection
binding supplies process selectors only: it is never registered, admitted, or treated as source,
cache, physical or rate authority. No synthesized/default binding is constructed.

The native service derives phase from actual private promotion history under the existing lock:
no promotion requires this concrete readonly inspector, completed promotion keeps the existing
writable controller, and incomplete/conflicting history refuses and withdraws. Writer incarnation
is checked before and after the network/view observation. No listener activation, process launch,
new provider, qualification default or automatic retry is added by this observer. Startup wiring
must supply independently qualified expectations; no matching recorded image/policy means refusal.

## Readonly startup supervision checkpoint — 2026-12-13

- Baseline `ea28925`, same issue/branch. Added concrete `ReadonlyRuntimeInspector`: actual tracked writer PID/start observations bracket guarded readonly view and exported network-policy comparison. Fixed inspection selectors grant no source/cache/rate authority; no synthetic binding is constructed. Configuration requires the same immutable guard profile on the real view reader and the identical writer instance used by the socket service.
- Native socket supervision now derives phase from actual private promotion history under the existing lifecycle lock. No promotion requires the concrete readonly inspector; pending dispatch/relocation/promotion refuses and withdraws; completed promotion uses the existing writable/source/grant controller without readonly fallback. The existing unavailable latch, serialized operations and owned-client withdrawal remain active. No launch, listener or application activation was added.
- Tests exercise opening and closing an actual Unix socket before any registration/promotion, exact-client withdrawal, wrong/mutating process identity, guard-profile mismatch, writable mount, network drift, credential expiry, deadline and uncertain transitions. A completed-promotion integration uses the actual writable runtime/quota/source/controller readers and proves readonly supervision is never substituted. An initial fixture insert omitted required promotion-journal fields; corrected before final validation.
- PASS: consolidated native readonly/grant/control/source/socket/registration/preparation/relocation/promotion/view/network/launch/writable-runtime suites — 464 tests. PASS: consolidated Discover/retrieval/playback with generated-media FFmpeg integration — 54 files, 913 tests. PASS: Ruff lint/format, strict mypy on changed native modules, Mermaid Markdown formatting and whitespace checks. New module/tests are included in existing retrieval checks. Full signed gate, images, actual source/physical/VPN qualification, browser QA and deployment remain NOT RUN.
- Local readonly supervision is complete; milestone 3 remains incomplete. Concrete independent policy/physical authority construction, process-death coupling, Prowlarr instance/egress qualification and application activation still block a staging candidate. The existing discovery installation is not itself proof of a configured supported torrent-body source. Source configuration facts have been requested from the owner while independent preparation continues. No real Docker lifecycle, VPN, privileged storage, Pi/SSH, push/PR/merge or adversarial review occurred.

## Staging qualification preparation hold — 2026-12-13

- Owner reply: no staging Prowlarr indexer is currently confirmed. No real supported torrent-body source can therefore be claimed. Magnet redirects remain unsupported; discovery provisioning alone does not establish a working source.
- Prepared ignored evidence under `data/build-artifacts/313-staging-readiness/`: exact three-script quota experiment archive from `823419ea587cc9839a4aa1363d3a3f5d0b24311d`, per-file SHA-256 manifest, unprivileged ordinary/guarded plans and operator README. Archive SHA-256: `e265c13e47d8d727b696f0403e387ced3dd1684d2d40421ec79f838fddb39572`. This is a qualification source package, not an immutable runtime image or a staging release.
- PASS: system Python loaded the supplemental process-local seccomp filter in its isolated child invocation and emitted the guarded plan with `runtime_authorized: false`; no image/mount/quota experiment was run. PASS: 96 guard/qualification synthetic and unprivileged child tests. This is separate from the 464 native and 913 TypeScript tests above; it does not prove actual project quota enforcement.
- The next physical qualification action is the already prepared `--run-disposable --guarded` operator experiment, using one fresh 256 MiB image and private mount/empty network namespaces. The exact chosen-host privileged experiment still needs owner approval under `docs/testing/cache-quota-qualification.md`; prior unguarded approval is not reused as a guarded-run override. Existing storage, sources, VPN, Docker and staging remain untouched. Its success would qualify only that fixture/host, not the actual Pi/container/all-writer installation.
- No staging candidate is declared. Native independent authority/physical/source construction, external process-death coupling and application activation remain unfinished; qualifying the guarded enforcement contract can change that construction and must not be replaced with asserted booleans. Continue from `823419e`, preserve every worktree/evidence directory, then construct the qualified startup path and complete artifact/operator acceptance before requesting any concrete staging replacement.

## Guarded disposable quota result — 2026-12-13

- Owner ran the approved guarded command locally after the agent's noninteractive sudo attempt was refused. Reported fixture `/var/tmp/pctv-quota-2i3vuhdh`, UUID `3d583652-1081-4553-837b-3341a013f502`, `guard: supplemental-seccomp`, `qualification_only: true`, `runtime_authorized: false`, `unmounted: true`.
- PASS (operator-supplied report): writes/preallocation/files/directories made positive progress then returned EDQUOT (122); project retag, outside writes and clearing inheritance were denied. The 4 MiB open/unlinked payload remained charged (4,210,688 bytes total) until descriptor close (16,384 bytes). Changed hard limit 8 MiB was observed; remount recovered the original 16 MiB/128-inode limits and UUID. Retain the fixture and all earlier evidence; no cleanup is authorized.
- This supersedes the guarded-run approval hold for this exact local experiment only. It does not qualify the actual Pi, container helper/image, real project/binds, all writers or external lifetime. No runtime is enabled by the report.

## Pre-promotion quota read design — 2026-12-13

The existing fixed quota GET helper requires a writable mount. Actual startup needs the kernel
limits before the one-way promotion, so writable-only inspection cannot construct that gate.

| Criterion | Weight | A: separate fixed readonly role | B: privileged host reader | C: promote before reading |
|---|---:|---|---|---|
| Observe the required pre-promotion phase | 40 | 5 — strict readonly mount | 4 — host identity transport needed | 0 — wrong order; excluded |
| Preserve finite privilege and fixed paths | 40 | 5 — same exact-client GET-only boundary | 1 — host quota capability | 2 — existing helper but gap |
| Reuse actual parser and validation | 20 | 4 — shared implementation, distinct role | 3 — another transport | 5 — little code but excluded |
| Total /500 | 100 | **480** | 260 | 180 — excluded |

Moving ten points from reuse to privilege gives A 490, B 240, C 150 (excluded). A continues the
accepted startup plan; further analysis remains available. The new immutable helper role must
require readonly kernel topology, use only GET quota operations, bind a fresh request UUID and
recheck identities/expiry. Existing writable reads keep their strict phase. Python brackets both
with actual typed views and the tracked incarnation. Neither returned reading is enforcement or
all-writer authority; the operator's fixture report cannot be reused as image qualification.

## Pre-promotion quota read checkpoint — 2026-12-13

- Baseline `d826de6`, same issue/branch. Added a distinct immutable `quota-readonly` Go build role and `/usr/local/bin/client-quota-readonly`. Its fixed GET-only interface cannot remount or change quota/project state. Shared validation now checks the phase selected by the binary role: the new role requires readonly topology; existing `quota-read` still requires writable topology. Both bind canonical fresh UUID requests, descriptors/namespaces/project and expiry before/after the GET. Added inactive candidate tags `5.3.0-guard.5`; deployed/runtime pins and entrypoints remain unchanged.
- `ClientQuotaReader(readonly=True)` requires the actual typed readonly observer and matching immutable guard profile, brackets the fixed helper with the settled tracked incarnation and accepts only exact canonical inspection receipts. `ReadonlyPreparationInspector` composes actual accepted source/pin/epoch, readonly runtime/network and two finite quota readings before promotion. It checks retained reservations, owner ceiling and sampled volume reserve, unchanged limit/project/device/source/writer identities and total operation deadline. The common quota-limit validation is shared with the existing writable inspector. No observation becomes physical/all-writer enforcement authority.
- PASS: 484 consolidated native tests including new before-promotion measurement, quota drift/unlimited, pin/barrier/epoch loss and deadline cases, alongside the existing socket/registration/relocation/promotion/readers. PASS: Go 1.27.4 formatting/vet/tests and the pinned Docker `guard-check` build (aggregate coverage gate passed); Hadolint on the changed Dockerfile. PASS: strict mypy and Ruff on changed Python. The initial local socket run was sandbox-refused and the Go dependency fetch lacked network access; both were rerun with approved tool escalation and passed. No tests were waived.
- PASS: final consolidated Discover/retrieval/playback regression with generated-media FFmpeg integration — 54 files, 913 tests.
- PASS: cross-compilation of the new fixed helper to statically linked Linux ARM64. Preserved binary and SHA-256 metadata under ignored `data/build-artifacts/313-staging-readiness/`. ARM64 execution, full runtime image build/scans and actual Pi/helper/container qualification remain NOT RUN. The Docker operation built the pure-check builder target only; no actual client, gateway, provider, VPN or staging service was started or modified. No privileged experiment beyond the owner-reported approved local fixture was executed.
- Preserved the operator-supplied guarded report as `operator-guarded-report.json` in that evidence directory and updated the qualification protocol's current status. This result is independent from any future native policy/physical authority record. The staging candidate remains blocked by actual native authority/process lifetime/Prowlarr qualification construction and application startup activation, then exact ARM64 artifact/operator acceptance. No push, PR, merge, deployed/browser acceptance or adversarial review occurred. Continue the accepted milestone 3 without substituting asserted proof flags; no further approval is needed for authorized local implementation.

## Native authority composition design — 2026-12-13

Composing the actual provider revealed an ordering conflict: strict readonly supervision rejects
pending intents, while promotion/relocation recheck their observation provider after recording
an owned intent. Reusing the supervisory path would prevent every first transition.

| Criterion | Weight | A: separate measurement entrypoint | B: relax supervision globally | C: skip post-intent measurement |
|---|---:|---|---|---|
| Keep uncertain history blocked after restart | 50 | 5 — supervisory path unchanged | 0 — silently admits uncertain state | 4 — journal checks retained |
| Fresh concrete checks before private mutation | 30 | 5 — readers remain active under controller lock | 4 — reads but unsafe startup | 0 — measurements become stale |
| Reuse existing controllers without new permission | 20 | 5 — observation only; journals own write permits | 4 — short but unsafe | 3 — short but incomplete |
| Total /500 | 100 | **500** | 200 — excluded | 260 — excluded |

Moving ten points from reuse to freshness gives A 500, B 200 (excluded), C 230 (excluded).
A continues the accepted authority construction; further analysis remains available. The new
preparation-only entrypoint observes the actual tracked readonly process/image/mount/network
without treating a pending intent as permission. It returns measurements only. Strict native
supervision still rejects all pending history and withdraws. Controllers retain original
write-ahead, one-shot foreground and uncertainty/replay gates, including their own exact intent.
Concrete authority construction must consume those readers and keep independent physical,
all-writer and process-lifetime qualification as required external facts, never inferred from
the disposable fixture or replaced with default boolean grants.

## Native authority and authenticated service checkpoint — 2026-12-13

- Baseline `f71d397`, same issue/branch. Added `NativeAuthorityProvider`, deriving registration/promotion/control facts from the actual typed readonly/preparation/writable runtime readers, fixed private credentials and complete native/application source history. Current writer/profile/root/project, oldest observation and bounded total work are checked. Other jobs require completed exact relocation plus actual accepted cache identity/epoch/barrier; unknown/unallocated/uncertain rows refuse. Foreign jobs are skipped only for their exact completed provider-retirement binding and matching positively retired writer anchor, not a standalone completion marker.
- Added `create_native_control_service`, assembling actual stopped registration, relocation, promotion, control, authenticated registration/preparation bridges, shared source inspector, finite SQLite rate grants and strict readonly/writable supervision. It opens no listener and starts no process. Independent physical/all-writer/lifetime/source/rate qualification remains a REQUIRED trusted reader (`NativeEnforcementObservation`); its output is bound to the measured incarnation/profile/root/project and checked fresh. No production implementation of that reader, record auto-approval or boolean fallback is provided. The local disposable quota report cannot grant real installation authority.
- Fixed the concrete composition ordering conflict. New preparation-only measurement entrypoints can observe an owned in-flight transition without supplying a write grant. Writable readback may inspect the exact journaled pending promotion project/origin; ordinary writable reads and supervision still require completed promotion. The invoking controller alone retains exact-intent ownership, one-shot genuine foreground settlement and restart uncertainty/replay exclusion. A completed mount observation cannot settle/replay a lost promotion.
- Integration exercises actual provider/readers/credentials/native history/controllers through authenticated exchanges: cold readonly supervision, completed-location reconciliation, first genuine promotion, repeated lookup without another helper mutation, writable control read with actual finite-grant inspection, and exact-client withdrawal when independent lifetime qualification is lost. Native client/kernel and independent enforcement policy remain explicitly synthetic boundaries; application SQLite/files, source descriptors, reader/controller/journal logic and authentication are real.
- Added 32 focused authority tests: missing/expired/drifting qualification, writer/profile/root/project/clock mismatch, current credentials, unknown/malformed/noncanonical/over-budget/foreign/uncertain inventory, exact old retirement exclusion, loss of a live operation pin, unavailable barriers and constructor requirements. Targeted coverage: 99% including branches; the sole uncovered line is the defensive typed factory argument guard, not an untested runtime permission path. Coverage exposed SQLite fixture connections left open by transaction-only contexts; replaced those new test contexts with explicit close plus transaction. Final focused run passed with no warnings. Registered module/tests/coverage in existing retrieval checks.
- PASS: strict mypy on new/changed production modules; Ruff lint/format and documentation formatting/whitespace. PASS: Discover/retrieval/playback generated-media regression — 54 files, 913 tests. PASS: final consolidated native suites — 516 tests, no warnings. Full signed gate, other component suites, runtime image builds/scans, actual enforcement/source/VPN/ARM64 qualification and deployed/browser acceptance remain NOT RUN. No real client, provider, VPN, privileged storage, Pi/SSH, push/PR/merge/deployment or adversarial review occurred.
- Remaining milestone 3: implement the REQUIRED production enforcement reader and external process-death coupling, qualify/construct the Prowlarr instance/egress observer, complete native inventory/physical-reservation operational edges, then activate the composed runtime in application startup. `index.ts` remains inactive. Source configuration is still unconfirmed/absent per owner. Milestone 4 remains complete local/image/ARM64/operator acceptance and a concrete approved staging replacement. No new approval is needed for authorized local implementation; preserve all worktrees and evidence.


## Prowlarr configuration research — 2026-12-13

- Owner requested Internet/GitHub research while continuing #313. Read official Servarr quick-start/indexer/settings documents through the web and Context7, plus upstream SearchController, NewznabController, CardigannParser and the TPB definition. No provider or running instance was contacted. The code pins Prowlarr 3.1.0.5792; current upstream findings are not qualification of that artifact or of live source availability.
- Added `deploy/local-discovery/prowlarr-acquisition-setup.md`: operator indexer setup, direct-API versus application-sync/download-client responsibility, key handling, Redirect/torrent-body constraints, proxy tags, actual PopCornTV metadata/origin requirements and staged acceptance evidence. The setup direction matrix recommends a separate acquisition instance (460/500 versus controller migration 360 and direct client submission 240/excluded); it is a proposal, not applied provisioning or a new approved egress configuration.
- Verified two concrete integration blockers. The #327 controller enforces empty indexers/clients/apps and the network has no external path; adding a provider there can make its verification withdraw services. PopCornTV accepts only loopback HTTP origins, so host administration access or a Docker DNS URL does not establish the application's container reachability or VPN proxy qualification. Preserve the empty installation and construct the separate acquisition boundary before using real-source settings.
- TPB's current upstream definition extracts an info hash with no torrent-file download field; Cardigann derives a public magnet. Newznab download handling may redirect magnets even with Redirect disabled. Therefore adding TPB is not sufficient for the current torrent-body-only PopCornTV path; magnet metadata acquisition remains an explicit implementation gap. No claim is made about TPB's current remote availability or the pinned instance's definition snapshot.
- Updated the older source-search threat-model wording to link the already implemented private locator capture; search itself still fetches no source. This is documentation/research only; no new API, source/backend change or production configuration is introduced. Existing native service checkpoint `d4b9cbf` and its 516 native/913 TypeScript results remain the implementation baseline; those tests were not rerun for prose. Continue the production enforcement/lifetime/Prowlarr observer and startup work without assuming UI configuration supplies native authority.

- Documentation verification: one top-level guide heading, 3 local guide references resolved, added README/spec targets exist and `git diff --check` passes. Markdown is explicitly excluded by the repository Prettier configuration, so its successful invocation is not claimed as a Markdown lint pass. No runtime tests were added or rerun for this prose-only change.

## External lifetime withdrawal design — 2026-12-13

Native authority cannot infer external lifetime from quota readings. Official systemd/Docker
research confirmed slice/scoped dependency propagation, but unit start-limit counters can be
lost during garbage collection. Current upstream runc uses delegated transient scopes; the actual
daemon/scope stop policy still needs independent qualification. No host/unit/daemon was queried
or changed by that research.

| Criterion | Weight | A: fixed root cgroup withdrawal role | B: dependency-only scope shutdown | C: native-process cleanup only |
|---|---:|---|---|---|
| Exact recursive writer withdrawal after native death | 40 | 5 — kernel operation on pinned owned group | 4 — depends on effective scope stop policy | 1 — process is already dead |
| Reject stale or aliased withdrawal targets | 30 | 5 — boot/device/inode/generation binding | 3 — unit identity without an explicit retained kernel descriptor | 1 — caller identity disappears with process |
| Reuse current Docker/kernel contract | 20 | 4 — existing dedicated parent and cgroup v2 | 5 — built-in units, target behavior unqualified | 5 — existing cleanup but excluded |
| Privileged surface | 10 | 3 — one fixed bounded root operation | 5 — no new helper executable | 5 — no new helper but excluded |
| Total /500 | 100 | **460** | 400 | 220 — excluded |

Moving twenty points from reuse to privileged surface gives A 440, B 400, C 220 (excluded).
Scores are engineering judgments, not proof of target behavior. B remains the fallback if actual
scope policies satisfy the same withdrawal/admission contract without a new helper. Further
analysis remains available. A constructs the missing bounded primitive; neither A nor rendering
unit dependencies authorizes installation, privileged execution or a positive lifetime grant.

The root-only withdrawal role accepts only a UUID-derived generation token, never a caller path,
PID, arbitrary command or client selector. A root-owned, non-writable metadata file binds the
installation/storage/client, current boot and the already provisioned parent device/inode. The
parent must be the exact cgroup-v2 root/path, no symlinks or writable aliases. Open a retained
no-follow directory, validate `domain`, issue one fixed `cgroup.kill` write and require actual
`populated=0` within a finite wait. Missing parent, stale identity or uncertain kernel outcome
refuses; no absence-based tombstone, SQLite mutation, provider retirement or cache-release grant.

Construction uses synthetic filesystem/kernel boundaries only. The default CLI is a plan;
withdrawal requires real UID/EUID 0 and an explicit flag. New systemd-compatible generation names
stay below the owner's 64-character tool-name limit; old writer anchors remain readable, with no
implicit migration. Future native unit admission must use a root-owned consumed-once latch, not
start limiting alone, and the actual unit/scope/helper/image/late-command behavior must be
operator-qualified before the production enforcement reader can report lifetime qualification.

Primary sources checked: https://www.freedesktop.org/software/systemd/man/latest/systemd.unit.html,
https://www.freedesktop.org/software/systemd/man/latest/systemd.resource-control.html,
https://docs.docker.com/reference/cli/dockerd/#cgroup-parent,
https://github.com/opencontainers/cgroups/blob/main/systemd/v2.go,
https://docs.kernel.org/admin-guide/cgroup-v2.html. These are upstream contracts, not actual host
acceptance or an authorization to stop any existing container.


## Fixed external withdrawal role checkpoint — 2026-12-13

- Baseline `83b89e5`, same issue/branch. Added standalone `retrieval_lifetime.py`: default read-only plan; explicit root-only withdrawal accepts one canonical UUID4 token, derives a fixed systemd hierarchy and reads a root-owned bounded canonical ownership record. No arbitrary path/PID/command, Docker operation, quota setter, credential, app-state mutation or qualification default exists.
- Actual production implementation walks no-follow directory descriptors, checks current boot/mount/cgroup namespaces against process 1, exact cgroup-v2 root/mount device, root ownership/non-writability, retained parent device/inode and domain type. It refuses to kill its own subtree. One fixed `cgroup.kill` write is followed by bounded `populated=0` observation and path/namespace/boot rechecks. Missing groups and uncertain outcomes refuse; positive emptiness grants neither runtime authorization nor cache retirement. It does not prevent later admission by itself.
- Added strict support for shorter generation slice names in `WriterAnchor`, retaining every old anchor format without automatic migration. Added the [sequence diagram](../diagrams/on-demand-retrieval/02-sequence-external-withdrawal.md), [fixed-role contract](../../../deploy/local-retrieval/external-writer-withdrawal.md), and registration in existing Ruff/mypy/pytest/coverage/local-gate source lists.
- PASS: 58 focused synthetic tests; 99% targeted coverage including branches (uncovered script-entry line and nonmatching mount-row continuation). Happy path uses actual temporary descriptor/file I/O; only root identity/ownership, proc/cgroup fixtures and clock are substituted. Covered malformed/duplicate/oversized/non-ASCII/wrong-type records, stale boot/device/inode, links/hard links/FIFO/writable ancestors, missing/duplicate/subtree/legacy mounts, namespace mismatch, self-targeting, threaded groups, malformed events, short writes, live-tree timeout, parent replacement and post-write boot change. The first run exposed fixture directories inheriting group-write permissions; corrected fixture permissions rather than weakening the production ownership rule.
- PASS: consolidated native regression — **610 tests**, no warnings. PASS: Ruff lint/format, strict mypy and whitespace. The isolated default CLI prints only a plan. TypeScript/Go/runtime images/full signed gate/deployed browser were not rerun for this Python-only role. Prior TypeScript/Go evidence remains historical and separate.
- No privileged role execution, cgroup mutation, unit installation, real client/provider/VPN, Pi/SSH, push/PR/merge or deployment occurred. The root-owned immutable installation/provisioning, external service wiring, consumed-once admission latch, real target qualification and production enforcement reader remain incomplete. Application startup remains inactive; no staging candidate is claimed. Next: construct the fixed external admission/service package and couple its measured state to the production reader, then continue source-instance/egress composition and application startup.


## Single-use native admission design — 2026-12-14

The owner requested continued implementation. Extend the fixed root role with admission
consumption, without installing or starting anything. The root-provisioned ownership record and
an identical explicit permit under `/run/retrieval-native-GENERATION/admit.json` must match the
current boot, fixed generation and host kernel namespace/mount facts. It deliberately does not
require the future dependent writer slice to exist: native startup must precede that slice.
Actual empty-parent, quota and no-adoption checks stay in the separately qualified client launch.
Admission creates a permanent `consumed` directory atomically and synchronizes its parent before
acknowledging. Any failure after creation retains that marker.
No code removes or rearms it; even service garbage collection cannot undo it.

| Criterion | Weight | A: exclusive mkdir marker | B: unlink permit | C: systemd start limiter |
|---|---:|---|---|---|
| Exactly one concurrent winner | 40 | 5 — kernel exclusive creation | 4 — unlink needs retained identity care | 2 — not a durable generation admission |
| Preserve refusal after uncertainty | 30 | 5 — marker survives incomplete acknowledgement | 3 — permit absence loses explicit intent | 1 — garbage collection can clear counters |
| Auditable retained owner intent | 20 | 5 — permit and consumption retained | 2 — intent removed | 2 — transient counter |
| Privileged surface | 10 | 4 — one fixed directory creation and fsync | 5 — one unlink | 5 — built-in only |
| Total /500 | 100 | **490** | 340 | 200 — excluded |

Moving twenty points from auditable intent to privileged surface gives A 470, B 400, C 260
(excluded). A is recommended. Further analysis remains available. The admission consumes owner
intent to start a native supervisor, not authority to download. Current native/source/physical/rate
checks remain mandatory, and real external unit/late-daemon behavior remains unqualified.


## Single-use native admission checkpoint — 2026-12-14

- Baseline `a17afe7`, same issue/branch. Added `consume_admission` and a mutually exclusive fixed `--consume-admission GENERATION` CLI. Real/effective root, canonical generation/ownership, the identical explicit root-owned no-follow permit, current boot and process-1 mount/cgroup namespace checks precede exclusive `consumed` directory creation. Parent fsync and ownership/permit/boot readback precede acknowledgement. Any existing marker refuses, regardless of type; failures after creation leave it intact. No reset/rearm/repair exists.
- The operation permits only native startup and returns acquisition/cache-retirement authorization false. It neither needs nor creates the dependent writer slice, starts/adopts/stops clients, changes cgroups, writes application state nor supplies enforcement facts. Empty-parent/no-adoption/physical/rate/source checks remain separate actual client-launch requirements. This avoids an ordering deadlock between native admission and a slice ordered after native startup.
- Added 23 focused admission cases, including 16 concurrent attempts with exactly one winner, repeated/restarted invocation, all preexisting marker types, missing/mismatched/aliased/writable permits, stale boot, fsync uncertainty, owner-record/permit/boot changes during acknowledgement, absent future slice, no adoption of an existing populated group, and categorical CLI results. Extended lifetime module targeted coverage remains **99% including branches**; 81 lifetime cases / 117 with the legacy writer suite. No host namespace, cgroup or root identity was actually modified; those kernel/privilege boundaries remain synthetic.
- PASS: **633 consolidated native tests**, no warnings. PASS: Ruff lint/format, strict mypy and whitespace. Updated the fixed-role contract and sequence diagram. Current systemd documentation confirms fatal pre-start checks and post-stop execution on startup failure, and the full-privilege executable prefix; no service configuration was created from those upstream semantics. Target systemd/daemon behavior and a fixed immutable installed package remain unqualified.
- No privileged role execution, service installation, actual provider/client/VPN/Pi/SSH, push/PR/merge/deployment or adversarial review occurred. Full signed gate, images/ARM64 and deployed/browser acceptance remain NOT RUN. The production enforcement reader, complete native service/one-shot wiring, source-instance/egress observer and application startup remain incomplete; no staging candidate. Continue the fixed external service/provisioning package and measured enforcement composition, preserving every prior worktree and evidence directory.


## Fixed lifetime service package design — 2026-12-14

Owner requested completion of the remaining integration. Reuse the standalone root role and new
writer hierarchy; construct an offline, content-addressed package containing that exact role,
the native-service lifetime drop-in and the dependent writer slice. This package never installs,
reloads or starts services. The existing required production enforcement reader is not replaced
by package presence. Base native service/entrypoint and actual target qualification remain explicit.

| Criterion | Weight | A: fixed drop-in plus owned slice | B: new generic service manager | C: native-process cleanup only |
|---|---:|---|---|---|
| Reuse exact bounded roles | 40 | 5 — fixed consume/withdraw CLI | 2 — new root command routing | 1 — caller dies |
| External stop/start ordering | 30 | 4 — native hooks plus BindsTo/After | 4 — possible but duplicated | 1 — no external coupling |
| Scope and implementation effort | 20 | 5 — offline renderer, no installer | 1 — additional lifecycle subsystem | 5 — short but insufficient |
| Privileged surface | 10 | 4 — root exceptions only for two fixed roles | 1 — generic manager authority | 5 — no helper |
| Total /500 | 100 | **460** | 230 | 220 — excluded |

Moving twenty points from reuse to privileged surface gives A 440, B 210, C 300 (excluded).
A is recommended. Further analysis remains available. The native drop-in fixes UID/GID 1000,
system.slice placement, no restart and control-group stopping, resets pre/post command lists to
exact isolated-Python fixed-role commands, and bounds stop time. The writer slice BindsTo/After
that exact native generation; no root path or shell command comes from the caller. The package
must not overwrite an existing deployment. Actual unit load/properties, Docker scope behavior,
late commands and independently verified base/native/helper artifacts remain target acceptance.


## Internet Archive trial selection and compatibility — 2026-12-14

- Owner selected Internet Archive, not yet configured, and *Night of the Living Dead* (1968). Keep this source/film choice; do not revert to TPB or assume a live indexer. Explained the conventional Radarr/Sonarr chain and the accepted PopCornTV custom-engine replacement; no architecture replacement was authorized by that explanatory question.
- Read upstream `internetarchive.yml` and CardigannParser. The definition has an actual archive torrent locator and optional `btih`, no IMDb mapping, and `.torrent-only` clears the exported hash. Current PopCornTV discovery requires exact IMDb and v1 hash, so configuration alone is insufficient. A title-only fallback is not implemented or authorized; explicit verified identity association remains required.
- Owner-authorized bounded public catalogue research: the initial guessed identifier did not resolve; catalogue search found matching 1968 entries. The MPEG item's actual JSON metadata lists 110 files, multiple video derivatives, subtitles/artwork/metadata and a 31,719-byte advertised archive torrent, with no IMDb/TMDB metadata fields. The torrent itself was not read; do not infer its layout from the catalogue. No payload, torrent, tracker, peer, client, VPN or service configuration occurred. The first display truncated the catalogue; corrected retained evidence to preserve the full count and all non-thumbnail entries. Evidence: ignored `internet-archive-catalogue.json`.
- Single-file v1 admission, archive identity/size semantics and French media/caption conformity remain real compatibility checks, not assumed pass. Preserve source/film selection while resolving the actual adapter path; application startup and staging replacement remain pending.


## Offline lifetime service package checkpoint — 2026-12-14

- Baseline `9bc76a7`, same issue/branch. Added `retrieval_service.py`, an offline deterministic builder for the exact standalone helper, generation native-service lifetime drop-in and bound writer slice. Individual hashes and a canonical package hash bind content, root-relative paths, read-only installation modes and explicit unmet requirements. Default CLI is a plan; package CLI prints JSON only. No installer, root command selector, main native bootstrap or default runtime authority is supplied.
- Native drop-in fixes UID/GID 1000, system.slice, no restart and control-group stop; pre/post command lists are replaced with the exact two fixed isolated-Python privileged roles. Writer BindsTo/After the same native generation. Existing base/native startup, root ownership/provisioning and actual loaded service policy still require independent implementation/qualification. The fragment does not manufacture the missing base ExecStart.
- PASS: 16 new tests, including actual offline systemd 259.9 parser verification under a temporary root with generators disabled. The valid graph passes and an injected cycle fails, so the semantic check does not merely compare rendered strings. Executable placeholders/base unit are explicitly synthetic and never executed. Package tests cover determinism/digest scope, no file publication, bounded helper source failures, canonical generation and absence of caller-controlled commands/paths. New module coverage: 94% including branches; uncovered lines are defensive impossible name-length guard and script-entry line.
- Initial combined regression passed 649 tests but surfaced eight ResourceWarnings from older test SQLite transaction-only contexts. Fixed all five such contexts in the affected quota/readonly/socket fixtures with explicit close plus transaction. Final combined regression: **649 PASS, no warnings**. Ruff lint/format, strict production mypy, whitespace and offline valid/cyclic parser checks PASS. An initial import-order lint error was corrected. No checks were weakened, warnings suppressed or runtime behavior changed by the fixture repair.
- Prepared ignored `lifetime-service-package.json`, digest `3d4e831a47a26c8dc74cdc992db65ccacda5fde57033d1dde70a75473b73f78d`, with three reviewable files and runtime authorization false. This ephemeral trial generation is not an owned deployment and must not be installed as one. Existing catalogue/quota/image evidence remains separate and preserved.
- No unit installation/reload/start, privileged helper/cgroup execution, native client/real provider acquisition, tunnel, Pi/SSH, push/PR/merge/deployment or adversarial review occurred. Read-only public Internet Archive catalogue research is recorded separately above. Full signed gate, other component suites, images/ARM64 and deployed/browser acceptance were NOT RUN. Production enforcement reader, actual native base/bootstrap/loaded-policy observation, source-instance/egress/identity compatibility and application startup remain incomplete. No staging candidate; continue the actual service/bootstrap and measured enforcement composition without converting package presence into qualification.


## Native service lifecycle design — 2026-12-14

Owner retained the custom engine and requested continued implementation. Add the actual main-thread
service lifecycle around the existing concrete authenticated server/controller. This closes signal,
request admission, serialized drain and exit handling before configuration/bootstrap composition.
Keep required enforcement/source qualification separate; no CLI may fabricate those readers.

| Criterion | Weight | A: bounded main-thread request loop | B: server thread plus shutdown coordination | C: shutdown inside serve_forever signal handler |
|---|---:|---|---|---|
| Avoid signal/shutdown deadlock | 40 | 5 — latch only, close outside handlers | 4 — valid with additional coordination | 0 — same-thread shutdown can deadlock |
| Retain accepted operation until drain | 30 | 5 — existing serialized handler finishes | 4 — thread join/drain ordering required | 1 — blocking/reentrant handler |
| Simplicity | 20 | 4 — explicit poll and supervision | 2 — extra thread lifecycle | 5 — short but unsafe |
| Reuse concrete server/controller | 10 | 4 — handle_request plus existing supervisor | 5 — serve_forever | 5 — existing API misused |
| Total /500 | 100 | **470** | 370 | 180 — excluded |

Moving twenty points from simplicity to reuse gives A 470, B 430, C 180 (excluded). A is
recommended; further analysis remains available. Signal handlers only latch quiescence. New
requests refuse immediately, already authenticated dispatched work keeps its existing bounded
completion semantics, and descriptor/socket close occurs after the handler drains. Qualification
loss exits with refusal after withdrawal; no unhealthy listener is retained indefinitely. Failed
withdrawal cannot report a clean service stop. Prior handlers restore even on startup failure.
No services, clients, VPN or privileged storage are started while implementing synthetic tests.


### Native assembly implementation scope

The same lifecycle module now constructs all actual readers/controllers from an explicit frozen
`NativeRuntimeConfiguration`: one installation/database/socket, exact inspection binding, guard
and network policy, expiring credential and physical/rate limits. Its sole existing independent
enforcement reader remains mandatory. Exact-client withdrawal permission is independent of
health and cannot target another client; per-job network binding can change source/attempt only
within the configured installation/client/storage/namespace. This is actual component assembly,
not a generated inspection source, policy approval or production configuration loader.


## Native assembly and process lifecycle checkpoint — 2026-12-14

- Baseline `6bc0354`, same issue/branch. Added `NativeRuntimeConfiguration` and `compose_native_service`, assembling concrete writer, readonly/writable view/network, accepted source/pin, physical quota measurement, preparation, native authority, finite grants and authenticated registration/control from one explicit frozen configuration. Trusted enforcement remains mandatory with no default, generated source binding or boolean approval. Construction performs no client command, file/socket publication, credential creation or schema change. Foreign installation/client/storage/namespace expectations and foreign-client withdrawal refuse.
- Added `run_native_service`: main-thread UID-1000 process lifecycle around the actual private server, bounded polling and periodic supervision, SIGTERM/SIGINT quiescence, accepted-operation drain, owned-writer withdrawal and exact socket close. New requests are latched unavailable without I/O/locks in the signal handler. Supervision loss exits with refusal; uncertain withdrawal cannot report a clean stop. Prior handlers restore on every exit. Signals during initial/periodic supervision drain normally rather than being misreported as a health failure. Stale endpoints remain untouched.
- Added 24 targeted tests using actual isolated process signals, authenticated Unix IPC, files, SQLite journals and composed domain classes. Only existing OS/client/independent enforcement boundaries are synthetic. Exercises normal TERM/INT, signals during startup/health checks, accepted authenticated read during termination, startup/ready/health/withdrawal failure, handler restoration, retained app writer barriers, no stale-socket adoption, no early deletion/reopening, wrong thread, invalid configuration, exact network rebinding, first promotion and withdrawal on lifetime-proof loss. The actual configured assembly is used by the child actors. Targeted coverage: **98% including branches**, uncovered typed argument guard and default ready logging line.
- The first targeted run found two missing fixture parent directories; fixed fixtures. Full assembly testing exposed an incorrect test executor route for the fixed HTTP guard; corrected the OS-boundary router. Added a signal-during-supervision case and fixed the real normal-stop/health-failure race. Strict fixture type-checking exposed older test-only dynamic dataclass replacement/export typing: made the malformed network fixture explicit, replaced finite authority booleans with typed fields, imported the database context from its defining module and expressed the shared signed-request fixture's structural contract. No checks/assertions were removed, suppressed or weakened.
- PASS: **673 consolidated native tests**, no warnings. PASS: Ruff lint/format, strict mypy on new/changed production and actor/test entrypoints, whitespace. Registered module/actor/tests/coverage with existing retrieval/local-gate lists. No unchanged TypeScript/Go, full signed gate, images/ARM64 or deployed/browser checks were rerun. No real service, client, provider, VPN, cgroup mutation, Pi/SSH, privileged installation, push/PR/merge/deployment or adversarial review occurred.
- Remaining first-block work: trusted operator configuration loading, actual production enforcement/loaded-lifetime observation, and immutable native base/bootstrap/provisioning. The runnable lifecycle and concrete assembly are implemented; no production deployment CLI substitutes fixture callbacks for the missing trusted reader. Remaining motor/source integration includes inventory/reservation/retirement transports, application startup and Internet Archive identity/layout/media compatibility. No staging candidate. Preserve all prior evidence/worktrees; continue configuration and measured enforcement before activation.

## Operator configuration boundary — 2026-12-14

Weights: integrity 50, generation binding 30, simplicity 20. A fixed root-owned file
(5/5/4, 480) reuses the lifetime descriptor walk. B inherited environment (2/2/5, 260)
has no independent ownership check. C caller-selected protected file (5/3/3, 400)
adds selection and replay risk. Moving ten points from integrity to simplicity keeps A first.

```mermaid
sequenceDiagram
    Native->>Lifetime: Resolve generation and read ownership
    Native->>Operator file: Read bounded private configuration
    Native->>Native: Validate scope, credential and profiles
    Native->>Assembly: Configuration only, enforcement still required
```

The loader reads /etc/popcorntv/retrieval-native/GENERATION.json (root:1000, 0440,
single link, at most 256 KiB). The lifetime record must be readable by the service and
match the installation, storage and client. Both paths use the retained no-follow descriptor
walk. The operator document uses compact sorted ASCII JSON with a final newline, kind
`popcorntv-native-config-v3`, generation and the NativeRuntimeConfiguration fields.
Paths are canonical absolute strings. Credential key is lowercase hex. Network policy
lines are arrays. The network binding is derived from inspection_binding and never duplicated.
The document contains private credentials and must stay outside the repository.

This supplies expectations only. The caller must independently verify loaded service state,
writer enforcement and target qualification before granting authority. No boot entry point,
live configuration, image qualification or staging deployment is implied.

Validation passed with 125 configuration, lifecycle and lifetime tests, including 20 loader cases
and 95% branch-inclusive loader coverage. Ruff and strict mypy passed for both new files.
Ownership was simulated on temporary files. No system configuration changed.

## Live lifetime observation — 2026-12-14

Weights: evidence 50, drift detection 30, simplicity 20. A kernel plus manager plus
installed artifacts (5/5/3, 460) covers three independent surfaces. B disk alone
(1/1/5, 180) misses loaded overrides. C manager alone (3/3/4, 320) misses replaced
helpers and stale admission. Moving ten points from evidence to simplicity keeps A first.

```mermaid
sequenceDiagram
    Observer->>Kernel: Check boot, writer anchor and consumed permit
    Observer->>Filesystem: Compare protected installed package bytes
    Observer->>Manager: Read native PID and writer dependencies
    Observer->>Kernel: Recheck generation and marker identity
```

The live reader compares the generation with a validated writer anchor and checks the
current process cgroup, boot, namespaces, writer domain, active unfrozen population,
record, matching permit and protected spent marker. It compares all three installed
artifacts before and after bounded manager reads. The manager must report the current
main process, expected service settings, fragment and drop-in paths, active units,
writer dependency and ordering, with no pending reload. Missing or duplicate properties
refuse. The result is a package digest only. This snapshot cannot prove future withdrawal,
the exact effective hook commands, the native base executable or independent target
qualification. A production caller must still check these before activation.

Passed 122 local tests including 21 new cases with synthetic manager, ownership and
kernel state, real file operations and no host lifecycle calls. The new reader reached
100% branch-inclusive coverage. Ruff and strict mypy passed. The existing lifetime
fixture now patches the same os module directly to avoid implicit re-export typing errors.

## Native activation boundary — 2026-12-14

Weights: coverage 50, freshness 30, simplicity 20. A recheck at strict readonly
supervision and shared authority evaluation (5/5/4, 480) covers both phases.
B startup only (2/1/5, 230) misses drift. C every process read (5/5/1, 420)
duplicates manager calls inside the same control deadline. Moving ten points from
simplicity to coverage keeps A first.

```mermaid
sequenceDiagram
    Startup->>Loader: Load generation and reviewed package digest
    Startup->>Service: Compose and run with mandatory independent reader
    Service->>Observer: Verify tracked writer on readonly supervision
    Service->>Observer: Recheck before each authority decision
    Observer-->>Service: Match digest or refuse
```

The operator file requires lifetime_package_digest (lowercase SHA-256 from the
independently reviewed generation package). No v1 fallback or automatic pinning.
run_configured_generation loads the fixed file, composes the readers and enters the
existing runner on the provisioned socket. The composed service always compares
the active package with this pin during strict readonly writer supervision and each
shared registration, promotion and writable control qualification. A prepared
generation with no active writer cannot prove a populated writer slice and retains
the existing bootstrap semantics. The lower-level inspection API remains usable
for isolated measurements. Withdrawal stays independent of this check.

The production enforcement reader remains a required argument. Target quota and
all-writer qualification, effective hook commands and immutable base provisioning
still need independent evidence. These tests do not activate retrieval or install units.

Passed 164 tests across seven suites, Ruff lint and formatting, and strict mypy on
all changed Python files. Tests exercise real local process and socket lifecycle
with synthetic enforcement and system state. Failed or mismatched lifetime reads
prevent writable promotion. Drift in either active phase fences the writer.

## Writer census and quota limits — 2026-12-14

Weights: drift detection 50, compatibility 30, simplicity 20. A fixed generation
limits and exact process census (5/4/4, 450) detects stable changes between calls.
B bounds and populated flag (1/5/5, 300) miss other writers. C first-use learning
(2/4/3, 280) can adopt a changed baseline. Moving ten points from drift to simplicity
keeps A first.

```mermaid
sequenceDiagram
    Runtime->>Quota: Compare both readings to generation hard limits
    Runtime->>Lifetime: Pass settled PID and start ticks
    Lifetime->>Kernel: Check sole Docker scope and process before and after manager reads
```

The v3 operator file also requires hard_bytes (positive multiple of 1024 within
owner_limit_bytes) and hard_inodes (at least minimum_inodes). Both native runtime
readers check both hard limits on every quota reading. Existing device, project,
usage, soft limit, reservation and volume checks still apply. The inspection-only
APIs can still measure unqualified installations without a generation pin.

Live observation now accepts the measured writer incarnation. At both ends of the
manager observation, the writer slice must have no direct processes and exactly
one descendant, the expected Docker scope. That scope must be a domain with no
children and exactly the tracked process. The process cgroup and start ticks must
match, and the scope inode must remain stable. Threads of that process are allowed.
Transient helper processes must exit before these checks. This is a snapshot inside
the writer slice. It cannot establish that no external process can write to the
same mount, that every thread has the intended filter, or that the kernel enforces
the configured limits on the deployed image. Independent qualification remains mandatory.

Passed 221 tests across nine local suites, including synthetic quota changes,
extra processes, replaced Docker scopes and reused process IDs. The 29 lifetime
cases passed again after a context-manager style correction. Ruff and strict
mypy passed on all seven changed Python files. No live client or host mutation.

## Movie reservation boundary — 2026-12-14

Weights: bound correctness 50, deployability 30, simplicity 20. A qualified per-volume
unit and worst-case per-generation overhead (5/4/4, 450) binds the supported size
range and storage. B logical size alone (1/5/5, 300) omits physical overhead.
C entire project quota per job (5/1/5, 380) prevents concurrent reservations.
Moving ten points from deployability to simplicity keeps A first.

```mermaid
sequenceDiagram
    MovieRuntime->>CacheFiles: Match retained root identity and volume block size
    Engine->>Reservation: Round accepted payload and add qualified overhead
    Engine->>Cache: Admit within owner and project limits
    Engine->>Reservation: Recheck recovered promises before control
```

MovieRuntime now uses the retained cache descriptor to match device, inode and
filesystem block size. The deployment must supply the matching storage ID, project
hard limit, maximum supported payload and worst-case generation overhead. Rounded
payload plus this overhead is charged per generation. Shared-root headroom remains
separate. Cache recovery and engine binding refuse undersized promises. Startup
does not learn a profile from live state. The fixture numbers are synthetic.

Passed 434 tests across 24 retrieval files with FFMPEG_IT=1, including the existing
authenticated video, audio, caption and corruption journey using the new reservation
path. Server type checking passed. Discovery, transfer, inventory and retirement
are still simulated in this journey. No deployment measurements, real film, or
server entrypoint activation. Next integration work is native inventory and confirmed
retirement with the actual application startup path.

## Complete inventory transport — 2026-12-14

Weights: completeness 50, bounded work 30, reuse 20. A signed digest of sorted
selectors plus native full-list comparison (5/5/4, 480) covers empty and populated
clients without a variable-size request. B individual reads (1/2/5, 210) cannot
detect an unexpected job when empty. C sending all jobs (5/3/4, 420) grows the
frame and parses private selectors. Moving ten points from bounded work to reuse
keeps A first.

```mermaid
sequenceDiagram
    Engine->>Socket: Authenticated v4 inventory digest
    Socket->>Authority: Match client and settled native jobs under lock
    Authority->>Client: Check preferences and two complete unfiltered lists
    Authority->>Authority: Recheck history, phase and freshness
    Socket-->>Engine: Bound digest and observation time or unavailable
```

The private v4 inventory operation compares a SHA-256 digest of canonical binding
objects in attempt order. At most 129 jobs fit the native authority budget. The
request cannot supply a command, rate or destination. Under the lifecycle lock,
the native service joins all dispatches to completed relocations and accepted
application sources, preserving existing retirement exclusions. It checks the
configured readonly scope for an empty inventory and writable authority for
allocated work. Both unfiltered client lists must exactly match all references,
attempt tags and payload paths. Changed history, unknown jobs, stale observations,
missing metadata or invalid client policy cannot return a positive result.

The TypeScript adapter uses the existing serialized authenticated socket. The
cross-language test uses the composed native actor with real private journals,
local IPC and simulated kernel, enforcement and client HTTP. No external
provider, live client, VPN or Pi was used. This adds the inventory adapter to
createNativeMovieTransports. The application entrypoint still needs activation
and a confirmed retirement adapter. Actual target latency within the five-second
freshness budget remains unqualified.

Passed 166 Python tests, strict mypy, Ruff, ESLint and server type checking.
The concurrent server run had one unconfirmed stop in native-rate-grant.
The isolated retry and all 435 server retrieval tests in serial passed with
unchanged timeouts and assertions. The intermittent cause is unconfirmed.

## Terminal cache proof — 2026-12-14

Weights: finality 50, compatibility 30, simplicity 20. A fresh observation after
explicit single-client retirement and preserved configuration (5/3/4, 420) reuses
the durable rotation and removal barriers. B paused or absent job (0/5/5, 250)
cannot prove closed descriptors. C automatic client destruction from the socket
(3/1/2, 220) expands destructive authority. Moving ten points from finality to
compatibility keeps A first. A is limited to one dedicated retired client.

```mermaid
sequenceDiagram
    Operator->>Journal: Explicitly archive a retired single-job writer
    Cache->>Native: Read terminal proof for the claimed generation
    Native->>Journal: Match retired dispatch, relocation, archive and writer
    Native->>Kernel: Reobserve empty writer parent and daemon identity
    Native-->>Cache: Authenticated exact receipt or unavailable
    Cache->>Cache: Recheck epoch, intent, pins and file identities before release
```

The v5 read_retirement operation is read-only. It requires the complete transfer
selector, exact generation directory and payload device/inodes, retired dispatch,
completed relocation, matching archived configuration, durable positive container
removal and fresh daemon and empty-parent checks. An interrupted registration
cannot use the cache path. A relocated generation cannot use the unaccepted
registration receipt. Old receipts cannot substitute for a fresh signed reply.

The operator-only archive_cache_transfer path requires an explicitly retired
dedicated client and independent eviction, alias and archive permissions. It
preserves the configuration inode and commits the dispatch retirement and
provider rotation barrier together. It never removes a client from a socket
request. The runtime cannot retire a job from a shared active client. The
operator lifecycle, production permit source and fresh client provisioning
remain outside this adapter.

The cross-language test uses a real temporary payload, application migrations,
SQLite writer barrier, durable eviction intent and native journal. It rejects
wrong inode and source selectors, checks that observation preserves the bytes,
then resumes eviction through RetrievalCache, the private socket and quarantine.
The test verifies payload removal and transactional release of the generation,
writer barrier and eviction intent. Only synthetic daemon, kernel and operator
permissions are used. No live container, staging storage or real media changed.

Passed 141 native tests and 436 server retrieval tests in serial with FFMPEG_IT=1.
Strict mypy, Ruff lint and format, server type checking, ESLint, Prettier and
whitespace checks passed. The server entrypoint remains inactive.

## Server activation — 2026-12-14

Weights: controlled access 45, integration 35, simplicity 20. A explicit opt-in,
protected configuration and live native inventory (5/5/4, 480) uses the application
lifecycle and scheduler. B automatic activation from discovery settings (1/3/5,
250) lacks independent authority. C separate demo server (4/1/3, 275) bypasses
normal profile and session handling. Moving ten points from access to simplicity
keeps A first.

```mermaid
sequenceDiagram
    Server->>App: Supply private configuration only when enabled
    App->>Runtime: Recover cache and inspect authenticated inventory
    App->>Scheduler: Attach explicit adult policy and runtime
    Runtime->>Scheduler: Recheck live authorized interest
    Runtime->>Native: Require independent source observation before acquisition
    App->>Runtime: Drain before closing file handles
```

Local checkpoint. The server opened an authenticated socket to a synthetic native
service, confirmed empty inventory, denied an unlisted profile without creating a
target and persisted an allowed request (202). The proxy observer is injected in
the fixture only. No live transfer, proxy qualification or deployment took place.
The retrieval and configuration suites passed 507 tests including the generated
FFmpeg journey. Four native suites passed 138 tests.

## Internet Archive identity binding

Weights are identity integrity 50, compatibility 35 and simplicity 15.
A private verified mapping (5/4/4, 450) binds the exact item and payload.
B title matching (1/4/5, 265) conflates editions.
C requiring provider IMDb (5/0/5, 325) excludes the chosen indexer.
Moving ten points from compatibility to simplicity keeps A first.

The optional private `archiveMovie` record identifies one movie by `tmdbId` and
`imdbId`. Set `indexerId` to the Internet Archive instance, `identifier` to the
exact archive item and `searchTitle` to its original search title. Obtain
`infoHash` (lowercase v1 hex) and `payloadBytes` from independently verified
metainfo. Never substitute catalogue size or the hash of the entire torrent file.
The proxy route remains mandatory and registration verifies the returned bytes.
The [indexer definition](https://github.com/Prowlarr/Indexers/blob/master/definitions/v11/internetarchive.yml)
and [release response](https://github.com/Prowlarr/Prowlarr/blob/develop/src/Prowlarr.Api.V1/Search/ReleaseResource.cs)
were checked against synthetic discovery cases. No actual film binding was provisioned.

## Archive file selection

Weights are exact identity 45, byte verification 40 and simplicity 15.
A exact pinned path with aligned pieces and declared zero padding (5/5/4, 485)
isolates the selected video. B largest file (1/4/5, 280) selects the MPEG.
C full bundle (5/3/1, 360) requires all adjacent files. Moving ten points from
verification to simplicity keeps A first.

The public [metainfo](https://archive.org/download/NightOfTheLivingDead-MPEG/NightOfTheLivingDead-MPEG_archive.torrent)
was inspected offline. Its 31,719 bytes have SHA-256
`327fab1e3da98c2cfc30aa794e1c0e8f175f91e8d7274fcd072407f755bbfc50`.
The v1 info hash is `a282c6d3f6603ab49dd52b00086ea032b2698abb`.
The 22 entries total 2,923,429,888 bytes including padding. The selected
`NightOfTheLivingDead.mp4` starts at byte 77,594,624 and spans pieces 37–322
(zero based). The file occupies 598,512,838 bytes. The last piece includes
1,272,634 zero bytes. The selector matched the actual metadata offline.
Synthetic reads checked corruption and excluded padding from playback.
Native registration and client observation still require a single payload.
No media, tracker, peer, caption or codec qualification occurred.

## Stopped file priorities

Weights are payload isolation 50, compatibility 30 and simplicity 20.
A disable all siblings in one stopped write and read back (5/5/4, 480)
uses client file IDs. B one write per sibling (4/5/2, 390) adds intermediate
states. C ignore siblings during playback (0/4/5, 220) still downloads them.
Moving ten points from isolation to simplicity keeps A first.

The actual 31,719-byte metainfo passed offline admission and filtered-envelope
readmission with the selected 286-piece layout. The [file priority API](https://github.com/qbittorrent/wiki/blob/master/WebUI-API-%28qBittorrent-5.0%29.md)
was exercised against synthetic HTTP responses with a real dispatch journal,
including nonconsecutive file IDs, failed priority readback, overlap, missing
files, resume-state rejection, padding and no replay. The pinned client still
requires isolated verification of its NoSubfolder paths, file list, priorities
and piece ranges. No live transfer or staging operation was performed.

## Isolated client acceptance

Weights are isolation 50, real wire coverage 35 and simplicity 15.
A disposable networkless pinned client (5/5/4, 485) exercises actual file priorities.
B a mock (5/1/5, 360) cannot confirm protocol semantics. C a connected client
(1/5/2, 255) introduces unnecessary peers. Moving ten points from isolation
to simplicity keeps A first.

The networkless qBittorrent 5.3.0 test passed on the pinned local LinuxServer
image. Reproduce with `PCTV_ARCHIVE_CLIENT_IT=1 python -m pytest -q scripts/tests/test_archive_client_integration.py`
in the project environment with Docker and the image already present. The
disposable non-root container uses temporary memory filesystems, no network,
no published port and no host mounts.

The actual stopped registration controller accepted the synthetic three-file
torrent, excluded both siblings, renamed the MP4 to payload and observed the
single selected piece with three padding bytes. The client confirmed stoppedDL
and zero downloaded bytes. Login returned HTTP 204. The upload helper now checks
the cookie value length outside the Alpine regex. The structured add result
must match the bound v1 hash and exactly one successful addition.

The test substitutes the operator authority, VPN preference check and guard
executables. It does not qualify the production image, tunnel, payload writes,
peer transfer, media playback or ARM64 staging.

## Selective transfer experiment

Weights are isolation 45, coverage 40 and simplicity 15. Two disposable clients
on a dedicated internal bridge (5/5/4, 485) exercise actual registration and
piece selection. Mocking the peer (5/2/5, 380) cannot verify client behavior.
An external source (1/4/2, 235) adds uncontrolled dependencies. Shifting ten
points from coverage to simplicity leaves the internal bridge first.

Run the isolated tests with `PCTV_ARCHIVE_TRANSFER_IT=1 PCTV_ARCHIVE_CLIENT_IT=1 python -m pytest -qs scripts/tests/test_archive_client_integration.py`.
The transfer uses two pinned disposable qBittorrent clients on a unique internal
Docker network, with no external tracker, host mount or published port. It
generates an 18-second fast-start video. The real stopped registration controller
selects and renames the MP4. The test drives rate, start and peer injection
directly, with synthetic authority and without production VPN, quota or browser
orchestration. The clients and network are removed on exit.

Two runs decoded an identical first raw frame from 802,816 and 507,904 bytes
respectively. Each prefix passed its v1 piece checks and the target still lacked
pieces after decoding. All 239 selected pieces arrived and the 3,905,478-byte
payload matched the generated MP4 byte for byte. Both siblings retained zero
priority and zero progress. The test records the prefix at observation time,
not a minimum playback threshold.

At the registration fallback upload cap of 1 byte/s, no contiguous piece
arrived within the test deadline. Raising only the seed's download limit did
not resolve the stall. Both successes used a test-only target upload allowance
of 16,384 bytes/s and a download limit of 262,144 bytes/s. The application
still needs an authorized running upload budget and readback before live
qualification. No user media, external provider, tunnel or staging was used.

## Peer upload budget

Weights are confirmed limits 45, transfer viability 40 and simplicity 15.
A fixed 16 KiB/s per torrent at stopped registration with readback (5/5/5, 500)
uses the measured isolated allowance without adding a write. B changing it
at start (5/5/2, 455) needs another journaled mutation. C retaining 1 byte/s
(5/1/5, 340) stalled in the isolated test. Moving ten points from simplicity
to viability keeps A first. The cap applies to all peer traffic subject to
qBittorrent's torrent upload limit, including potential payload uploads.

Both opt-in Docker tests passed with the receiver's test-only upload override
removed. The actual upload helper set the cap and both client responses confirmed
it. The decoder matched the first frame from 802,816 verified bytes before
completion. The selected MP4 matched all 3,905,478 bytes and the siblings stayed
at zero progress. The seed retains its separate fixture rate. The 265 native
regressions include missing, conflicting, unlimited and changed limits, stopped
registration refusal, stop availability and supervision withdrawal. No external
transfer, browser playback or staging deployment was exercised.

## Archive browser acceptance

Weights are transfer fidelity 45, player fidelity 40 and simplicity 15.
A an append-only verified prefix from the isolated archive transfer into the
existing browser experiment (5/4/4, 445) retains real selection and player
sessions. B a separate single-file browser run (2/4/5, 325) misses selection.
C a custom video page (5/1/5, 340) misses the application. Moving ten points
from player fidelity to simplicity keeps A first.

Build with `pnpm build`, then run
`PCTV_ARCHIVE_BROWSER_IT=1 python -m pytest -qs scripts/tests/test_archive_client_integration.py -k browser`
with the local Docker image, Chromium, FFmpeg and project dependencies available.
The isolated transfer pauses after prefetch. The built application opens the
selected video through a synthetic library record. Play resumes the transfer.
The bridge appends only verified contiguous target bytes to a temporary file.
The server's verified preparation stream checks the selected piece hashes and
tail padding again before feeding FFmpeg.

Chromium displayed an active French cue on the first frame 2,993 ms after Play
with 786,432 verified bytes. A separate qBittorrent read after that frame still
reported missing video pieces. Coverage reached 1,015,808 bytes while playing.
The 30-second clip ended normally. Both the received payload and the bridge file
matched the generated control. The authenticated HLS session closed normally.

This experiment uses known probe metadata and an early, complete synthetic
caption track. It substitutes the source adapter and local fixture orchestration.
Production retrieval still waits for complete inspection. No public peer, VPN,
staging or security test was involved.

## Production prefix admission

Weights are caption completeness 45, time to playback 40 and simplicity 15.
A prove every text-bearing sample inside a verified prefix and retain full
inspection as fallback (5/5/3, 470) preserves the caption requirement.
B always wait for EOF (5/1/5, 340) delays supported files. C trust a successful
partial extraction (1/5/5, 320) can omit later dialogue. Moving ten points from
time to simplicity keeps A first.

The authenticated movie runtime served a real H.264/AAC segment and French
WebVTT with about 60% of a synthetic MP4 on disk. A second cue near the end
prevented early admission until full delivery. Transfer observations were
simulated. The browser and live Archive source were not part of this test.
Local build and changed-file lint passed, as did 712 playback/retrieval tests
with FFmpeg enabled and 9 web coordinator/control tests.

## Movie sheet browser coverage

Weights are production path coverage 50, isolation 30 and simplicity 20.
A feed the existing movie runtime fixture from the private peer test (5/5/3,
460) exercises real routes with bounded inputs. B retain library playback
alone (1/5/5, 300) misses the sheet. C use a public source (5/0/1, 270)
requires external access. Moving ten points from coverage to simplicity
keeps A first.

After building the web and server packages, run
`PCTV_ARCHIVE_BROWSER_IT=1 PCTV_ARCHIVE_SHEET_IT=1 python -m pytest -qs scripts/tests/test_archive_client_integration.py -k browser`.
This mode opens Discover, selects the missing movie and waits for Play.
The first decoded frame observed with an active French cue came 1,294 ms
after clicking Play, excluding prefetch. The cache held 1,245,184 of
2,411,713 bytes. The target still reported missing pieces. Chromium played
the 30-second 720p clip to completion and session deletion returned 204.

Two isolated qBittorrent clients transfer the selected video. The bridge
copies their verified prefix into a temporary cache as it grows. The movie
runtime uses a single-file test descriptor for that video, simulated native
control and Prowlarr responses, seeded discovery and authenticated Fastify
injection. The actual inspector, transcoder, player and session routes run.
This does not qualify live indexer access or the staging deployment.

## Archive torrent-only response

Weights are identity integrity 50, compatibility 35 and simplicity 15.
A normalize only the literal empty hash before malformed input handling
(5/5/4, 485) preserves all pin checks. B keep rejecting empty hashes
(5/0/5, 325) drops the observed response. C ignore any invalid hash
(0/5/5, 250) hides contradictions. Moving ten points from compatibility
to simplicity keeps A first.

The [operator notes](../../../deploy/local-discovery/prowlarr-acquisition-setup.md#isolated-replay)
record the pinned Prowlarr replay and its limits. The upstream v11 definition
before fixture routing had SHA-256
`069370dddb84cb104dd836c1597a285b1152f1c7c212a4c72a79c5aee1564a6b`.
The empty-string regression failed before the change. All 267 discovery and
metainfo tests passed afterwards, including rejection of whitespace, oversized
and non-string identities. The server build and changed-file lint passed.

## Native acquisition proxy identity

Weights are live identity 45, policy continuity 40 and simplicity 15.
A verify the proxy process against the measured gateway and independent
enforcement record (5/5/3, 470) retains both checks. B return an independent
callback directly (2/4/5, 325) misses process changes. C trust Docker state
alone (4/0/4, 240) loses rate and source policy. Moving ten points from
identity to simplicity keeps A first.

The configured service now routes the source operation through the
[native provider](../../../deploy/local-retrieval/README.md#acquisition-proxy-observation).
The isolated Prowlarr replay used the actual Docker executor and host
process namespace reads before search and after the matching response.
The proxy process identity remained stable in the fixture server's
network namespace. The fixture had no external route. It did not qualify
a live VPN or supply a production enforcement reader.

325 Python tests and 15 TypeScript native transport tests passed.
Strict type checking passed on the 39 retrieval files checked.
A broader mypy run reported 538 errors in 13 unchanged scripts and tests.

## Local proxy listener

Weights are endpoint identity 50, compatibility 30 and simplicity 20.
A match the loopback listening socket to the direct proxy process
(5/4/4, 450) detects a different listener. B check only the namespace
(1/5/5, 300) cannot distinguish its services. C accept any container
descendant (3/5/2, 340) widens ownership. Shifting ten points from
identity to compatibility keeps A first.

The isolated Prowlarr replay retained the same IPv4 loopback listener
before and after the 31,719-byte response. 53 authority and 15 transport
tests passed. The test did not exercise external routing or bandwidth limits.

## Pi staging cache layout

Weights are isolation 45, atomic eviction 40 and simplicity 15.
A a single server transfer mount with a nested client-only downloads bind
(5/5/3, 470) keeps quarantine on the same mount and secrets outside it.
B two sibling binds (5/0/5, 300) break rename across mounts. C mounting
the installation (0/5/5, 275) exposes credentials. Moving ten points from
isolation to simplicity keeps A first. The legacy empty controller keeps
its separate downloads directory.

## Pi topology wiring — 2026-12-18

Step 4 of #313 (ADR-0050), unpushed checkpoint on `feat/313-progressive-playback`.

- Commits: `1d4bfeb` ADR-0050 and UML; `fc122af` lifetime package v2 with the engine files;
  `f7920df` engine installer; `5d5e7ec` Prowlarr image targets (AMD64 and ARM64); `b1c46a5` opt-in
  staging overlay and its guard; `d571de0` mypy fix in a branch test; `394118c` tracked lifecycle.
- Lifecycle decision (owner, MCDA): A "reuse by id" 440 / 500. Create once at installation, then
  `docker start` the recorded ids; the writer launch alone starts the client.
- Research finding applied: a Gluetun restart keeps its id but replaces its namespace, so running
  dependents lose their network. `start` refuses a running dependent on a stopped gateway and
  compares `/proc/<pid>/ns/net`, not ids.
- Validation: `just retrieval-check` 1704 passed, 90.41 %; `scripts/test-local-ci.py` 93 OK;
  gate mypy and ruff clean over every Python source. `just gate` not run yet.
- Not done: rebuild after use (the guarded creator refuses once the journal has history; owner
  decision needed); the ARM64 Gluetun pin refresh after the native Pi build (#483); Pi
  qualification (#509). Nothing was run against a real VPN file, tunnel, indexer or the Pi.
- Next action: pre-push review gate, then ask the owner before opening the PR.
