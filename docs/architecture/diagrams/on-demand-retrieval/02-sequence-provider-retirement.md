# Sequence diagram — preserved provider retirement

SEQ-provider-retirement preserves the original client configuration and closes one exact operator dispatch without authorizing another client or releasing cache bytes.

```mermaid
sequenceDiagram
  title sd — UC40 Reconcile provider finality after object retirement
  participant O as Qualified operator composition (pending)
  participant R as RegistrationRetirement
  participant L as Installation lifecycle lock
  participant J as Private operator SQLite history
  participant W as WriterLifecycle
  participant P as Independent archive policy (pending)
  participant A as Private configuration archive
  O->>R: reconcile(original dispatch binding)
  R->>L: acquire exclusive existing lock
  R->>J: require sole unresolved binding and no other active writer
  R->>W: observe_retired_locked(exact immutable client ID)
  W-->>R: fresh positive object and recursive process-exit evidence
  R->>P: qualify storage, aliases, provisioning and application/cache ownership
  P-->>R: current permission or refusal
  R->>J: commit archiving intent and exact birth anchor
  Note over J: Terminal rotation barrier now prevents new writer preparation
  R->>W: reobserve original retired writer
  R->>A: archive original config with atomic no-replace rename
  alt [first movement]
    A-->>R: birth inode at archive and absent original path
  else [recovery after interrupted movement]
    A-->>R: same positive endpoint identities or refusal
  end
  R->>A: synchronize parent and recheck endpoints
  R->>W: reobserve original retired writer
  R->>J: atomically retire dispatch and complete provider record
  R->>W: refresh writer evidence after commit
  R->>A: require birth archive and absent source again
  R-->>O: exact private provider-finality receipt
  R->>L: release lock
```

Completed history is reobserved without movement or synchronization replay. An incomplete archive
must repeat successful parent synchronization before completion. No directory is recreated and
no archive or payload contents are deleted. Other active registration/writer history, missing
endpoints, replacements, failed policy or changed process scope preserve uncertainty. The normal
executable, qualified configuration rotation and application transport remain unconfigured.
