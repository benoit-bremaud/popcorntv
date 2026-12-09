# Sequence diagram — source preparation composition

SEQ-source-preparation joins fresh private search evidence to metainfo admission and replay-free stopped registration without allocating cache bytes.

```mermaid
sequenceDiagram
  title sd — UC40 Prepare one exact movie source
  participant E as Qualified source engine (pending)
  participant P as MovieSourcePreparation
  participant T as MovieRetrievalTargetRepository
  participant R as RegistrationRepository
  participant S as SourceSearchRepository
  participant M as Qualified private metainfo reader (pending)
  participant Q as QbittorrentRegistration
  E->>P: prepare(target ID, movie ID, cancellation)
  P->>P: occupy bounded source channel
  P->>T: verify original movie target
  P->>R: discover original active target attempt
  alt [original attempt exists]
    P->>Q: reconcile(original attempt ID)
    Q-->>P: existing outcome without redispatch
  else [no attempt and client channel permits new preparation]
    P->>R: require fresh missing-file resolution and current authorized demand
    P->>S: read fresh private candidates
    P->>P: capture one deterministic valid scalar selection
    P->>M: read(selection, scoped current-fetch predicate, signal)
    M->>P: recheck predicate after native proofs and before source IO
    P-->>M: current permission or refusal
    M-->>P: bounded unadmitted bytes or unavailable
    P->>P: revoke fetch predicate on every reader settlement
    P->>R: recheck original attempt and current demand
    P->>S: recheck exact candidate freshness
    alt [same current evidence and bounded bytes]
      P->>Q: submit(exact reference, size, source ID, copied bytes)
      Q->>Q: admit metainfo before claim and sole dispatch
      Q-->>P: accepted registration or retained uncertainty
    else [concurrent attempt, cancelled or changed evidence]
      P-->>E: reconcile original attempt or refuse without submission
    end
  end
  P-->>E: preparation result without cache or start permission
  P->>P: release source slot after actual operation settles
```

Cancellation suppresses later submission and keeps the slot occupied while private IO remains
unsettled. Durable pending dispatch blocks metadata for another target even after controller
restart. Registered preparation still needs owned cache admission, qualified download-view
handoff and the running source engine before playback can become available.
