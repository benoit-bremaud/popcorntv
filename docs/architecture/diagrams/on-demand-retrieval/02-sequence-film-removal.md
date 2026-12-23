# Sequence diagram — film removal on the Pi

SEQ-film-removal shows how one retrieved film is deleted, or trimmed to its first third, once nothing
else can write in the film folder.

> **Feature**: epic #306, issue #580
> **Status**: proposed, not implemented
> **Requirements**: REQ-46, REQ-51, REQ-52, REQ-53
> **Related ADRs**: ADR-0045, ADR-0053
> **See also**: [deletion sweep](07-activity-deletion.md), [owned eviction](02-sequence-cache-eviction.md),
> [film file creation](02-sequence-film-file-creation.md), [retrieval session](02-sequence-retrieval-session.md)

```mermaid
sequenceDiagram
  title sd — Delete or trim one film (Pi)
  participant V as PopCornTV server
  participant E as Native engine
  participant J as Private operator journal
  participant D as Docker
  participant R as One-shot removal tool
  participant F as Film folder
  V->>V: check that nobody plays the film, commit the claim, refuse new playbacks
  opt [trim]
    V->>V: forget every verified range after the first third, commit
  end
  V->>E: remove (binding, file identity, delete or trim, bytes to keep)
  E->>E: authenticate, check the time window, take the installation lock
  E->>J: commit the intent with the exact file identity
  E->>D: stop the client, then remove it by exact id
  alt [the client is not proven removed]
    E-->>V: unavailable, the intent stays, nothing is deleted
  else [no writer is left]
    E->>D: run the tool once, no network, film folder only {t ≤ 60 s}
    D->>R: grant: generation, identities, action, bytes to keep, expiry
    R->>R: check the grant, the folder, the owner and the project
    alt [the file or the folder is not the expected one]
      R-->>E: refused, nothing changed
    else [delete]
      R->>F: delete the file, then its empty folder, sync the parent
      R-->>E: receipt with the identities
    else [trim]
      R->>F: free the bytes after the first third, keep the size, sync
      R-->>E: receipt with the identities and the allocated bytes
    end
    E->>F: read the result through its own read-only view
    E->>E: measure the space again on the same file tree
    alt [the result matches the intent]
      E->>J: commit the end of the removal
      E-->>V: done, measured space
      V->>V: release the reservation, or keep the first third, commit
    else [refusal, disagreement or timeout]
      E-->>V: unavailable, the intent stays
    end
  end
```

## Notes

- The tool is a new container for each removal. It has no network, no Docker access and no secret. It
  sees the film folder and nothing else, and it stops by itself.
- The tool acts on one generation. It never lists, guesses or deletes another file. An unknown entry
  in the folder is a refusal.
- **Interruption.** The intent is written before the client is stopped, so the same request finishes
  the work. If the file is already gone, this counts as done only when the intent, the removed client
  and the parent folder identity agree. An absent file without an intent is an error.
- **Trim.** The file keeps its size and its identity, and only its blocks are freed. The server forgets
  the verified ranges first: otherwise it could play empty bytes.
- A film that is playing is never removed. The claim is refused while a lease is active.

## Open points before the code

1. **Engine supervision.** The engine shuts down when its client disappears. The removal must be an
   expected exit, and it must end before the engine stops.
2. **Session.** One client serves one film today (fact 8 of the specification § 11). A removed client
   ends the session, and the next film needs a new one.
3. **Kept favourites.** Rule S8 says that cached films are not carried over to a new session. The
   owner's rule says that a favourite keeps its first third. Closing must keep that film, never delete
   it to make the close pass, so S8 and the empty-folder check of the close must change.
