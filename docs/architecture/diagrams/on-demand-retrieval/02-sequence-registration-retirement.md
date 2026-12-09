# Sequence diagram — application registration retirement

SEQ-registration-retirement reconciles independently proved abandonment while retaining the original application plan and preventing dispatch replay.

```mermaid
sequenceDiagram
  title sd — UC40 Reconcile an abandoned registration
  participant O as Qualified application composition (pending)
  participant C as QbittorrentRegistration
  participant R as RegistrationRepository
  participant D as Application SQLite database
  participant P as Qualified local retirement observer (pending)
  O->>C: reconcileRetirement(attempt ID, observer, cancellation)
  C->>C: occupy existing registration channel
  C->>R: lookup durable retirement for exact client
  alt [already retired as not accepted]
    R-->>C: durable positive retirement
    C-->>O: retired without provider IO
  else [uncertain original plan and exact client]
    C->>P: readRetirement(immutable original plan, bounded signal)
    P-->>C: independent dispatcher and provider finality or no proof
    C->>C: check cancellation after observation
    C->>R: retireUnaccepted(original plan, evidence)
    R->>D: begin immediate transaction
    R->>D: reread current attempt and immutable registration
    R->>R: compare complete binding, dispatch time and evidence age
    alt [still uncertain and exact fresh positive evidence]
      R->>D: mark not_accepted retirement and reset local resolution
      R->>D: commit both transitions
      R-->>C: retirement recorded
      C-->>O: retired without cache or playback permission
    else [accepted concurrently, changed binding or missing evidence]
      R-->>C: no retirement transition
      C-->>O: uncertain
    end
  else [unknown, accepted or foreign-client plan]
    C-->>O: refused before provider observation
  end
  C->>C: release channel after underlying operation settles
```

The observer must independently establish permanently fenced dispatch and provider finality,
including saved-state non-reuse. Container removal and an absent torrent alone are insufficient.
Cancellation or timeout retains uncertainty and the occupied channel until actual observation
settles. The application preserves the registration row and resets local availability atomically;
another claim requires a new local resolution and current authorized demand. Accepted-generation
completion, cache release and actual operator/provider composition remain separate.
