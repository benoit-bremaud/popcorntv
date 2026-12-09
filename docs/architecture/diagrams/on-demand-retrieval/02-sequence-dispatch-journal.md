# Sequence diagram — operator dispatch journal

SEQ-dispatch-journal details the private operator portion of stopped registration, preserving uncertainty across process death.

```mermaid
sequenceDiagram
  title sd — UC40 Fence private registration dispatch
  participant T as Qualified private transport
  participant J as DispatchJournal
  participant L as Installation lifecycle lock
  participant D as Private SQLite journal
  participant W as PrivateClientSession
  T->>J: dispatch(exact binding, scoped writes, readback)
  J->>L: acquire exclusive existing lock
  L-->>J: held or busy
  J->>J: verify current installation and client authority
  J->>D: inspect exact attempt and global unresolved dispatch
  alt [exact completed record and no unresolved dispatcher]
    D-->>J: immutable completion
    Note over J: Exact operator completion available
  else [new attempt and no unresolved dispatcher]
    J->>D: commit started before IO
    D-->>J: durable marker
    J->>T: scoped add/rename capability
    T->>W: add admitted bytes and optional fixed rename
    W->>J: consume distinct permit before each wire action
    J-->>W: grant only with current policy and active token
    W-->>T: exact foreground wire receipts
    T-->>J: completed scoped writes
    J->>J: revoke capability and check all required receipts
    J->>T: obtain read-only exact stopped/zero-progress qualification
    T-->>J: qualified or unconfirmed
    alt [normal foreground completion and qualified readback]
      J->>D: commit complete
      D-->>J: durable completion
      Note over J: Operator completion available
    else [failure, cancellation or missing proof]
      Note over J,D: Keep started; never replay or infer negative evidence
    end
  else [started record or conflicting binding]
    Note over J: Recovery required; no wire action
  end
  J->>L: release on scope exit
  J-->>T: operator receipt or categorical refusal
  T->>J: receipt(exact binding, fresh readback callback)
  J->>L: acquire exclusive existing lock
  J->>D: require exact complete and no global unresolved dispatch
  alt [qualified completed dispatch]
    J->>T: run readback under lock
    T->>W: authenticate and inspect preferences and complete inventory
    W-->>T: exact owned current slot and known other jobs
    T->>W: inspect properties, files, hashes and piece states
    W-->>T: bounded responses
    T->>W: recheck complete inventory and stopped current slot
    W-->>T: final state
    T->>T: recheck local authority, zero progress, layout and freshness
    T-->>J: qualified readback or refusal
    J->>J: recheck current authority before receipt
  else [unknown or unresolved dispatch]
    Note over J: No client readback; no receipt
  end
  J->>L: release on scope exit
  J-->>T: fresh completion receipt or no proof
```

A receipt concerns settled operator writes, not current client state, cache allocation or
playback. Other operators and the legacy lifecycle share the same lock. A crashed `started`
record remains discoverable without a live client and blocks replacement dispatch until a
separately qualified writer-fencing and provider-reconciliation procedure resolves it.
