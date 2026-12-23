# Sequence diagram — film recovery after a server restart

SEQ-film-recovery shows how a restarted server takes back its one film when the engine owns the file.

> **Feature**: epic #306, issue #566
> **Status**: implemented, not qualified on the Pi
> **Related ADRs**: ADR-0044, ADR-0053
> **See also**: [film file creation](02-sequence-film-file-creation.md),
> [cache recovery](02-sequence-cache-recovery.md)

```mermaid
sequenceDiagram
  title sd — Take back the film after a server restart
  participant S as PopCornTV server
  participant L as SQLite ledger
  participant E as Native engine
  participant C as Guarded client
  loop [every second while the engine runs]
    E->>L: check the film, its epoch and its rate grant
    E->>C: check the transfer
    opt [only the ledger changed during the check]
      E->>L: check everything once more
    end
    break [a check fails]
      E->>C: stop the client for good, close the channel
    end
  end
  S->>L: new epoch and film taken back, in one commit
  Note over S,L: no verified byte is kept
  opt [no file recorded for the reservation]
    S->>E: create_payload again, same generation
    E-->>S: identity of the empty file
    S->>L: check the file, record the identity
  end
  opt [rate grant of the previous epoch]
    S->>E: read, then stop
    E->>C: stop, read back the paused state
    E-->>S: paused
    alt [paused state read again, same grant]
      S->>L: delete exactly this grant, confirmed or pending
    else [pause not confirmed]
      Note over S,L: the grant stays and recovery fails
    end
  end
  S->>E: relocate, then promote
  E-->>S: measured again, nothing repeated
  S->>L: verify the bytes again
```

## Notes

- The grant of the previous epoch only bounds the running transfer until its own expiry. It never
  allows a start or a new rate.
- If the server stays away until the grant expires while the film runs, the engine stops the client.
  Recovery then fails, and a new session is needed (#564).
- A grant is pending when the answer to a start was lost. The transfer may then be running, so only a fresh
  paused state removes the grant.
- The server asks for no free space to take the film back: it adds no byte. The engine keeps its own
  rule: when the volume falls below its reserve, it stops the client, and a new session is needed (#564).
- The second look covers reads only. If the epoch changes while a start, stop, rate, relocation or
  promotion command runs, the engine stops the client, because the effect of that command is
  uncertain. A film creation is the exception: it is asked again.
- The stop and the first look may each take 45 seconds, because the engine checks everything first.
- The new epoch may be written in the middle of a check. The engine then checks everything once more, and
  stops the client only if that check fails too.
- An uncertain relocation or promotion is refused, never repeated.
