# Sequence diagram — first complete movie journey

This local implementation sequence realizes the first verified movie profile inside UC40.

- Stable ID: SEQ-complete-movie.
- Contract: [first complete movie inspector](../../specs/on-demand-retrieval.md#first-complete-movie-inspector).
- Related decisions: ADR-0034, ADR-0043, ADR-0044, ADR-0046.
- Scope: real domain/media pipeline with mandatory qualified external edges; startup activation remains pending.

```mermaid
sequenceDiagram
  title sd — First complete movie (SEQ-complete-movie)
  actor Viewer
  participant API as Authenticated routes
  participant Scheduler as RetrievalScheduler
  participant Runtime as MovieRetrievalEngine
  participant Native as Qualified native transport
  participant Cache as RetrievalCache
  participant Inspector as CompletedMovieInspector
  participant Media as FFprobe and FFmpeg
  participant Playback as SessionManager

  Viewer->>API: Open movie sheet
  API->>Scheduler: request(sheet demand)
  Scheduler->>Runtime: apply(finite grant)
  Runtime->>Native: Admit metainfo and register stopped
  Native-->>Runtime: Exact stopped registration proof
  Runtime->>Cache: Reserve and pin generation
  Runtime->>Native: Relocate, set rate, start
  Native-->>Runtime: Observed owned transfer
  API-->>Viewer: 202 retrieving
  loop Readiness polling
    Viewer->>API: GET movie readiness
    API->>Inspector: inspect(exact generation)
    Inspector->>Native: Fresh owned layout and policy
    alt All piece hints present and no cached evidence
      Inspector-)Inspector: Begin bounded background preparation
      Inspector-->>API: Inspection pending
      API-->>Viewer: 202 waiting
      Inspector->>Cache: Operation pin and verified descriptor reads
      Inspector->>Media: Probe hashed prefix, extract complete French captions
      Media-->>Inspector: Actual metadata, verified EOF and child close
      Inspector->>Cache: Drain private IO and release operation pins
      Inspector->>Inspector: Retain identity-bound evidence
    else Matching prepared evidence
      Inspector->>Cache: Freshly hash startup window
      Inspector->>Native: Fresh policy readback
      alt Bytes and policy valid
        Inspector-->>API: Real media and complete caption evidence
        API-->>Viewer: 200 buffered
      else Changed bytes, identity or policy
        Inspector-->>API: Unavailable
        API-->>Viewer: 503 unavailable
      end
    end
  end
  Viewer->>API: POST movie playback
  API->>Inspector: Recheck admission evidence
  API->>Playback: Open owned session and playback pin
  Playback->>Cache: Feed freshly hashed pieces to decoder
  Playback->>Media: Generate HLS through verified pipe
  API-->>Viewer: 201 playlist and session-owned WebVTT
  Viewer->>API: Close playback session
  API->>Playback: Stop decoder and drain actual input
  Playback->>Cache: Release exact playback pin
```

The test substitutes provider/native/physical edges only. Real provider acquisition, browser
rendering and deployment acceptance need separate evidence on the qualified runtime.
