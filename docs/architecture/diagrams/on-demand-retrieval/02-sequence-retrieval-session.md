# Sequence diagram — retrieval session start and close

SEQ-retrieval-session proposes how one owner-run command starts a complete retrieval session, and
how a session is closed before the next one.

> **Feature**: epic #306, issue #564
> **Status**: proposed, not implemented, not qualified on the Pi
> **Related ADRs**: ADR-0035, ADR-0048, ADR-0049, ADR-0053
> **Contract**: [spec § 11](../../specs/on-demand-retrieval.md#11-retrieval-session-564)
> **See also**: [lifecycle](02-sequence-pi-staging-lifecycle.md),
> [writer launch](02-sequence-registration-launch.md),
> [external withdrawal](02-sequence-external-withdrawal.md)

The session command runs as root from an installed root-owned copy. Steps marked (1000) run as
uid and gid 1000, because the lifecycle code refuses root.

## Prepare a session

```mermaid
sequenceDiagram
  title sd — Prepare a retrieval session (owner-run)
  actor O as Owner (root shell on the Pi)
  participant C as Session command
  participant L as Tracked retrieval lifecycle
  participant D as Docker
  participant F as Dedicated storage
  O->>C: plan
  C-->>O: new generation, fields expected in the owner records
  O->>O: write the qualification, network policy and Prowlarr key records
  O->>C: start (generation)
  C->>C: check records, cgroup driver, no open session, generation never issued
  alt [any check fails]
    C-->>O: refuse, nothing created
  else [all pass]
    C->>C: write the durable issued marker
    C->>F: apply the installation layout, no submount
    C->>F: create journal and initial client settings (1000)
    C->>L: install, then start (1000)
    L->>D: gateway up, client created stopped, Prowlarr up
    L-->>C: exact ids, gateway namespace
    C->>C: write engine and server configs, install units, reload systemd
    C->>F: apply the runtime layout, then check it
    Note over C,F: Continues in "Start the engine and the client"
  end
```

## Start the engine and the client

```mermaid
sequenceDiagram
  title sd — Start the engine and the guarded client
  participant C as Session command
  participant S as systemd
  participant H as Root lifetime helper
  participant E as Native engine
  participant D as Docker
  C->>C: write the single-use permit, without the group identity
  C->>S: start the engine unit
  S->>H: consume the permit
  H-->>S: consumed, or refused if already spent
  S->>E: run the engine, sockets closed
  E->>E: install the stop handlers
  C->>S: start the writer slice, bound to the engine
  C->>C: write the ownership record with the slice device and inode
  E->>E: wait for the ownership record {t ≤ 30 s}, then load the configs
  E->>E: verify its own unit, the slice and the installed files
  E->>E: prepare the client {t ≤ 5 s}, commit the launch intent
  E->>D: start the exact client once {t ≤ 20 s}
  alt [client running, network and lifetime confirmed]
    E->>E: open control.sock and search.sock
    C->>S: poll the unit state and both sockets {t ≤ 60 s}
    S-->>C: active, sockets present
    Note over C: Report ready. The owner starts the staging server last.
  else [timeout, refusal or unknown result]
    E->>D: stop the exact client
    E-->>S: exit with an error
    S-->>C: unit not active
    Note over C: Report the session as spent. Close it before a new one.
  end
```

## Close a session

```mermaid
sequenceDiagram
  title sd — Close a retrieval session (owner-run)
  actor O as Owner (root shell on the Pi)
  participant C as Session command
  participant S as systemd
  participant E as Native engine
  participant L as Tracked retrieval lifecycle
  participant F as Dedicated storage
  O->>C: close, with explicit consent if the session holds films
  C->>C: require the staging server stopped
  opt [engine still running]
    C->>S: send SIGTERM to the engine process only
    S->>E: SIGTERM
    E->>E: drain, stop the client, confirm its exit
    E-->>S: exit code
  end
  C->>L: stop Prowlarr, client, gateway (1000)
  L-->>C: state of each recorded id
  alt [an id is running, missing or unconfirmed]
    C-->>O: refuse, delete nothing
  else [all stopped]
    C->>F: apply the installation layout
    C->>F: write the closing record with the exact list to delete
    C->>L: remove the exact stopped containers (1000)
    C->>F: archive the journal and client state
    C->>F: delete only the listed files, by path, device and inode
    C->>C: mark the session closed
    C-->>O: closed, a new session may be planned
  end
```

## Notes

- Closing can be run again after an interruption. It resumes from the closing record.
- The engine launches the client itself. A second process would take the installation lock, which
  is not waited for: the engine's one-second supervision would then refuse and shut it down. For
  the same reason, the command checks for an open session without taking that lock.
- The ownership record comes after the slice starts. Its inode cannot be known before, because the
  slice can only be active while the engine is.
- Closing signals the engine process instead of running `systemctl stop`. A stop is expected to
  stop the bound slice first, and so remove the evidence the engine needs to confirm the client's
  exit. This order is read from the unit definitions and must be proven on disposable units.
- After a reboot or a crash the engine is already gone. Closing starts at the container step.
