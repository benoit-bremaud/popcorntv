# Sequence diagram — retrieval session start and close

SEQ-retrieval-session shows how one owner-run command starts a complete retrieval session, and
how a session is closed before the next one.

> **Feature**: epic #306, issue #564
> **Status**: start and close implemented, also with a film (#580), not qualified on the Pi
> **Related ADRs**: ADR-0035, ADR-0048, ADR-0049, ADR-0053
> **Contract**: [spec § 11](../../specs/on-demand-retrieval.md#11-retrieval-session-564)
> **See also**: [lifecycle](02-sequence-pi-staging-lifecycle.md),
> [writer launch](02-sequence-registration-launch.md),
> [external withdrawal](02-sequence-external-withdrawal.md),
> [source set-up](02-sequence-indexer-setup.md)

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
  C-->>O: new generation, the durable folders are created the first time
  O->>O: install the units of this generation, reload systemd
  O->>O: write the session record and the Prowlarr key record
  O->>C: start (generation)
  C->>C: take the session lock, without waiting
  C->>C: check records, units, server stopped, no open session, generation never issued
  C->>L: check storage, cgroup driver, gateway roles, Prowlarr login, network plan and images (1000)
  alt [lock held or any check fails]
    C-->>O: refuse, nothing created
  else [all pass]
    C->>C: write the durable issued marker
    C->>F: apply the installation layout, no submount
    C->>F: create journal and initial client settings (1000)
    C->>L: install, then start (1000)
    L->>D: gateway up, client created stopped, Prowlarr up
    L-->>C: exact ids of the client and the gateway, gateway namespace
    C->>C: write the engine and server configs with these ids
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
  S->>H: rename the permit to spent
  break [permit missing, revoked or already spent]
    H-->>S: refused, the engine never runs
    S-->>C: unit failed
    Note over C: Abort at once. The session must be closed.
  end
  S->>E: run the engine, sockets closed
  E->>E: install the stop handlers
  C->>S: start the writer slice, bound to the engine
  C->>C: write the ownership record with the slice device and inode
  E->>E: wait for the ownership record {t ≤ 30 s}, then load the configs
  E->>E: verify its own unit, the slice and the installed files
  E->>E: prepare the client {t ≤ 5 s}, commit the launch intent
  E->>D: start the exact client once {t ≤ 20 s}
  alt [client running, network and lifetime confirmed]
    E->>E: listen on control.sock and search.sock after its first supervision
    C->>S: poll the unit state and both listening sockets {t ≤ 60 s}
    S-->>C: active, both sockets listening
    Note over C: Report ready. A source is set up now (SEQ-indexer-setup). The owner starts the staging server last.
  else [timeout, refusal or unknown result]
    E->>D: stop the exact client
    E-->>S: exit with an error
    S-->>C: unit not active
    Note over C: Report the session as spent. Close it before a new one.
  end
```

## Stop everything before closing

```mermaid
sequenceDiagram
  title sd — Close a retrieval session, part 1 — stop
  actor O as Owner (root shell on the Pi)
  participant C as Session command
  participant S as systemd
  participant E as Native engine
  participant L as Tracked retrieval lifecycle
  O->>C: close (generation), with consent if the session holds films
  C->>C: take the session lock, without waiting
  break [lock held by another start or close]
    C-->>O: refuse, nothing changed
  end
  C->>C: require the staging server stopped
  C->>C: write the closing record, with the digest of tracked.json
  C->>C: rename the permit to revoked
  Note over C: One rename wins. A spent permit means that the engine may have started.
  C->>S: cancel a start job that is still queued, read the unit state
  opt [engine running or starting]
    C->>S: send SIGTERM to the engine process only
    S->>E: SIGTERM
    E->>E: drain, stop the client, confirm its exit
    E-->>S: exit code
  end
  C->>S: confirm no job and unit inactive {t ≤ 60 s}
  C->>L: stop Prowlarr, client, gateway (1000)
  L-->>C: state of each recorded id
  alt [unit active, or an id running or unconfirmed]
    C-->>O: refuse, delete nothing
  else [an id missing without the confirmation of the owner]
    C-->>O: refuse, delete nothing, list every id of the session
  else [all stopped]
    C->>C: record each id as stopped
    Note over C: Continues in "Remove and archive"
  end
```

## Remove and archive

```mermaid
sequenceDiagram
  title sd — Close a retrieval session, part 2 — remove and archive
  actor O as Owner (root shell on the Pi)
  participant C as Session command
  participant L as Tracked retrieval lifecycle
  participant D as Docker
  participant F as Dedicated storage
  loop [each recorded id: Prowlarr, client, gateway]
    C->>C: write "removing" for this id, durably
    C->>L: remove the exact stopped container, never forced (1000)
    L->>D: remove, then inspect the id
    D-->>L: answer
    alt [Docker answers that the id does not exist]
      L-->>C: absent
      C->>C: write "removed" for this id, durably
    else [still present, or no clear answer]
      C-->>O: refuse, close can be run again
    end
  end
  C->>F: apply the installation layout
  opt [the owner named the film of the session]
    C->>F: write the film to delete, then delete only that one (1000)
    Note over C,F: Detail in SEQ-film-removal
  end
  C->>C: rename the server config if it names this client
  C->>F: archive the journal and the client state under the generation
  C->>F: move tracked.json to the same archive, if its digest matches
  C->>C: mark the session closed, release the lock
  C-->>O: closed, a new session may be planned
```

## Notes

- Start and close hold one session lock for their whole run, across all generations. It is a root-owned
  file, separate from the installation lock used by the engine. The kernel frees it after a crash, and
  the durable markers then tell which step comes next.
- Closing can be run again after an interruption. It resumes from the closing record:

  | Recorded state of an id | Docker says | Result |
  |---|---|---|
  | not removed yet | absent | refuse and list the ids. Once the owner confirms them all, write "missing", then go on |
  | missing | present again | refuse |
  | removing | present and stopped | remove again |
  | removing | absent | the id is gone after a durable intent: write "removed" |
  | removing or removed | present and running | refuse |
  | removed | absent | next id |

- "Removing" and an absent id prove the absence after a durable intent, not who removed the container.
  Nothing is released on that alone: the intent must name this generation and this exact id, and every
  other stop and removal proof of the session must be present.
- A session that holds a film closes only once the owner names this film. An unknown file is a refusal.
- A start job that systemd already runs is not cancelled: its unit would go on without its job.
  Closing waits for the refused permit to end it.
- The server configuration is retired only when it names the exact client of this session.
- `tracked.json` is moved last. If it is missing, closing accepts it only when the archive of this
  generation holds a copy with the recorded digest. While it is in place, a second installation is refused.
- A launch with an unknown result stays uncertain, even after a stop: Docker may still act on the late
  request. No writer receipt is ever given for it. Only the removal of the exact container ends that
  risk, so files are deleted after every id is removed.
- A stopped container does not release the cache or the quota. Only deleted files do, and the quota is
  measured again afterwards.
- The engine launches the client itself. A second process would take the installation lock, which
  is not waited for: the engine's one-second supervision would then refuse and shut it down. For
  the same reason, the command checks for an open session without taking that lock.
- The ownership record comes after the slice starts. Its inode cannot be known before, because the
  slice can only be active while the engine is.
- Closing signals the engine process instead of running `systemctl stop`. A stop is expected to
  stop the bound slice first, and so remove the evidence the engine needs to confirm the client's
  exit. Disposable user units confirmed this order.
- After a reboot the permit has vanished with `/run`, and it named the previous boot, so no engine can
  use it. After a reboot or a crash, closing still checks the unit, then starts at the container step.
