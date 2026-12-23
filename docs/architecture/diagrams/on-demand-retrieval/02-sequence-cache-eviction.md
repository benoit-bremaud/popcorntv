# Sequence diagram — on-demand retrieval — owned eviction

SEQ-cache-eviction realizes REQ-53 with a durable intent and private quarantine inside the existing Retrieval cache component.

```mermaid
sequenceDiagram
  title sd — UC40 Evict an idle owned generation (backend)
  participant S as Retrieval scheduler
  participant C as RetrievalCache coordinator
  participant D as CacheRepository (SQLite ledger)
  participant A as CacheTransport (source adapter)
  participant F as Owned cache files
  S->>C: admit(request)
  C->>D: reserve(epoch, request)
  D-->>C: evict(idle candidate)
  C->>D: claimEviction(epoch, candidate, demand)
  D->>D: recheck policy and protections, persist singleton intent
  D-->>C: durable token
  C->>A: retire(frozen exact binding, deadline signal)
  A-->>C: terminal identity proof or none
  alt [terminal proof confirmed]
    C->>D: finishEviction(epoch, token, proof)
    D->>D: lock and recheck epoch, intent, pins, favourite
    opt [eligible]
      D->>F: move over private empty pending slot
      F-->>D: validate bound directory and payload, unlink, fsync
      D->>D: delete intent and generation atomically
    end
    D-->>C: evicted or protected
    C->>D: reserve(epoch, request) again, within the eviction budget
    C-->>S: admitted, pressure or eviction_budget_exhausted
  else [no proof or deadline reached]
    C-->>S: eviction_unconfirmed, intent and byte promise retained
    Note over C,D: later admissions answer eviction_in_progress until recover() resumes the intent
  end
```

On the Pi, the server has no writable retrieval bind since #566, so it never evicts there. The
close command deletes the film that the owner names ([SEQ-film-removal](02-sequence-film-removal.md)).

After a crash, the new epoch obtains the retained token through `resumeEviction(epoch)` and
renews the source proof. A failed unlink durability barrier is retried even when the bound
directory is already empty. Failure preserves the intent and byte promise. Neither a stale
token nor a substituted pathname authorizes deletion. Quarantine is excluded from all verified
backend-writable binds; it is not merely another directory inside the download mount.
