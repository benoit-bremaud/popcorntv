# Sequence diagram — writable mount primitive

SEQ-writable-mount-primitive changes one captured bind mount while retaining every unrelated mount restriction.

```mermaid
sequenceDiagram
  title sd — UC40 Promote the exact qualified payload view
  participant N as MountPromotionController
  participant D as Owner-approved exact container exec
  participant H as Fixed client-view-promote helper
  participant K as Linux kernel
  participant V as WritableViewInspector
  N->>N: qualify accepted generation, pin, quota, guards and writer lifetime
  N->>N: require completed original dispatch/relocation and strict stopped-zero inventory
  N->>N: persist intent before privileged IO
  N->>D: fixed helper, exact immutable client ID, bounded canonical stdin
  D->>H: explicit temporary root invocation, normal client stays non-root
  H->>H: require root, native ABI, no arguments and five-second deadline
  H->>K: open fixed /data and capture descriptor/mount identity
  H->>K: inspect namespaces, project inheritance and private readonly topology
  H->>K: mount_setattr(held FD, empty path, clear READONLY only)
  H->>K: reobserve exact writable target and unchanged other restrictions
  H-->>N: bounded receipt followed by actual process exit or unknown outcome
  N->>V: exact binding and independently qualified guarded image profile
  V->>K: bracket fresh processes, client namespaces, private writable mount and storage identity
  V-->>N: sibling WritableViewObservation, never a readonly registration proof
  N->>N: require independent quota, pin and writer authority before finalizing
  alt genuine foreground success and matching fresh readback
    N->>N: commit complete, later lookup only reobserves
  else uncertain effect, stale evidence or withdrawn authority
    N->>N: retain started, block other writes and writer birth across restart
  end
```

The container profile lets `mount_setattr` reach the kernel for processes outside the image guard. Only
the privileged helper has the capability to use it, and the guard denies it to the client
([ADR-0054](../../decisions/0054-open-three-calls-to-the-fixed-helpers.md)).

The helper performs no network, quota-setting, project-tag mutation, file creation, namespace
entry or generic exec. It cannot authorize itself; activation and runtime qualification remain
operator-owned. The writable observer invokes no transition. The controller and observers are
implemented without activation; actual qualified authority, private IPC and guarded writer
launch integration remain pending. A started intent never adopts matching mount telemetry.
