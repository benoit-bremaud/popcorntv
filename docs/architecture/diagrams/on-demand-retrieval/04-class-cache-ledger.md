# Class diagram — on-demand retrieval — cache ledger

This design view details the Retrieval cache component's durable generation, fencing and ownership boundaries for UC40 and REQ-53.

```mermaid
---
title: cd — Retrieval cache ledger (design)
---
classDiagram
  class CacheRepository {
    +beginRecovery() string
    +reserve(epoch, request) CacheReservationResult
    +grow(epoch, id, target) CacheDecision
    +provision(epoch, id) boolean
    +reconcile(epoch, observation)
    +pin(epoch, id)
    +unpin(id, token) boolean
    +retainWriter(epoch, id) boolean
    +claimEviction(epoch, id, demand)
    +resumeEviction(epoch)
    +finishEviction(epoch, token, proof)
  }
  class CacheFiles {
    <<interface>>
    +provisioningAllowanceBytes number
    +create(id) CacheFileIdentity
    +sample(objects) CacheSample
    +removePayload(id, identity) number
    +read(id, identity, use) Promise
    +close() void
  }
  class CacheGeneration {
    +id string
    +attemptId string
    +layoutFingerprint string
    +expectedBytes number
    +reservedBytes number
    +coverageRevision number
    +reconciledEpoch string
  }
  class CacheFileIdentity {
    +device string
    +inode string
    +birthtimeNs string
    +directoryInode string
    +directoryBirthtimeNs string
  }
  class PreparationAttempt
  class CachePin {
    +token string
  }
  class CacheWriterBarrier {
    +token string
  }
  class CacheRuntime {
    +epoch string
  }
  CacheRepository "1" --> "1" CacheFiles : injected boundary
  CacheRepository ..> CacheGeneration : immediate transactions
  CacheRepository ..> CacheRuntime : compares epoch
  CacheGeneration "0..1" --> "1" PreparationAttempt : accepted binding
  CacheGeneration "1" *-- "0..1" CacheFileIdentity : persisted ownership
  CacheGeneration "1" -- "0..*" CachePin : reader deletion barrier
  CacheGeneration "1" -- "0..1" CacheWriterBarrier : terminal retirement required
```

CachePin, CacheWriterBarrier and CacheRuntime denote database records, not additional service classes.
Ordinary unpin cannot release a writer barrier; only exact terminal eviction proof can do so. The
generation's logical length and physical reservation are independent. Ownership observations
and coverage metadata do not authorize a later playback read.
