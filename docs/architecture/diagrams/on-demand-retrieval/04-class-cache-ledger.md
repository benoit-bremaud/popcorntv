# Class diagram — on-demand retrieval — cache ledger

This design view details the Retrieval cache component's durable generation, fencing and ownership boundaries for UC40 and REQ-53.

```mermaid
---
title: cd — Retrieval cache ledger (design)
---
classDiagram
  class RetrievalCache {
    -epoch string
    +recover(signal, prepare) CacheRecovery
    +admit(request, kind, signal) CacheAdmission
    +grow(id, target, kind, signal) CacheGrowth
    +refresh(id, signal) CacheRefresh
    +pin(id) string
    +unpin(id, token) boolean
    +touch(id, priority, favourite) boolean
    +stop() boolean
  }
  class CacheTransport {
    <<interface>>
    +createPayload(generation, signal) CreatedPayload
    +observe(transfer, signal) CacheObservation
    +retire(transfer, signal) CacheEvictionProof
  }
  class CacheRepository {
    +list() CacheGeneration[]
    +isCurrent(epoch) boolean
    +beginRecovery() string
    +reserve(epoch, request, kind) CacheReservationResult
    +grow(epoch, id, target) CacheDecision
    +provision(epoch, id) boolean
    +beginCreate(epoch, id) boolean
    +completeCreate(epoch, id, identity) boolean
    +requalify(epoch, id) CacheGeneration
    +reconcile(epoch, observation, signal)
    +release(epoch, id) boolean
    +pin(epoch, id)
    +unpin(id, token) boolean
    +touch(epoch, id, priority, favourite) boolean
    +claimEviction(epoch, id, demand)
    +resumeEviction(epoch)
    +cancelEviction(epoch, token) boolean
    +finishEviction(epoch, token, proof)
  }
  class CacheFiles {
    <<interface>>
    +provisioningAllowanceBytes number
    +readonlyPayloads boolean
    +create(id) CacheFileIdentity
    +verifyCreated(id, identity) CacheFileIdentity
    +sample(objects) CacheSample
    +canCancelEviction(id, identity) boolean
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
  class CacheRuntime {
    +epoch string
  }
  class CacheEvictionIntent {
    +token string
    +generationId string
  }
  RetrievalCache "1" --> "1" CacheRepository : one operation at a time
  RetrievalCache "1" --> "1" CacheTransport : frozen exact binding, per-call deadline
  CacheRepository "1" --> "1" CacheFiles : injected boundary
  CacheRepository ..> CacheGeneration : immediate transactions
  CacheRepository ..> CacheRuntime : compares epoch
  CacheGeneration "0..1" --> "1" PreparationAttempt : accepted binding
  CacheGeneration "1" *-- "0..1" CacheFileIdentity : persisted ownership
  CacheGeneration "1" -- "0..*" CachePin : deletion barrier
  CacheRepository ..> CacheEvictionIntent : singleton, survives restart
```

CachePin, CacheRuntime and CacheEvictionIntent denote database records, not additional service
classes. With `readonlyPayloads` (the Pi, #566) the engine creates the file: `createPayload`,
`beginCreate`, `completeCreate` and `requalify` replace `create` and `provision`, and every eviction
method refuses. `cancelEviction` has no production caller yet (#521). The
generation's logical length and physical reservation are independent. Ownership observations
and coverage metadata do not authorize a later playback read.
