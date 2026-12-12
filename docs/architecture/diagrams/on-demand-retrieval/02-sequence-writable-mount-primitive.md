# Sequence diagram — writable mount primitive

SEQ-writable-mount-primitive changes one captured bind mount while retaining every unrelated mount restriction.

```mermaid
sequenceDiagram
  title sd — UC40 Promote the exact qualified payload view
  participant N as Future journaled native promoter
  participant D as Owner-approved exact container exec
  participant H as Fixed client-view-promote helper
  participant K as Linux kernel
  N->>N: qualify accepted generation, pin, quota, guards and writer lifetime
  N->>N: persist intent before privileged IO
  N->>D: fixed helper, exact immutable client ID, bounded canonical stdin
  D->>H: explicit temporary root invocation; normal client stays non-root
  H->>H: require root, native ABI, no arguments and five-second deadline
  H->>K: open fixed /data and capture descriptor/mount identity
  H->>K: inspect namespaces, project inheritance and private readonly topology
  H->>K: mount_setattr(held FD, empty path, clear READONLY only)
  H->>K: reobserve exact writable target and unchanged other restrictions
  H-->>N: bounded receipt followed by actual process exit or unknown outcome
  N->>N: require separately qualified writable-view proof before finalizing
```

The helper performs no network, quota-setting, project-tag mutation, file creation, namespace
entry or generic exec. It cannot authorize itself; activation and runtime qualification remain
operator-owned. This diagram does not replace the required durable promotion controller.
