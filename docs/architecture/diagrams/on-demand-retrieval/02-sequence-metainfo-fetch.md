# Sequence diagram — bounded VPN metainfo acquisition

SEQ-metainfo-fetch obtains private unadmitted metadata through the search relay (ADR-0049, amended 2026-12-18) without registering a transfer or allocating cache bytes.

```mermaid
sequenceDiagram
  title sd — UC40 Fetch bounded metainfo for a candidate by locator
  participant E as Source engine (server)
  participant T as native-search-transport
  participant S as NativeSearchServer (search.sock, v7)
  participant G as ProwlarrGateway
  participant N as RegistrationNetworkInspector
  participant X as ProductionEnforcementReader
  participant C as client-prowlarr-guard in client container
  participant P as Prowlarr in VPN namespace
  E->>T: read_metainfo(opaque locator)
  T->>S: bounded frame, search credential, request UUID and HMAC
  S->>S: peer, credential, freshness, schema, rate limit, single search slot
  S->>S: resolve locator (unknown or expired: refusal)
  S->>G: fixed torrent-body request
  G->>N: observe network (before)
  G->>X: permit: source and lifetime facts
  X-->>G: current permission or refusal
  G->>C: docker exec -i, Prowlarr key on stdin
  C->>P: one fixed GET, no redirect
  P-->>C: bounded body
  C-->>G: bounded stdout or categorical failure
  G->>N: observe network (after)
  alt [same profile, fresh permit, bounded valid body]
    G-->>S: body
    S-->>T: base64 body under the 4 MiB frame bound
    T-->>E: immutable unadmitted bytes
    Note over E: Bencode, hash, layout and tracker admission still required
  else [changed, expired, malformed or failed evidence]
    G-->>S: categorical refusal
    S-->>T: search unavailable
    T-->>E: categorical refusal without fallback
  end
```

The server holds no Prowlarr key, URL or origin and no longer calls `observe_source`. Locators are
lost on engine restart; the server searches again. Packet syntax and provider metadata never grant
egress permission. No host HTTP client, saved source URL, browser input, payload file or
registration/cache attempt is created by this operation. The earlier direct fetcher flow
with a public IP pin is superseded; see
[guarded client creation](02-sequence-guarded-client-creation.md) for the client image.
