# Sequence diagram — source preparation composition

SEQ-source-preparation joins fresh private search evidence to metainfo admission and replay-free stopped registration without allocating cache bytes.

```mermaid
sequenceDiagram
  title sd — UC40 Prepare one exact movie source
  participant E as MovieRetrievalEngine
  participant P as MovieSourcePreparation
  participant T as MovieRetrievalTargetRepository
  participant R as RegistrationRepository
  participant S as SourceSearchRepository
  participant M as ProwlarrMetainfoReader
  participant N as Native source observer (construction pending)
  participant X as Qualified Prowlarr proxy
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
    P->>P: Filter unsupported locators and rank deterministically
    loop At most 3 candidates while bytes unavailable
      P->>P: Capture one immutable scalar selection
      P->>M: read(selection, scoped fetch predicate, signal)
      M->>S: Resolve fresh private key-free proxy path
      M->>N: Qualify exact proxy/source/VPN byte and rate policy
      N-->>M: Fresh instance, image, namespace and policy observation
      M->>P: Recheck fetch predicate after awaited qualification
      P-->>M: Current permission or refusal
      M->>X: Fixed download GET with header-only authentication
      X-->>M: Torrent body or refused redirect/error
      M->>M: Bound bytes and drain actual HTTP/body cleanup
      M->>N: Reobserve source and exact proxy before publishing bytes
      N-->>M: Fresh matching observation or withdrawal
      M-->>P: Bounded unadmitted bytes or unavailable
      P->>P: Revoke fetch predicate on every reader settlement
      P->>R: Recheck original attempt and current demand
      P->>S: Recheck exact candidate freshness
    end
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

The private path contains no API key and is never returned by public status routes. The initial
reader refuses every redirect, including magnets. Its native proxy/source observer remains a
required independently qualified activation port; the local HTTP connection alone proves no
VPN egress. The reader's twenty-second private deadline and body limits do not grant media
readiness; metainfo admission and actual media/caption inspection remain later boundaries.
