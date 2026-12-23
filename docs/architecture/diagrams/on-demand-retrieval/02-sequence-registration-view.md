# Sequence diagram — registration view observation

SEQ-registration-view details one inactive kernel/container/storage observation input to the future local authority provider.

```mermaid
sequenceDiagram
  title sd — UC40 Observe the read-only registration view
  participant P as Qualified local authority provider (pending)
  participant L as Installation lifecycle lock
  participant V as RegistrationViewInspector
  participant D as Local Docker inspection
  participant K as Host kernel and private filesystem
  Note over P,L: Caller already holds the existing lifecycle lock
  P->>V: observe_locked(exact binding)
  V->>K: read private manifest, filesystem UUID and directory identity
  K-->>V: current installation/storage identity
  V->>D: inspect exact client ID and discover owned gateway ID
  D-->>V: bounded client/gateway configuration and process IDs
  V->>V: validate images, ownership, private binds and privilege/device restrictions
  V->>K: read client namespaces, both processes and start times, mounts and view directory identity
  K-->>V: bounded kernel observations
  V->>V: require private read-only mapping, reject aliases/submounts
  V->>D: inspect the same immutable IDs again
  D-->>V: current process generations and configuration
  V->>K: repeat kernel and storage observations
  K-->>V: current identities
  alt [all identities stable and collection fresh]
    V-->>P: immutable partial observation with starting timestamp
  else [missing, changed, writable, ambiguous or expired]
    V-->>P: categorical refusal
  end
  Note over P,V: No payload file, credential, VPN input or API session opened
  Note over P: Other policy proofs and qualified writer fencing remain required
```

The gateway runs as root, so its namespace links are hidden from this observer. The network
observation proves its network namespace. A view alone never proves it (#583).

The legacy writable `/data` profile refuses. The observer creates no mounts, executes no
container command and supplies no complete authority grant. It cannot fence an older writer
or a detached writable descriptor; a qualified view-creation/lifecycle procedure must do that.
Inaccessible or unsupported host process observations refuse without a privileged fallback.
