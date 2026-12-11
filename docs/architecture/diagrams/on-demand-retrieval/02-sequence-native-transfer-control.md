# Sequence diagram — native transfer control

SEQ-native-transfer-control preserves exact-job control uncertainty across application and provider restarts.

```mermaid
sequenceDiagram
  title sd — UC40 Apply one native transfer command
  participant T as Private control transport
  participant N as Native transfer controller
  participant A as Independent writable-view and grant authority
  participant J as Existing locked operator journal
  participant Q as Exact immutable client
  T->>N: immutable request ID, original binding, generation, fixed operation
  N->>A: qualify identity, pin, quota, view, credentials and grant
  N->>J: require completed dispatch and relocation, no conflicting intent
  N->>Q: bounded complete inventory and exact layout observation
  N->>J: commit started command before IO
  N->>A: revalidate one-shot permit immediately before POST
  N->>Q: one exact-hash stop, start or positive rate command
  Q-->>N: genuine foreground receipt or unknown effect
  N->>N: revoke retained permit on every outcome
  alt [known foreground success and bounded fresh desired-state readback]
    N->>J: commit complete
    N-->>T: fresh exact transfer snapshot
  else [unknown receipt or readback]
    N-->>T: refusal; durable started command remains
  end
```

A repeated completed request performs read-only observation. An incomplete request cannot be
replayed or completed from a matching client state. Readback is telemetry; cache hashing alone
determines which bytes may be decoded. Native authority composition and IPC activation remain
separate implementation and operator qualification steps.
