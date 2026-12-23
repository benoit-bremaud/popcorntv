# Sequence diagram — client project-quota guard

SEQ-client-quota-guard installs an inherited supplemental filter before the fixed client init process, retaining the existing container sandbox.

```mermaid
sequenceDiagram
  title sd — UC40 Confine the native quota writer
  participant D as Operator-qualified container runtime
  participant G as Immutable client quota guard
  participant K as Linux kernel
  participant C as Fixed /init and client descendants
  D->>G: start non-root with no-new-privileges and existing seccomp
  G->>G: refuse arguments, unsupported ABI, root or missing sandbox
  G->>K: install native-only filter with all-thread synchronization
  alt [installation returns exactly zero]
    G->>C: exec fixed /init with inherited restrictions
    C->>K: normal payload writes within independently qualified project quota
    K-->>C: deny project-tag mutation, quota control, view mount calls and io_uring
  else [errno or unsynchronized thread ID]
    G-->>D: categorical startup refusal; never exec client
  end
```

This startup barrier does not enable a writable mount, set a quota, authorize a transfer or
authenticate a process started later with Docker exec. Runtime/image/architecture and quota
escape qualification remain operator-owned before activation.
