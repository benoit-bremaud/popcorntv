# Sequence diagram — uncertain launch object retirement

SEQ-object-retirement reconciles a tracked Docker object's removal without clearing pending registration or releasing storage.

```mermaid
sequenceDiagram
  title sd — UC40 Retire an uncertain tracked client object
  participant O as Qualified operator composition (pending)
  participant W as WriterLifecycle
  participant L as Installation lifecycle lock
  participant J as Private operator SQLite history
  participant P as Independent daemon removal policy
  participant D as Exact immutable Docker client ID
  participant K as Persistent isolated kernel parent
  O->>W: retire_object(tracked ID, removal permit)
  W->>L: acquire exclusive existing lock
  W->>J: load original birth anchor and launch certainty
  W->>P: qualify original daemon ID and exact current version
  W->>K: require original boot and parent identity
  W->>J: commit retiring, original request time and daemon scope
  W->>D: bounded filtered destroy-event lookup
  alt [exact positive destroy event after recorded intent]
    D-->>W: matching ID, ownership, birth image and timestamp
  else [no positive event]
    W->>D: inspect exact owned profile and stop if needed
    W->>K: repeat positive recursive-empty observation
    W->>P: refresh removal permission and daemon scope
    W->>D: remove exact ID without force or volume removal
    D-->>W: genuine foreground success or refusal
    Note over W,J: Lost reply retains retiring; retry may recover via positive event
  end
  W->>P: refresh permission and unchanged daemon scope
  W->>K: repeat original-parent empty observations
  W->>J: commit retired and positive completion evidence
  W-->>O: retired-object observation; no registration/cache grant
  W->>L: release lock
```

Missing objects and empty event queries never prove destruction. A same-ID retry retains the
original intent and full preflight. Reobserving `retired` uses durable positive evidence with
fresh daemon and kernel observations; it performs no container mutation or event lookup.
Birth image identity survives a later reviewed image-pin change. Bind data, images, the
persistent parent, original launch uncertainty and pending registration history are retained.
Actual daemon semantics, local context and parent lifetime still require operator qualification.

The separate [provider retirement protocol](02-sequence-provider-retirement.md) can preserve the
birth configuration and retire the sole unresolved operator dispatch. It requires its own
independent archive qualification; an object-retirement receipt alone does not grant that step.
