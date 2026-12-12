# Component diagram — on-demand retrieval

The system view and inactive process-guard detail identify retrieval boundaries and their dependencies.

> **Feature**: epic #306 redefined by #434
> **Related ADRs**: ADR-0028, ADR-0034, ADR-0043, ADR-0044, ADR-0047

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

## Inactive payload-process guard detail

Source: [implementation boundaries](../../specs/on-demand-retrieval.md#code-map),
[entrypoint decision and checkpoint](../../review-local/2026-12-08-feat-313-progressive-playback.md#payload-writer-entrypoint-design--2026-12-12).
This module-level view complements the system view above; it describes packaging and dependencies,
not an activated acquisition-to-playback runtime. Mermaid approximates UML component notation.

```mermaid
---
title: cmp — Payload process guard modules
---
flowchart LR
  Wire["[component] PrivateClientSession / MetainfoFetcher"]
  Launcher["[component] Image startup and Docker healthcheck launcher"]
  subgraph Guard ["client-guard source; fixed roles in separate artifacts"]
    Private["[component] client-http / client-metainfo / client-upload"]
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
- Actual native image/profile validation, physical quota and runtime inheritance qualification remain pending.


## Inactive native control channel

```mermaid
flowchart LR
  Engine["[component] Movie retrieval engine / retained cache pin"]
  Control["[component] Transfer coordinator"]
  Transport["[component] TypeScript native control transport"]
  Socket["[component] Python authenticated Unix socket service"]
  History["[database] Completed native source/generation history"]
  Native["[component] Native transfer controller"]
  Authority["[interface] Independent writable and policy authority"]
  Writer["[component] Independent owned writer lifecycle"]
  Engine --> Control
  Control --> Transport
  Transport -->|"bounded authenticated selectors"| Socket
  Socket -->|"resolve read-only"| History
  Socket --> Native
  Native --> Authority
  Socket -->|"withdraw on resolved native failure"| Writer
```

The socket passes no host paths or caller-provided authority. It is not activated by application
startup. Native authority construction and continuous supervision remain required; local drain or
unconfirmed withdrawal cannot authorize cache eviction. See the [control sequence](02-sequence-native-transfer-control.md).


## Inactive concrete writable runtime measurements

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
