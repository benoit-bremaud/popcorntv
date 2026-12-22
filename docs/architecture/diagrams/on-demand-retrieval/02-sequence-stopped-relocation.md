# Sequence diagram — stopped relocation into an owned generation

SEQ-stopped-relocation binds one accepted source to its pinned empty cache payload while retaining the read-only barrier and withholding transfer-start permission.

```mermaid
sequenceDiagram
  title sd — UC40 Relocate an accepted stopped source
  participant A as MovieRetrievalEngine and private transport
  participant B as NativePreparationBridge
  participant R as StoppedRelocationController
  participant I as SourcePinInspector
  participant M as MountPromotionController
  participant L as Installation lifecycle lock
  participant P as Independent source, pin and quota policy (pending)
  participant Q as ReadonlyPreparationInspector (startup composition pending)
  participant H as Fixed client-quota-readonly helper
  participant J as Private operator SQLite history
  participant S as StoppedRegistrationController
  participant C as Exact confined read-only client
  A->>A: Retain durable writer barrier and operation pin
  A->>B: Authenticated relocation selectors (version 3)
  B->>J: Resolve exact completed original registration
  B->>I: Check actual accepted source, epoch, pin and descriptor
  I-->>B: Exact current source/object evidence
  B->>R: relocate(original binding, pinned generation identity)
  R->>L: acquire exclusive existing lock
  R->>I: Recheck concrete source and nonempty pins at each permit
  R->>P: Qualify independent barrier, inventory and physical quota
  R->>R: require original empty private generation inode
  R->>J: open journal only after qualification
  R->>J: require exact completed original dispatch and no conflicting intent
  alt [existing completed relocation]
    R->>S: observe exact stopped generation under held lock
    S-->>R: fresh exact layout and zero-progress observation
  else [new relocation]
    R->>S: observe original stopped slot and zero payload progress
    R->>J: commit started relocation before IO
    R->>C: sole exact-hash setLocation with one-shot permit
    C-->>R: genuine foreground success or unknown outcome
    R->>R: revoke permit on every outcome
    alt [known foreground success]
      loop at most five bounded read observations
        R->>S: observe new generation, allowing only old attempt as transient
        S-->>R: pending or exact stopped generation proof
      end
      R->>J: commit complete only after exact positive proof
      R->>S: reobserve exact stopped generation after commit
    else [unknown before or after effect]
      Note over R,J: Retain started and block future dispatch and writer creation
    end
  end
  R->>L: Release lock after actual private operation drains
  R-->>B: Actual stopped-location observation
  B-->>A: Authenticated relocation receipt
  A->>B: Authenticated promotion selectors (separate exchange)
  B->>M: promote(exact native binding and generation)
  M->>I: Recheck source, reservation, pin and descriptor at every permit
  M->>P: Require independent physical, writer and network gates
  opt [concrete pre-promotion reader configured by qualified composition]
    P->>Q: Observe exact accepted generation before writable promotion
    Q->>I: Bracket current source, epoch, nonempty pin and descriptor
    Q->>H: Two fixed GET-only quota reads through tracked readonly client
    H-->>Q: Nonce-bound finite limits, strict readonly topology
    Q->>Q: Compare limits, reservation, volume reserve and unchanged runtime
    Q-->>P: Inspection-only measurements; no enforcement or all-writer grant
  end
  M->>J: Commit sole mount-transition intent before fixed helper
  M->>M: Observe actual guarded writable view
  M-->>B: Writable-view observation or uncertain refusal
  B-->>A: Authenticated promotion receipt
  A->>B: Read actual private transfer state
  B-->>A: Exact paused layout and current policy
  A->>A: Release operation pin after all private work drains
```

The cache retains its durable generation pin for the entire operation. Physical ownership and
birth time, project quota, descriptor exclusion and accepted application state are independently
qualified; source API metadata and path observations cannot supply them. Unknown moves never
replay or become settled from an observed path. The separate promotion transport establishes the guarded writable view. Independently qualified
native startup, readonly-phase supervision and transfer-start authority remain required before
real acquisition can run.
