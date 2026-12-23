# Sequence diagram — on-demand retrieval — cache recovery

SEQ-cache-recovery realizes UC40/REQ-53 restart fencing inside the Retrieval cache component, under ADR-0034 and ADR-0044.
It covers a cache that the server can write. On the Pi, where the engine creates the files, see
[film recovery](02-sequence-film-recovery.md).

```mermaid
sequenceDiagram
  title sd — UC40 Recover cached generations (backend)
  participant S as Retrieval scheduler
  participant C as RetrievalCache coordinator
  participant D as CacheRepository (SQLite ledger)
  participant A as CacheTransport (source adapter)
  participant F as Owned cache files
  Note over C,D: constructing the coordinator calls beginRecovery(): fence old epoch, invalidate old coverage
  S->>C: recover(signal)
  C->>D: resumeEviction(epoch)
  opt [a durable eviction intent remains]
    C->>A: retire(frozen exact binding, deadline signal)
    A-->>C: terminal proof or none
    C->>D: finishEviction(epoch, token, proof)
  end
  loop [each generation of the ledger]
    alt [already reconciled in this epoch]
      C->>C: count it, no adapter call
    else [no owned object]
      C->>D: release(epoch, id)
      D-->>C: released, or kept and counted as the first failure
    else [owned object]
      C->>A: observe(frozen exact binding, deadline signal)
      A-->>C: identity, VPN, layout, completion hints, or none
      C->>D: reconcile(epoch, observation)
      D->>F: rehash the held owned descriptor
      F-->>D: verified byte ranges
      D-->>C: commit when identity, epoch and revision are current, else refuse
      Note over C,A: a failed or timed-out row is kept as the first failure and the loop continues
    end
  end
  C-->>S: reconciled(count), reconciliation_required(first failed id), stale_epoch or unavailable
  S->>C: admit(request)
  C->>D: reserve only if every generation is reconciled and the budget fits
  C-->>S: admitted or categorical refusal
```

The source adapter is the existing injected boundary in the component diagram. This sequence
does not submit or resume retrieval. Recovery has no overall deadline, so a retry resumes after
the rows already reconciled; an adapter that ignores its deadline ends it as `unavailable` and
keeps the coordinator's slot until the call settles. Durable reader pins survive recovery. Failure or cancellation
aborts before commit and never creates positive coverage evidence or frees an existing reservation.
