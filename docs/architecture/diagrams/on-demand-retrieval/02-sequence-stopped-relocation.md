# Sequence diagram — stopped relocation into an owned generation

SEQ-stopped-relocation binds one accepted source to its pinned empty cache payload while retaining the read-only barrier and withholding transfer-start permission.

```mermaid
sequenceDiagram
  title sd — UC40 Relocate an accepted stopped source
  participant A as Qualified cache composition (pending)
  participant R as StoppedRelocationController
  participant L as Installation lifecycle lock
  participant P as Independent source, pin and quota policy (pending)
  participant J as Private operator SQLite history
  participant S as StoppedRegistrationController
  participant C as Exact confined read-only client
  A->>R: relocate(original binding, pinned generation identity)
  R->>L: acquire exclusive existing lock
  R->>P: qualify accepted source, exact pin, write barrier and quota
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
  R-->>A: stopped-location receipt or refusal without write/start grant
  R->>L: release lock after actual private operation drains
```

The cache retains its durable generation pin for the entire operation. Physical ownership and
birth time, project quota, descriptor exclusion and accepted application state are independently
qualified; source API metadata and path observations cannot supply them. Unknown moves never
replay or become settled from an observed path. A writable download view and its lifetime/start
policy remain separate required work before acquisition can run.
