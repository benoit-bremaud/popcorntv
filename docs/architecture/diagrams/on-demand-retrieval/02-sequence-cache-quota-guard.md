# Sequence diagram — guarded quota qualification

SEQ-cache-quota-guard realizes REQ-53's prototype qualification boundary, before runtime integration of the Retrieval cache.

```mermaid
sequenceDiagram
  title sd — UC40 Qualify a guarded disposable cache (test infrastructure)
  actor O as Operator
  participant H as Qualification harness
  participant W as Disposable writer
  participant G as Supplemental quota guard
  participant K as Linux kernel
  O->>H: approved guarded disposable command
  H->>W: launch restricted default-plan smoke
  W->>G: install_guard()
  G->>K: stack native filter with thread synchronization
  K-->>G: loaded or refused
  G-->>W: success or categorical failure
  W-->>H: guarded plan or refusal
  alt [smoke refused]
    H-->>O: retain private diagnostics, no image allocation
  else [smoke succeeded]
    H->>K: create fresh bounded image, mount, set quota
    K-->>H: owned mount and initial quota reading
    loop [six bounded probes]
      H->>W: launch fresh restricted probe with guarded mode
      W->>G: install_guard() before payload writes
      G->>K: stack supplemental filter
      K-->>G: loaded or refused
      G-->>W: success or refusal
      W->>K: bounded I/O and attribute operations
      K-->>W: ordinary result or denied operation
      W-->>H: observations or categorical refusal
    end
    H->>K: finish accounting checks and unmount owned mount
    K-->>H: cleanup result
    H-->>O: retained report or refusal, activation still disabled
  end
```

Each child independently verifies UID/GID, groups, capabilities and `no_new_privs`; a failed
installation stops the probe before its writes. The loop terminates immediately on a failed
probe, and mounted exit paths attempt ordinary unmount. Existing restrictions remain in the
kernel chain. This test-infrastructure interaction does not introduce another runtime
component or authorize a deployment; the app, actual backend and VPN are absent.
