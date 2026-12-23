# Sequence diagram — external writer withdrawal

SEQ-external-withdrawal defines a fixed root role for a previously provisioned writer generation; it does not qualify or enable runtime acquisition.

```mermaid
sequenceDiagram
  title sd — Withdraw the exact owned writer tree
  participant B as Offline package builder
  participant S as External service manager (not yet installed)
  participant H as Fixed root withdrawal role
  participant N as Native main-thread service loop (control.sock)
  participant Q as Search server thread (search.sock)
  participant R as Root-owned generation record
  participant K as Kernel cgroup v2
  participant C as Guarded client
  B-->>S: exact helper plus native lifetime drop-in and bound writer slice
  Note over B,S: package construction does not install or activate units
  S->>H: consume fixed UUID generation before native start
  H->>R: require the root-owned single-use permit of this boot
  H->>K: verify namespaces, mount and boot (no writer start)
  H->>R: rename the permit to its spent name, fsync parent
  alt [first winner and stable readback]
    H-->>S: admission consumed, acquisition still requires qualification
  else [already spent or uncertain]
    H-->>S: refuse start, never remove marker
  end
  S->>N: start retrieval_native_main.py for the generation (ExecStart, no wrapper shell)
  loop [every 0.1 s, at most 30 s, until the record exists]
    N->>R: read the ownership record of the writer slice
  end
  N->>K: require the installed files, both units and an empty writer group
  N->>C: start once, then measure the client and its network
  Note over N,C: any failure from here stops the client, and no socket opens
  N->>Q: start search server in a non-daemon thread
  N->>N: supervise before accepting authenticated local requests
  alt [termination signal]
    N->>Q: stop accepting search requests
    Q->>Q: drain in-flight search, close search.sock
    Q-->>N: search server closed
    N->>N: latch quiescence, reject new requests
    N->>N: drain accepted bounded operation, withdraw, close control.sock
    Note over N: non-zero exit if withdrawal is unconfirmed
  else [supervision lost]
    N->>N: quiesce, withdraw and exit with refusal
  end
  S->>H: withdraw fixed UUID generation after native exit
  H->>H: require real/effective root and host namespaces
  H->>R: bounded no-follow read, validate canonical identity
  H->>K: open exact parent, check mount, boot, device/inode and domain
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
    H-->>S: categorical refusal, no kernel write
  end
```

Amended 2026-12-23 (#564): the permit is one file, spent by a rename, and names no group. The ownership
record is published after the slice starts, with one rename. The engine launches the client itself
before it opens a socket, and keeps any stop signal received during that time.

Amended 2026-12-18: shutdown order is search first, then control withdrawal (ADR-0049). A
SIGTERM or SIGINT never leaves the search relay serving while the writer is fenced.

A successful result does not prevent later admission or authorize provider retirement, cache
release, replacement or replay. The implemented consumed-once admission latch and actual external service wiring still require
independent target qualification. Synthetic tests exercise this role without real cgroups.
