# Sequence diagram — external writer withdrawal

SEQ-external-withdrawal defines a fixed root role for a previously provisioned writer generation; it does not qualify or enable runtime acquisition.

```mermaid
sequenceDiagram
  title sd — Withdraw the exact owned writer tree
  participant B as Offline package builder
  participant S as External service manager (not yet installed)
  participant H as Fixed root withdrawal role
  participant N as Native main-thread service loop
  participant R as Root-owned generation record
  participant K as Kernel cgroup v2
  B-->>S: exact helper plus native lifetime drop-in and bound writer slice
  Note over B,S: package construction does not install or activate units
  S->>H: consume fixed UUID generation before native start
  H->>R: require identical root-owned explicit permit and ownership
  H->>K: verify namespaces, mount and boot (no writer start)
  H->>R: exclusive mkdir consumed; fsync parent
  alt [first winner and stable readback]
    H-->>S: admission consumed; acquisition still requires qualification
  else [already spent or uncertain]
    H-->>S: refuse start; never remove marker
  end
  S->>N: start independently composed qualified native service
  N->>N: supervise before accepting authenticated local requests
  alt [termination signal]
    N->>N: latch quiescence; reject new requests
    N->>N: drain accepted bounded operation, withdraw, close owned socket
  else [supervision lost]
    N->>N: quiesce, withdraw and exit with refusal
  end
  S->>H: withdraw fixed UUID generation after native exit
  H->>H: require real/effective root and host namespaces
  H->>R: bounded no-follow read; validate canonical identity
  H->>K: open exact parent; check mount, boot, device/inode and domain
  alt [all checks match]
    H->>K: one write of 1 to retained cgroup.kill
    loop [bounded monotonic deadline]
      H->>K: read cgroup.events on retained parent
    end
    H->>K: recheck exact path identity
    alt [populated is 0]
      H-->>S: empty-tree observation only
    else [timeout or uncertainty]
      H-->>S: categorical refusal
    end
  else [missing, stale, malformed or aliased identity]
    H-->>S: categorical refusal; no kernel write
  end
```

A successful result does not prevent later admission or authorize provider retirement, cache
release, replacement or replay. The implemented consumed-once admission latch and actual external service wiring still require
independent target qualification. Synthetic tests exercise this role without real cgroups.
