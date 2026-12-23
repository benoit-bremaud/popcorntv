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
  participant S as Removal step
  participant D as Docker
  participant R as One-shot removal tool
  participant F as Film folder
  V->>V: check that nobody plays or checks the film, commit the claim, refuse new readers
  opt [trim]
    V->>V: forget every piece that is not fully inside the first third, commit
  end
  V->>E: remove (binding, file identity, delete or trim, bytes to keep)
  E->>E: authenticate, check the time window, take the installation lock
  E->>J: commit the intent with the exact file identity
  E-->>V: accepted, not done
  E->>D: stop the client
  Note over E: the engine withdraws and stops
  S->>S: require the stopped engine and the installation lock
  S->>J: read the intent
  S->>D: remove the client by exact id
  alt [the engine or the client is not proven gone]
    Note over S,F: the intent stays, nothing is deleted
  else [no writer is left]
    S->>D: run the tool once, no network, film folder only {t ≤ 60 s}
    D->>R: grant: generation, identities, action, bytes to keep, expiry
    R->>R: check the grant, the folder, the owner and the project
    alt [delete]
      R->>F: delete the file, then its empty folder, sync the parent
    else [trim]
      R->>F: free the bytes after the kept pieces, keep the size, sync
    else [the file or the folder is not the expected one]
      Note over R,F: refused, nothing changed
    end
    R-->>S: receipt or refusal
    S->>F: read the result through a read-only view
    S->>S: measure the space again on the same file tree
    opt [the result matches the intent]
      S->>J: commit the end of the removal and the measured space
    end
  end
  V->>J: read the result through the fixed read-only record
  V->>V: release the reservation, or keep the first third, commit
```

## Notes

- **Why a separate step.** The engine shuts down as soon as its client disappears
  (`retrieval_native_service.py`), so a removal inside the engine could be cut in the middle. The
  step runs after the engine has stopped, and it depends only on the intent in the journal.
- The tool is a new container for each removal. It has no network, no Docker access and no secret. It
  sees the film folder and nothing else, and it stops by itself.
- The tool acts on one generation. It never lists, guesses or deletes another file. An unknown entry
  in the folder is a refusal.
- **Interruption.** The claim and the intent survive a restart until the receipt and the space agree.
  Running the step again finishes the work. If the file is already gone, this counts as done only when
  the intent, the removed client and the parent folder identity agree. An absent file without an
  intent is an error.
- **Trim.** The file keeps its size and its identity, and only its blocks are freed. A piece that is cut
  is never kept as complete. A check of the file that was already running must end, or be refused,
  before the trim: its late result could mark freed bytes as good.
- **Kept bytes.** The trim keeps whole pieces and rounds up, so at least one third stays verified. With a
  film of 10 MiB in pieces of 1 MiB, it keeps 4 MiB. Rounding down would leave the favourite's goal
  unmet (`favouriteThirdFull`), and the scheduler would download and trim again without end.
- **Server restart.** `beginRecovery` refuses a pending eviction today. The server must read the
  removal record before its normal recovery. A missing or foreign record keeps the space reserved.
  Reading the same record twice releases the space once.
- A film that is playing is never removed. The claim is refused while a lease is active.

## Delivery order

1. **Delete when a session closes.** The close command already proves that the server, the engine and
   every container are gone, so it is the first user of the tool. It lists the exact film, asks for
   the owner's consent (rule S8), then deletes it. A favourite is refused, never deleted instead.
2. **Delete without the owner**, 48 h after the last playback or within the hour after a dislike.
   This needs point 1 below.
3. **Trim** a favourite and carry it over to the next session. This needs points 2 and 3 below.

## Tests required

- Stop the machine after the intent, after the client is removed, after the file is deleted and before
  the end is recorded. Each time, running the step again finishes the same removal.
- Restart the server before it reads the record, then read the same record twice.
- Refuse a missing, foreign or changed file, an unknown entry, and a client that is still present.
- Trim at a size that is not a multiple of the pieces, then schedule again: no new download.
- A check of the file that ends after the trim changes nothing.
- Keep favourite A, then ask for film B: A stays counted in the space, and B is not blocked.

## Open points before the code

1. **Start of the step.** It must run without the owner, because the limits are 48 h and 1 h. Proposal,
   not decided: a timer that also runs at boot and reads the pending intents (480/500). A unit bound to
   the end of the engine misses a removal cut by a reboot (380). Using both is almost equal (470, and
   ahead when speed counts slightly more), but it adds a second path. Every run takes the same lock
   as the start and the close, and reads the intent again under it. The delay of the timer, the stop
   and one retry must fit in the hour.
2. **Session.** One client serves one film today (fact 8 of the specification § 11). A removed client
   ends the session, and the next film needs a new one. The server also refuses a second film as soon
   as one is recorded (`CacheRepository.reserve`), so a kept favourite would block every other film.
3. **Kept favourites.** Rule S8 says that cached films are not carried over to a new session. The
   owner's rule says that a favourite keeps its first third, so S8 needs an exception. The new session
   adopts the file through one single-use record: old and new generation, storage and file identity,
   source, pieces, kept bytes and favourite. The kept pieces are checked again before use. An unclear or
   repeated adoption is refused, and the file is not deleted.
