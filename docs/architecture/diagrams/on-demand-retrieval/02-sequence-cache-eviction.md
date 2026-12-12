# Sequence diagram — on-demand retrieval — owned eviction

SEQ-cache-eviction realizes REQ-53 with a durable intent and private quarantine inside the existing Retrieval cache component.

```mermaid
sequenceDiagram
  title sd — UC40 Evict an idle owned generation (backend)
  participant S as Retrieval scheduler
  participant C as Retrieval cache
  participant D as SQLite ledger
  participant A as Source adapter
  participant F as Owned cache files
  S->>C: claimEviction(epoch, candidate, demand)
  C->>D: recheck policy and reader pins, retain writer barrier, persist singleton intent
  D-->>C: durable token
  C-->>S: claim
  S->>A: remove exact transfer and close its descriptors
  A-->>S: terminal identity proof or unconfirmed
  alt [terminal proof confirmed]
    S->>C: finishEviction(epoch, token, proof)
    C->>D: lock and recheck epoch, intent, pins, favourite
    D-->>C: protected or eligible
    opt [eligible]
      C->>F: move over private empty pending slot
      F-->>C: validate bound directory and payload, unlink, fsync
      C->>D: delete writer barrier, intent and generation atomically
      D-->>C: commit
    end
    C-->>S: evicted or unconfirmed
  else [source stop unconfirmed]
    S->>C: cancel only if directory is still unmoved
    C-->>S: retained allocation and invalidated recovery evidence
  end
```

After a crash, the new epoch obtains the retained token through `resumeEviction(epoch)` and
renews the source proof. A failed unlink durability barrier is retried even when the bound
directory is already empty. Failure preserves the intent and byte promise. Neither a stale
token nor a substituted pathname authorizes deletion. Quarantine is excluded from all verified
backend-writable binds; it is not merely another directory inside the download mount.

A durable writer barrier survives command completion, pause, recovery and local stop. It does
not block selecting an otherwise idle generation for retirement; terminal removal and descriptor
closure remain mandatory before deletion. Active reader pins continue to block selection.
