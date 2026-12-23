# Sequence diagram — tracked registration launch

SEQ-registration-launch starts one never-started tracked client once and distinguishes command settlement from fresh running evidence.

```mermaid
sequenceDiagram
  title sd — UC40 Launch a tracked read-only registration client
  participant O as Qualified operator composition (pending)
  participant W as WriterLifecycle
  participant L as Installation lifecycle lock
  participant J as Private operator SQLite history
  participant P as Qualified start policy and private files
  participant D as Exact immutable Docker client ID
  participant N as Network/view inspectors
  participant K as Persistent isolated kernel parent
  participant S as NativeControlService
  participant R as ReadonlyRuntimeInspector
  O->>W: launch(tracked ID, engine maximum rate, start permit, locked network observer)
  W->>L: acquire exclusive existing lock
  W->>J: require prepared/unissued and no conflicting pending history
  W->>D: require created, never started and confined profile
  W->>K: require original empty domain parent
  W->>P: verify runtime files, exact settings for that rate, empty queue and current start permit
  P-->>W: qualified or refusal before mutation
  W->>J: commit starting/uncertain before IO
  W->>P: repeat preflight and current permit
  W->>D: sole start request for exact immutable ID
  alt [normal foreground command completion]
    D-->>W: command completion only
    W->>J: commit settled launch receipt
    W->>N: obtain fresh typed network/view evidence under held lock
    N-->>W: exact binding, process generation, profile and freshness
    W->>D: recheck current process identity and confinement
    W->>K: require original populated parent
    W->>P: recheck permission and runtime files
    W->>D: recheck process after asynchronous work
    W->>J: commit running with immutable PID/start ticks
    W->>W: recheck observation and handshake age after commit
    W-->>O: running observation, no source or cache grant
  else [unknown command outcome, cancellation or failed qualification]
    W->>J: retain/commit fencing with original launch certainty
    W->>D: best-effort exact-ID withdrawal when permitted
    Note over W,J: No readiness, repeat start or automatic exit receipt
    W-->>O: categorical refusal
  end
  W->>L: release lock
  O->>S: construct private control service with concrete readonly inspector
  S->>L: acquire lifecycle lock before opening socket
  S->>J: derive sole settled writer and no promotion
  S->>R: observe recorded client (inspection selectors only)
  R->>W: bracket exact running PID/start incarnation
  R->>N: guarded readonly view and reviewed exported policy
  R->>J: reject pending dispatch/relocation/promotion
  R-->>S: fresh readonly process/network evidence or refusal
  S->>L: release lock
  Note over S,R: Periodic supervision continues; incomplete promotion refuses and withdraws.
  Note over S,J: Completed promotion switches to the existing writable/source/grant supervisor.
```

Existing `starting/settled` history can complete through fresh observation without another
start. Existing `running` history must match the persisted PID/start ticks. An uncertain
launch cannot be adopted even from a running snapshot: a late daemon operation requires a
separate [object retirement protocol](02-sequence-object-retirement.md) with qualified daemon semantics. Failed final publication also withdraws and returns
no running receipt. The normal executable and operator provisioning remain unconfigured.
