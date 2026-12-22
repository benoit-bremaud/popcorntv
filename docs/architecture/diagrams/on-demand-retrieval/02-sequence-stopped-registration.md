# Sequence diagram — stopped source registration

SEQ-stopped-registration realizes the source-registration portion of UC40 without granting cache writes or playback.

```mermaid
sequenceDiagram
  title sd — UC40 Register an owned source while stopped
  participant S as Retrieval scheduler
  participant A as QbittorrentRegistration
  participant D as SQLite ledger
  participant T as Authenticated private socket
  participant N as NativeRegistrationBridge
  participant C as StoppedRegistrationController
  S->>A: submit(target, selected metainfo)
  A->>A: validate exact info, size, layout and tracker policy
  A->>D: claim uncertain attempt + immutable plan
  D->>D: check fresh missing-file evidence and live authorized demand
  alt [new claim]
    D-->>A: new plan
    A->>D: mark sole dispatch if still eligible
    D-->>A: compare-and-set outcome
    alt [dispatch granted]
      A->>T: registerStopped(plan, private metainfo copy)
      T->>T: Copy bounded bytes and recheck local dispatch permit
      T->>N: Version 2 authenticated registration frame
      N->>D: Read exact uncertain dispatched plan and fresh target evidence
      D-->>N: Matching persisted selectors or refusal
      N->>C: register(exact binding, copied metainfo, live permit)
      C->>C: Recheck VPN, readonly mapping, source policy and inventory
      C->>C: Journal before sole guarded add and rename
      C-->>N: Fresh stopped readback and dispatch receipt
      N->>D: Recheck actual application plan
      N-->>T: Request-bound authenticated outcome
      T-->>A: Command settled or uncertain outcome
    end
  else [existing claim]
    D-->>A: existing plan, lookup only
  end
  A->>T: read exact registration and writer finality
  T->>N: Version 2 observation frame without metainfo
  N->>C: observe(exact completed native binding)
  C-->>N: Snapshot and independent barrier/finality proof
  N-->>T: Authenticated registration snapshot
  T-->>A: Strictly validated snapshot and proof
  A->>A: validate stopped state and zero payload progress
  alt [exact fresh proofs]
    A->>D: accept original attempt and reference
    D-->>A: accepted or conflicting
  else [missing, stale or uncertain proof]
    Note over A,D: Keep uncertain; no resubmission or timeout retirement
  end
  A-->>S: registered source or categorical refusal
```

The private controller must independently fence possible late writers. An empty API lookup
is never a negative acceptance proof. The registration slot is read-only and distinct from
the future cache generation; allocation, stopped relocation, quota and start remain separate.
