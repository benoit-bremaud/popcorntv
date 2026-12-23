# Sequence diagram — film file creation

SEQ-film-file-creation shows how the engine creates the empty film file that the server reserved,
in the only folder that the client can later write.

> **Feature**: epic #306, issue #566
> **Status**: engine and server sides implemented, not qualified on the Pi
> **Related ADRs**: ADR-0048, ADR-0053, ADR-0054
> **See also**: [film recovery](02-sequence-film-recovery.md),
> [source preparation](02-sequence-source-preparation.md),
> [stopped relocation](02-sequence-stopped-relocation.md),
> [writable mount](02-sequence-writable-mount-primitive.md)

```mermaid
sequenceDiagram
  title sd — Create the film file of one generation
  participant V as PopCornTV server
  participant E as Native engine
  participant J as Private operator journal
  participant D as Docker
  participant H as Fixed film helper (in the guarded client)
  participant F as Film folder
  V->>V: reserve the space for the generation, commit
  V->>E: create_payload (binding with its generation)
  E->>E: authenticate, check the time window, take the installation lock
  E->>J: require the completed registration, no promotion, no retirement
  E->>D: observe the client: exact id, settled launch, read-only view
  alt [another generation recorded for this attempt, or any check fails]
    E-->>V: unavailable, nothing created
  else [first request, or the same generation again]
    E->>J: commit the intent: attempt, generation, client
    E->>D: run the fixed helper once {t ≤ 5 s}
    D->>H: grant: generation, folder identity, project, expiry
    H->>H: check the grant, clone the view privately, make only the clone writable
    H->>H: give up the right to exceed the quota
    H->>F: create the folder and the empty file as uid 1000, sync both
    H-->>E: device, inode, folder inode
    E->>D: observe again: same client, view still read-only
    E->>F: read the same identity through its own read-only view
    alt [all agree]
      E->>J: commit the identity
      E-->>V: device, inode, folder inode
      V->>F: read the same identity through its read-only view
      V->>V: record the identity, commit
      Note over V,E: Pin and relocation follow
    else [refusal, timeout or disagreement]
      E-->>V: unavailable, the intent stays
      Note over V: The reservation stays. The server can ask again for the same generation.
    end
  end
```

## Notes

- The path is always `transfer/downloads/<generation>/payload`. No path crosses the socket.
- The folder has mode 0700 and the file 0600, both owned by uid 1000, with one link and size 0.
- The writable clone is never attached to a folder, so the client keeps a read-only view. The clone
  disappears with the helper.
- The generation is the durable key of the operation. Each attempt is signed with a new request id.
- A repeated request returns the same identity only if the file is still empty and unchanged. Once
  the identity is in the journal, the file must match it. A foreign or non-empty file is refused.
- An interruption after the folder or the file is created leaves the intent. The next request
  completes it. Nothing is deleted automatically.
- At start-up the server asks again for a reservation without a recorded file. It never releases such a
  reservation, because the file may exist.
- The server never holds a database transaction open while it waits for the engine.
- **Deletion is not covered.** The engine confirms a retirement only after the client container is
  removed, so a helper in that container cannot delete the film afterwards.
