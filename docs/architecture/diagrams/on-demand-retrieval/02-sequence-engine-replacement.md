# Sequence diagram — engine replacement on the Pi

SEQ-engine-replacement shows how the owner replaces the installed engine, and how the previous one comes back.

> **Feature**: epic #306, issue #643
> **Status**: implemented and tested on a computer, not run on the Pi
> **Related ADRs**: ADR-0053
> **Contract**: [spec § 11](../../specs/on-demand-retrieval.md#11-retrieval-session-564), rules S16 and S17
> **See also**: [retrieval session](02-sequence-retrieval-session.md), [Pi lifecycle](02-sequence-pi-staging-lifecycle.md)

```mermaid
sequenceDiagram
  title sd — Replace the installed engine (Pi)
  actor O as Owner (root shell on the Pi)
  participant R as Replacement command
  participant S as Session history and lock
  participant B as Builder of an engine
  participant F as /opt and the lifetime helper
  O->>R: replace (archive, sha256)
  R->>R: check the sha256, read the fixed file list only
  R->>S: take the session lock
  break [a session is open, or another command runs]
    R-->>O: refused, nothing changed
  end
  R->>F: delete what an interrupted run left, read the installed engine
  R->>B: does the installed engine list exactly its own files?
  B-->>R: yes, or no proof
  break [no proof, and the owner did not allow its deletion]
    R-->>O: refused, nothing changed
  end
  opt [the installed engine is not the one of the archive]
    R->>F: write the new engine beside it, sync
    R->>B: does the new engine list exactly its own files?
    break [no]
      R-->>O: refused, nothing changed
    end
    alt [installed engine whole]
      R->>F: set the older previous engine aside, rename this one to /opt/popcorntv-previous
    else [no proof, deletion allowed]
      R->>F: set it aside
    end
    Note over R,F: No engine is installed here, so nothing can start
    R->>F: rename the new engine to /opt/popcorntv, sync
  end
  R->>F: replace the lifetime helper by the one of the engine
  R->>F: delete what was set aside
  R->>S: release the lock
  R-->>O: digests of the installed and of the previous engine
  O->>O: plan a new generation, install its units, write its records
```

## Notes

- **Coming back**: `restore` takes the same lock and makes the same checks. It needs the digest of the previous
  engine, renames that engine to `/opt/popcorntv`, and deletes the engine that was there. Without the digest, it
  gives it and changes nothing.
- **Interruption**: at every moment, `/opt/popcorntv` is a whole engine or is absent. The same command
  finishes the work. After a cut replacement, `restore` also works: the older previous engine comes back unless the
  installed one had already taken its place.
- **Helper**: between the last rename and the new helper, the two do not match. A start compares them and refuses.
- **Old plans**: the session record holds the digest of the package it was planned with. The start compares it with the
  installed package before the session is spent (`session_package_mismatch`). This check already existed.
- **No proof**: a changed list, owner or mode, an unreadable file, or a builder that did not answer. The engine is
  deleted only with `--delete-damaged`, never kept as previous. Bytecode left by root is removed first: it is not a
  damage. A file whose text alone was changed by root is not detected: root is trusted (ADR-0053, C).
