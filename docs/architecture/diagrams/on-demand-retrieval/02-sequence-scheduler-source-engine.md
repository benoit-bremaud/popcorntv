# Sequence diagram — scheduler source engine

SEQ-scheduler-source-engine connects authorized scheduling grants to source preparation, owned cache allocation, native relocation and observed rate-before-start control.

```mermaid
sequenceDiagram
  title sd — UC40 Apply an acquisition grant
  participant S as RetrievalScheduler
  participant E as MovieRetrievalEngine
  participant I as Qualified complete native inventory
  participant P as MovieSourcePreparation
  participant C as RetrievalCache and repositories
  participant R as Qualified relocation and writable-view boundary
  participant G as Private finite grant ledger
  participant Q as QbittorrentControl
  participant N as Native source and grant inspection
  S->>E: apply exact target, goal and positive rate
  E->>I: exclude unknown writers/jobs against durable bindings
  alt [target has no owned generation]
    E->>P: prepare movie source and reconcile original registration
    P-->>E: accepted immutable registration or refusal
    E->>C: admit measured physical reservation for exact accepted attempt
    E->>C: pin provisioned generation
    E->>R: relocate stopped job and qualify guarded writable view
    R-->>E: completion or refusal/uncertainty
  else [existing generation]
    E->>C: pin exact still-accepted generation
  end
  E->>Q: observe exact previous rate and phase
  E->>G: publish 30-second intent retaining max(old, requested)
  E->>Q: apply rate before start, or confirm pause
  Q->>N: recheck current source, epoch, descriptor and grant
  N-->>Q: finite exact permission or refusal
  Q-->>E: exact observed transfer, never POST-only acknowledgement
  E->>G: settle observed rate or pause before releasing old budget
  E->>C: refresh: hash new payload pieces (≤ 128 MiB per generation)
  C-->>E: verified ranges or unavailable
  E->>I: revalidate complete native inventory
  E-->>S: token-bound actual running/rate and locally verified progress
  E->>C: release operation pin after underlying work settles
  S->>E: renew complete stable selected plan
  E->>G: atomically renew confirmed nonexpired authorized grants
  Note over G,N: Expiry withdraws rate/start permission independently of application traffic
```

The engine does not create native authority. Private inventory, writable-view transition and
measured physical budgets must be independently qualified. Missing media-window evidence keeps
start-buffer progress false until the entire file verifies. Existing incomplete transitions fail
closed instead of replaying relocation, registering another source or claiming a stopped writer.
