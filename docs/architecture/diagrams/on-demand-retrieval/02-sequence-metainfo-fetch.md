# Sequence diagram — bounded VPN metainfo acquisition

SEQ-metainfo-fetch obtains private unadmitted metadata through qualified VPN egress without registering a transfer or allocating cache bytes.

```mermaid
sequenceDiagram
  title sd — UC40 Fetch bounded metainfo for an exact selected source
  participant E as Qualified source engine (pending)
  participant F as MetainfoFetcher
  participant L as Installation lifecycle lock
  participant N as Native view and network observers
  participant P as Independent source and egress policy (pending)
  participant C as Exact confined client in VPN namespace
  participant S as Pinned HTTPS provider endpoint
  E->>F: fetch(exact destination, public IP pin, expiry, rate grant)
  F->>F: validate selection and fixed HTTPS destination
  F->>L: acquire exclusive existing lock
  F->>N: observe actual process/view and matched exported policy
  N-->>F: typed fresh original namespace evidence
  F->>P: qualify native policy, exact source and aggregate rate
  P-->>F: current permission or refusal
  F->>F: recheck manifest and evidence freshness
  F->>C: fixed bounded curl with private stdin URL and resolve pin
  C->>S: one literal HTTPS GET on tun0
  S-->>C: bounded HTTP response without redirect
  C-->>F: private bounded stdout or categorical IO failure
  F->>F: validate status, headers, encoding and byte bounds
  F->>N: repeat actual process/view and policy observation
  F->>P: recheck current source and egress permit
  alt [same identity/profile and fresh qualified destination]
    F-->>E: immutable unadmitted bytes
    Note over E: Bencode, hash, layout and tracker admission still required
  else [changed, expired, malformed or failed evidence]
    F-->>E: categorical refusal without fallback
  end
  F->>L: release lock
```

The engine and actual local proof/profile acquisition remain unconfigured. Packet syntax and
provider metadata never grant egress permission. No host HTTP client, saved source URL, browser
input, payload file or registration/cache attempt is created by this operation.
