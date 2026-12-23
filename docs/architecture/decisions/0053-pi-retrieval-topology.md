# ADR-0053 — Pi retrieval topology: creators, projects, installation and ARM64 builds

The Pi runs retrieval as two separate Compose projects joined by an opt-in overlay, with the
acquisition Prowlarr made by a fixed creator, the engine code inside the lifetime digest, and
ARM64 images built and scanned natively on the Pi.

- Status: accepted by the owner 2026-12-18. The runtime layout was amended on 2026-12-22 and the life of
  the containers on 2026-12-23 (see [Amendment](#amendment-2026-12-23-containers-live-one-session)).
  Nothing here is qualified on the Pi.
- Date: 2026-12-18.
- Related: #313 step 4, #306, #509, ADR-0035, ADR-0036, ADR-0049,
  [deployment diagram](../diagrams/on-demand-retrieval/08-deployment-staging.md),
  [lifecycle sequence](../diagrams/on-demand-retrieval/02-sequence-pi-staging-lifecycle.md).

## Verified context

- The engine reaches Prowlarr with `docker exec -i` into the client, then `127.0.0.1`
  (`scripts/retrieval_search.py`), so Prowlarr shares the Gluetun namespace (ADR-0035, ADR-0049).
- The guarded client is created outside Compose by `docker create --network
  container:<gateway id>` with Compose labels (`scripts/retrieval_creation.py`); nothing calls it
  yet. The configurations bind its exact id.
- The current controller refuses an installation with dispatch history
  (`require_legacy_lifecycle`, `scripts/local_retrieval.py`).
- The lifetime check re-reads every package file at each measurement
  (`scripts/retrieval_native_lifetime.py`); the package lists only the units and the helper.
- The retrieval Dockerfiles run `RUN` steps on the target platform (no `BUILDPLATFORM`), so a PC
  build needs QEMU; the app image is already built and scanned natively on the Pi with pinned
  Trivy (`PROJECT_LOG.md`, 2026-11-23).
- Already decided elsewhere: a separate acquisition Prowlarr (acquisition guide, option A), no
  host port (ADR-0035), a native engine (ADR-0049 amendment), a guarded server image
  (`deploy/local-retrieval/README.md`).

## Decisions (MCDA, scores 0–5, totals /500)

### A — Acquisition Prowlarr container: fixed Python creator (A3)

| Criterion (weight) | A1 compose service | A2 separate project | A3 creator |
|---|---|---|---|
| Isolation, exact namespace (35) | 4 | 3 | 5 |
| Coherence with controller ownership (25) | 2 | 3 | 4 |
| Safety when the namespace is replaced (20) | 4 | 2 | 4 |
| Delivery simplicity (20) | 4 | 4 | 2 |
| **Total** | 350 | 300 | **395** |

Sensitivity: A1 leads only when simplicity weighs 40 (360 vs 345). Reason: a full `compose up`
can recreate the docker-created client and change the bound id.

### B — Relation of retrieval and staging: two projects, owner start order (B1)

| Criterion (weight) | B1 two projects | B2 one project | B3 staging under systemd |
|---|---|---|---|
| Isolation and ownership (35) | 5 | 2 | 4 |
| Fail-closed despite the socket dir lifetime (25) | 4 | 3 | 5 |
| Coherence with scripts and ADRs (20) | 5 | 1 | 2 |
| Operability (20) | 3 | 4 | 4 |
| **Total** | **435** | 245 | 385 |

Sensitivity: B1 still leads with fail-closed at 40 (430 vs 410). A variant with
`RuntimeDirectoryPreserve=yes` scored the same 435 and was not chosen: it changes the step-3 unit.

### C — Engine code on the Pi: installer plus every module in the lifetime package (C2)

| Criterion (weight) | C1 installer only | C2 installer + digest | C3 git checkout |
|---|---|---|---|
| Integrity measured at runtime (40) | 3 | 5 | 2 |
| Coherence with digest and fail-closed (25) | 3 | 4 | 2 |
| Reproducibility (20) | 4 | 4 | 3 |
| Simplicity (15) | 4 | 2 | 4 |
| **Total** | 335 | **410** | 250 |

Sensitivity: narrow; with simplicity at 35, C2 360 vs C1 350. The gain is against drift
(partial upgrade, wrong version), not a malicious root, which is out of scope.

### D — Retrieval ARM64 images: native build and scan on the Pi (D1)

| Criterion (weight) | D1 native on the Pi | D2 PC buildx driving the Pi | D3 QEMU on the PC |
|---|---|---|---|
| Supply chain (35) | 4 | 3 | 3 |
| Consistency with precedents (25) | 5 | 3 | 2 |
| Scan (20) | 4 | 5 | 5 |
| Load on the Pi (20) | 2 | 2 | 4 |
| **Total** | **385** | 320 | 335 |

Sensitivity: D3 leads when Pi load weighs 40 (350 vs 340). Staging is stopped during the build.

### F — Retrieval wiring in staging: opt-in overlay `compose.retrieval.yml` (F1)

| Criterion (weight) | F1 overlay | F2 edit `compose.yml` |
|---|---|---|
| Default-safe (40) | 5 | 2 |
| Reviewability (30) | 4 | 4 |
| Simplicity (30) | 3 | 5 |
| **Total** | **410** | 350 |

Sensitivity: F2 overtakes only when simplicity reaches about 50.

## Consequences

- New owner-run tools: an engine installer and a tracked retrieval lifecycle (gateway, client,
  Prowlarr in order, reverse stop, ordered rebuild). Tests double Docker, systemd and the
  filesystem.
- The installed engine keeps the repository layout under `/opt/popcorntv` (`scripts/`,
  `deploy/local-retrieval/`), so it reads its own installed `compose.json`, never a checkout.
- The lifetime package (v2) gains every engine module, `compose.json`, `probes.json` and the
  network helper; each code upgrade is a new generation.
- The server container runs `1000:1000` with read-only binds of `/run/popcorntv-retrieval` and of
  `retrieval-server.json` alone; mounting `/etc/popcorntv` as a directory is refused.
- An engine restart leaves the running server on a stale mount: it refuses until restarted.
- Amendment 2026-12-22 (#509, option A), superseded for the self-binds and the server writes by the next one: require a read-only host parent and
  [five writable self-binds](../../../deploy/local-retrieval/README.md#native-runtime-mounts).
  The server can write cache and quarantine. Its downloads view is read-only. Every
  writable alias of downloads requires a guarded process. Pi qualification remains open.
- Amendment 2026-12-23 (#566, option A): the server no longer writes retrieval files, so the
  `application` self-bind and its writable server bind are removed. Four self-binds remain. The
  engine creates each empty film file in `transfer/downloads` through a fixed helper of the guarded
  client ([sequence](../diagrams/on-demand-retrieval/02-sequence-film-file-creation.md)).
  Deleting a film on the Pi stays refused until the owner decides how it is done.

## Amendment 2026-12-23: containers live one session

The rule "create once, then reuse the exact ids" (option A, 2026-12-18) now holds for one retrieval
session, not for the whole installation (#564). A stopped engine, a crash or a reboot ends the
session: its journal and client can no longer be proven safe. The owner closes it, then starts a new
one with new containers. Installation identity, VPN file, password and Prowlarr settings are kept.

Decision and scores: [specification § 11](../specs/on-demand-retrieval.md#11-retrieval-session-564).
