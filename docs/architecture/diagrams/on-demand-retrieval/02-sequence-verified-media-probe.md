# Sequence diagram — verified media probe

SEQ-verified-media-probe derives bounded metadata from freshly verified owned bytes without opening a sparse path in a decoder.

```mermaid
sequenceDiagram
  title sd — UC40 Inspect the verified movie prefix
  participant A as Qualified movie composition
  participant P as VerifiedGenerationProber
  participant C as Cache ledger and confined files
  participant H as Existing piece hash reader
  participant F as Pipe-only FFprobe
  A->>P: exact accepted binding and admitted piece layout
  P->>C: recheck generation identity and acquire operation pin
  P->>C: hold confined descriptor
  loop until prefix budget, EOF or first missing/corrupt piece
    P->>H: read and rehash next exact piece
    H-->>P: verified private bytes or unavailable
  end
  P->>P: require complete front metadata boxes within verified prefix
  alt [complete supported front metadata]
    P->>F: bounded private stdin bytes, fixed pipe-only MP4 arguments
    F-->>P: bounded metadata or failure/cancellation
    P->>F: await actual child close on every outcome
    P->>C: recheck original generation and epoch
  end
  P->>C: close descriptor before releasing exact operation pin
  P-->>A: bound metadata or unavailable; no playback/caption/encryption grant
```
