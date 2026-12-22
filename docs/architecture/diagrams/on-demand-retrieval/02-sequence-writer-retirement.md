# Sequence diagram — tracked writer retirement

SEQ-writer-retirement records a never-started client before its qualified lifetime and preserves uncertain dispatches after positive process exit.

```mermaid
sequenceDiagram
  title sd — UC40 Retire a tracked registration writer
  participant O as Qualified operator lifecycle (pending)
  participant W as WriterLifecycle
  participant L as Installation lifecycle lock
  participant J as Private operator SQLite history
  participant D as Docker exact immutable client ID
  participant K as Persistent isolated kernel cgroup parent
  Note over O,K: Operator provisions the dedicated parent; this adapter creates no groups or clients
  O->>W: prepare(client ID, parent specification, kernel path)
  W->>L: acquire exclusive existing lock
  W->>D: require created, never started, confined read-only profile
  D-->>W: exact owned incarnation
  W->>K: require same boot/device/inode and empty domain parent
  K-->>W: positive recursive populated 0
  W->>J: commit immutable prepared anchor
  J-->>W: durable birth history
  W->>L: release lock
  W-->>O: birth anchor
  Note over O: Launch protocol is separate in SEQ-registration-launch
  O->>W: fence(tracked client ID)
  W->>L: acquire exclusive existing lock
  W->>J: load exact immutable birth history
  W->>D: validate current ownership, confinement and process membership
  D-->>W: current owned incarnation or refusal
  W->>J: commit fencing before stop
  W->>W: recheck permission after pre-stop inspection
  opt [same client still running]
    W->>D: bounded stop of exact immutable ID
    D-->>W: foreground command result, not exit proof
  end
  loop bounded confirmation
    W->>D: require stopped and no unsettled exec IDs
    D-->>W: current stopped state
    W->>K: require original persistent parent populated 0
    K-->>W: current recursive empty state
    W->>D: repeat stopped inspection
    W->>K: repeat parent/boot identity and empty state
  end
  alt [settled or unissued launch and positive fresh exit observation]
    W->>J: commit fenced
    W-->>O: fresh WriterExitObservation
  else [unknown, missing, changed, timeout or live descendant]
    Note over W,J: Retain fencing; no adoption, replacement or dispatch release
    W-->>O: categorical refusal
  end
  W->>L: release lock
```

Reobservation issues no stop. `observe_locked` uses a caller-held lifecycle lock; `observe`
acquires it. The original uncertain registration remains unchanged. This establishes only
tracked process-subtree exit under the qualified lifetime contract, not media/provider state,
unrelated host-writer exit, filesystem writeback or cache allocation release.
An uncertain launch may still take effect after stop; its record remains blocked and cannot
produce a fenced receipt. The separate [object retirement protocol](02-sequence-object-retirement.md)
requires independently qualified daemon removal semantics.
