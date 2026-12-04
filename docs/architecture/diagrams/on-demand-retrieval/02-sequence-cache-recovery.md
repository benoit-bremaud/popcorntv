# Sequence diagram — on-demand retrieval — cache recovery

SEQ-cache-recovery realizes UC40/REQ-53 restart fencing inside the Retrieval cache component, under ADR-0034 and ADR-0044.

```mermaid
sequenceDiagram
  title sd — UC40 Recover cached generations (backend)
  participant S as Retrieval scheduler
  participant C as Retrieval cache
  participant A as Source adapter
  participant F as Owned cache files
  participant D as SQLite ledger
  S->>C: beginRecovery()
  C->>D: fence old epoch and invalidate old coverage
  D-->>C: epoch and retained reservations
  C-->>S: epoch
  loop [each retained generation, bounded by ledger inventory]
    S->>A: observe exact admitted generation
    A-->>S: identity, VPN, layout, completion hints
    S->>C: reconcile(epoch, observation)
    C->>F: read held owned descriptor
    F-->>C: rehashed byte ranges
    C->>D: compare epoch and coverage revision
    alt [identity, epoch and revision still current]
      D-->>C: commit current coverage
    else [epoch or revision changed]
      D-->>C: refuse observation
    end
    C-->>S: reconciled or unconfirmed
  end
  S->>C: reserve allocation
  C->>D: immediate transaction and recovery barrier
  D-->>C: reserve only if all generations confirmed and budget fits
  C-->>S: reservation or categorical refusal
```

The source adapter is the existing injected boundary in the component diagram. This sequence
does not submit or resume retrieval. Durable reader pins survive recovery. Failure or cancellation
aborts before commit and never creates positive coverage evidence or frees an existing reservation.
