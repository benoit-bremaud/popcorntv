# Sequence diagram — film removal on the Pi

SEQ-film-removal shows how the close command deletes the film of a retrieval session, once nothing
else can write in the film folder.

> **Feature**: epic #306, issue #580
> **Status**: delivery 1 implemented and tested on a computer, not run on the Pi
> **Requirements**: REQ-46, REQ-51, REQ-52, REQ-53
> **Related ADRs**: ADR-0045, ADR-0053
> **See also**: [deletion sweep](07-activity-deletion.md), [owned eviction](02-sequence-cache-eviction.md),
> [film file creation](02-sequence-film-file-creation.md), [retrieval session](02-sequence-retrieval-session.md)

```mermaid
sequenceDiagram
  title sd — Delete the film when a session closes (Pi)
  actor O as Owner (root shell on the Pi)
  participant C as Session command
  participant P as Removal step (uid 1000)
  participant J as Private operator journal
  participant F as Dedicated storage
  O->>C: close (generation)
  C->>C: take the session lock, require the staging server stopped
  C->>P: look at the film folders, change nothing
  P-->>C: no film, one exact film, or refusal
  break [an unknown entry, or more than one film]
    C-->>O: refuse, nothing changed
  end
  break [one film, and the owner did not name it]
    C-->>O: refuse, give its generation and size, nothing changed
  end
  C->>C: withdraw the engine, remove every container, apply the installation layout
  C->>P: remove the named film {t ≤ 300 s}
  P->>P: take the installation lock, look again
  P->>J: read the film recorded by the engine
  alt [the name, the folder or the file does not match]
    P-->>C: refused, nothing deleted
    C-->>O: refuse, close can be run again
  else [exact match]
    P->>F: write the film to delete in the session archive, sync
    P->>F: delete the file, then its empty folder, sync the parent
    P->>F: check that the folder is empty, measure its free space
    P-->>C: free bytes
    C->>C: archive the session, mark it closed
    C-->>O: closed, free bytes
  end
```

## Notes

- **Why the close command.** The server, the engine and every container are already gone, so nothing
  else can write or play the film. The step has no root right. It can reach the whole storage and the
  network, so it checks the exact film instead of being isolated from the rest.
- **Consent.** The server is stopped, so the command cannot know whether the film is a favourite. The
  owner checks it in PopCornTV before stopping the server, then names the film. Deleting a favourite here
  is the owner's choice.
- **Exact film.** Folder and file must be private, on the same filesystem, alone, and have the inode
  numbers that the engine recorded. The device number is not compared, because it can change after a
  reboot. An interrupted creation has no recorded file: it is deleted only while it is empty.
- **Interruption.** The film to delete is written in the archive before anything is deleted. The same
  command finishes the work. Another film in its place is refused.
- **Space.** Under a project quota, the free space of this folder is the space left in the quota.
- **Server record.** The server still knows the film. The next start names the removed containers in the
  server's root-owned configuration, and the server then forgets the films of these clients only (rule
  S9). Without that, retrieval does not start; the library stays available (#579).

## Delivery order

1. **Delete when a session closes**: this diagram, with rule S9.
2. **Delete without the owner**, 48 h after the last playback or within the hour after a dislike. It
   needs point 1 below.
3. **Trim** a favourite to its first third and carry it over to the next session. It needs point 2.

## Open points for the next deliveries

1. **Start without the owner.** Proposal, not decided: a timer that also runs at boot and reads the
   pending removals (480/500). A unit bound to the end of the engine misses a removal cut by a reboot
   (380). Using both is almost equal (470, and ahead when speed counts slightly more), but it adds a
   second path. Every run takes the same lock as the start and the close. The delay of the timer, the
   stop and one retry must fit in the hour. The server refuses new readers before the removal, and a
   film that is playing is never removed.
2. **Kept favourites.** Rule S8 says that cached films are not carried over. The owner's rule says that
   a favourite keeps its first third, so S8 needs an exception.
   - The new session adopts the file through one single-use record: old and new generation, storage and
     file identity, source, pieces, kept bytes and favourite. The kept pieces are checked again. An
     unclear or repeated adoption is refused, and the file is not deleted.
   - The trim frees the bytes after the kept pieces. It rounds up to whole pieces: with 10 MiB in
     pieces of 1 MiB, it keeps 4 MiB. Rounding down would leave the favourite's goal unmet, and the
     scheduler would download and trim again without end.
   - The server forgets the freed pieces first. A check of the file that ends later changes nothing.
   - One session serves one film, and `CacheRepository.reserve` refuses a second one. A kept favourite
     must stay counted in the space without blocking the other films.
