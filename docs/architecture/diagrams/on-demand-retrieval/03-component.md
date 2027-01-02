# Component diagram — on-demand retrieval

The system view and process-guard detail identify retrieval boundaries and their dependencies.

> **Feature**: epic #306 redefined by #434
> **Related ADRs**: ADR-0028, ADR-0034, ADR-0043, ADR-0044, ADR-0047, ADR-0049

## Diagram

```mermaid
---
title: cmp — On-demand retrieval
---
flowchart LR
  subgraph Web ["apps/web"]
    Sheet["[component] Sheet + Play button"]
    Player["[component] Player"]
    Bell["[component] Bell"]
  end
  subgraph Shared ["packages/shared"]
    Rules["[component] Retrieval rules (pure): start buffer, version verdict"]
  end
  subgraph Server ["apps/server"]
    Routes["[component] Retrieval routes"]
    Sched["[component] Retrieval scheduler"]
    Cache["[component] Retrieval cache"]
    Sweep["[component] Deletion sweep"]
    SrcPort["[component] Source adapter"]
    Sessions["[component] Playback sessions"]
    Notif["[component] Notifications + channels"]
  end
  VPN[["[node] VPN namespace (#328)"]]
  Push[["Web Push service"]]
  Mail[["SMTP relay"]]

  Sheet -->|"HTTP /retrievals"| Routes
  Player -->|"HTTP /playback"| Sessions
  Bell -->|"HTTP /notifications"| Notif
  Routes --> Sched
  Sched --> Cache
  Sched --> SrcPort
  Sched --> Rules
  Sessions --> Cache
  Sweep --> Cache
  SrcPort -->|"only egress for retrieval"| VPN
  Notif -->|"egress"| Push
  Notif -->|"egress"| Mail
  Sheet --> Rules
```

## Responsibilities

- **Retrieval rules**: pure functions shared by server and web; no IO.
- **Scheduler**: priorities, quotas, bandwidth cap; the only component that talks to the source
  adapter.
- **Cache**: generations, verified ranges, reservations under the ceiling, eviction, leases.
- **Deletion sweep**: 6 h purge, 48 h deletion, favourite trim; serial timer.
- **Source adapter**: search and retrieval through the VPN namespace; replaceable by a test double
  (NFR-17); never sees a profile.
- **Notifications + channels**: bell (existing), Web Push and e-mail (slice 3).

Dependency rule: routes and sweep depend on the cache and the scheduler; nothing in
`packages/shared` imports the server; the source adapter is injected.

## Payload-process guard detail

Source: [implementation boundaries](../../specs/on-demand-retrieval.md#code-map),
[entrypoint decision and checkpoint](../../review-local/2026-12-08-feat-313-progressive-playback.md#payload-writer-entrypoint-design--2026-12-12).
This module-level view complements the system view above; it describes packaging and dependencies,
not an activated acquisition-to-playback runtime. Mermaid approximates UML component notation.

```mermaid
---
title: cmp — Payload process guard modules
---
flowchart LR
  Wire["[component] PrivateClientSession (payload and registration)"]
  Launcher["[component] Image startup and Docker healthcheck launcher"]
  subgraph Guard ["client-guard source; fixed roles in separate artifacts"]
    Private["[component] client-http / client-upload"]
    Startup["[component] client-init / server-init"]
    Health["[component] client-health / server-health"]
    Filter["[component] quotaFilter and sandbox preflight"]
    Exec["[component] fixedCommand and execFixed"]
  end
  Kernel["[component] Linux process sandbox"]
  Upload["[component] Image-owned retrieval-upload script"]
  Wire -.->|"runtime: exact CID, fixed binary, private stdin"| Private
  Launcher -.->|"runtime: fixed entrypoint"| Startup
  Launcher -.->|"runtime: fresh process; independent filter required"| Health
  Private --> Filter
  Startup --> Filter
  Health --> Filter
  Private --> Exec
  Startup --> Exec
  Health --> Exec
  Filter -.->|"runtime: inherited sandbox and supplemental TSYNC filter"| Kernel
  Exec -.->|"runtime: upload role only; validated attempt UUID"| Upload
```

- Roles are fixed at build time; none accepts a caller-selected executable, shell source or role.
- Server/media descendants inherit the startup filter. Fresh health/private execs install it independently.
- The finite root mount-transition helper is separate, never a payload writer and not an authority provider.
- The film creation helper is another separate root role. It creates one empty file and never promotes the view.
- Source search and torrent bodies do not use these roles: they go through `client-prowlarr-guard` and the search relay (see the engine view below).
- Actual native image/profile validation, physical quota and runtime inheritance qualification remain pending owner qualification on the Pi.


## Concrete writable runtime measurements

```mermaid
flowchart LR
  Native["[component] Native transfer controller"]
  Policy["[interface] Independent physical qualification and rate grant"]
  Runtime["[component] Writable runtime inspector (optional composition)"]
  Writer["[component] Actual settled writer incarnation"]
  Source["[component] Actual source and retained writer barrier"]
  Network["[component] Actual writable view and exported network policy"]
  Quota["[component] Fixed readonly quota transport"]
  Helper["[component] Finite root GET-only client helper"]
  Journal["[database] Completed native promotion policy and origin"]
  Native --> Policy
  Native --> Runtime
  Runtime --> Writer
  Runtime --> Source
  Runtime --> Network
  Runtime --> Quota
  Quota -->|"fresh exact identity, fixed helper only"| Helper
  Runtime --> Journal
```

The runtime inspector constructs its network comparator from a concrete writable-view reader;
application request proof objects are not accepted. Measurements bind the same immutable guarded
profile, settled PID/start ticks, original promotion, source generation and filesystem device.
Quota limits remain inspection-only. Concrete measurements strengthen the independently required
policy callback; they do not activate the application, create physical enforcement or grant rates.


## Native engine process, search relay and enforcement reader (amended 2026-12-18)

The single engine view: the engine exposes two sockets with independent credentials, and the production enforcement reader supplies
every authority boolean from a measurement. Source: [ADR-0049](../../decisions/0049-relay-prowlarr-through-the-native-socket.md)
and its amendment. Quota, all-writers and rate read False until the owner qualifies the Pi; the owner installs the unit.

```mermaid
---
title: cmp — Native engine, search relay and enforcement reader
---
flowchart LR
  subgraph Server ["apps/server"]
    Disc["[component] prowlarr-discovery + metainfo reader"]
    SearchTx["[component] native-search-transport (search key)"]
    CtlTx["[component] native control transport (control key)"]
  end
  subgraph Engine ["Native engine process (retrieval_native_main.py)"]
    Main["[component] Entrypoint: composition, signals, shutdown order"]
    Ctl["[component] Control socket service (control.sock)"]
    Srch["[component] NativeSearchServer (search.sock, v7)"]
    SrchSvc["[component] NativeSearchService + locator table"]
    Gw["[component] ProwlarrGateway"]
    Reader["[component] ProductionEnforcementReader"]
    Auth["[component] Authority provider and transfer controller"]
    Obs["[component] RegistrationNetworkInspector"]
  end
  subgraph Host ["Host evidence"]
    Qual[("[database] Qualification record (root, 0440)")]
    Proc[("[database] /proc mountinfo, cgroup, seccomp")]
  end
  subgraph Client ["Guarded client container"]
    QuotaHelp["[component] client-quota-readonly, client-quota-read (fixed helpers)"]
  end
  subgraph Vpn ["VPN namespace"]
    Guard["[component] client-prowlarr-guard (fixed binary in client image)"]
    Prowlarr["[component] Prowlarr"]
  end
  Disc --> SearchTx
  SearchTx -->|"v7: list_indexers, search, read_metainfo"| Srch
  CtlTx -->|"fixed transfer operations"| Ctl
  Main --> Ctl
  Main --> Srch
  Srch --> SrchSvc
  SrchSvc --> Gw
  Gw -->|"docker exec -i, key on stdin"| Guard
  Guard --> Prowlarr
  Gw -->|"before and after observation"| Obs
  Gw -->|"permit: source and lifetime facts"| Reader
  Ctl --> Auth
  Auth -->|"_qualify: read enforcement"| Reader
  Reader --> Qual
  Reader --> Proc
  Reader -->|"docker exec, exact client and observed view"| QuotaHelp
  Reader -->|"guard profile image id, binary presence, fresh observation"| Obs
```

- **Two credentials**: `control.sock` and `search.sock` use separate named frame keys from one
  configuration; rate limiting is per credential (D2).
- **Enforcement reader**: every boolean of `NativeEnforcementObservation` is measured. Unqualified
  quota, all-writers and rate read False: registration, promotion and control all refuse until
  the owner qualifies the Pi (fail-closed).
- **Quota**: a fixed helper reads the live limits through the observed client view, before or after
  promotion. The engine needs no quota capability on the host (#562).
- **`source_policy_enforced`** means the fixed guard binary in the exact client image, inside the
  namespace with the configured network profile fingerprint (D1). No proxy origin; `source` is
  always None in production.
- **Search relay**: the server never holds the Prowlarr key or a URL; torrent bodies are read by
  opaque locator, then admitted by the existing hash, geometry and tracker checks.
- **Shutdown**: search stops accepting and drains before control withdrawal (see the
  [withdrawal sequence](02-sequence-external-withdrawal.md)).

## Tracked retrieval lifecycle and installation on the Pi (#313 step 4, ADR-0053)

```mermaid
---
title: cmp — Tracked retrieval lifecycle and engine installation
---
flowchart LR
  subgraph Owner ["Owner-run tools on the Pi (root unless stated)"]
    Inst["[component] Engine installer (verified archive to /opt/popcorntv)"]
    Repl["[component] Engine replacement (previous engine kept)"]
    Life["[component] Tracked retrieval lifecycle (start, stop, ordered rebuild)"]
    Setup["[component] Source set-up (uid 1000)"]
  end
  State[("[database] Session records, storage and systemd unit state")]
  ProwRun["[component] Acquisition Prowlarr"]
  subgraph Creators ["Fixed creators (exact-id readback)"]
    Gate["[component] Gateway start (compose up gateway only)"]
    ClientC["[component] GuardedClientCreator"]
    ProwC["[component] Acquisition Prowlarr creator"]
  end
  Pkg[("[artifact] Lifetime package: units, helper, every engine module")]
  Engine["[component] Native engine (see above)"]
  Docker["[component] Docker daemon"]
  Inst -->|"fixed module list, sha256"| Pkg
  Repl -->|"engine and helper, by renames"| Pkg
  Repl -->|"session lock"| State
  Life --> Gate
  Life --> ClientC
  Life --> ProwC
  Gate --> Docker
  ClientC -->|"container:exact gateway id"| Docker
  ProwC -->|"container:exact gateway id"| Docker
  Engine -->|"re-measures at each check"| Pkg
  Setup -->|"docker exec, key and password on stdin"| ProwRun
  Setup -->|"inspect, ps, top"| Docker
  Setup -->|"read only"| State
```

- **Order**: gateway, then client, then Prowlarr; stop in reverse; a replaced namespace rebuilds
  client and Prowlarr (A3).
- **No repository layout at runtime**: the installed engine never reads
  `deploy/local-retrieval/compose.json`; its pins come with the installation.
- **Source set-up** (#636): creates the account and one source in the running Prowlarr, before the server starts
  ([sequence](02-sequence-indexer-setup.md)). It opens no port and takes no installation lock.
- **Engine replacement** (#643): only while no session is open
  ([sequence](02-sequence-engine-replacement.md)). It uses the archive reader and the tree writer of the installer.
- **Installer and lifecycle never touch the VPN file**: the owner supplies it; tests double
  Docker, systemd and the filesystem.
