# Sequence diagram — registration network observation

SEQ-registration-network compares public tunnel/exported kernel policy to a mandatory independently reviewed profile without enabling retrieval.

```mermaid
sequenceDiagram
  title sd — UC40 Observe the registration network
  participant P as Qualified local authority provider (pending)
  participant L as Installation lifecycle lock
  participant N as RegistrationNetworkInspector
  participant Q as Independently qualified profile source (pending)
  participant V as RegistrationViewInspector
  participant G as Exact owned gateway container
  Note over P,L: Caller already holds the installation lifecycle lock
  P->>N: observe_locked(exact binding)
  N->>Q: obtain immutable expected profile
  Q-->>N: expected public peer, endpoint and complete exported policy
  N->>N: validate bounds, filter defaults and profile fingerprint
  N->>V: observe_locked(binding)
  V-->>N: fresh view and both process generations
  loop two bounded collections
    N->>G: run fixed public read-only helper
    G-->>N: framed WireGuard, firewall, routing, IPv6 and DNS observations
    N->>N: validate peer, handshake and exact ordered policy
  end
  N->>V: observe_locked(binding)
  V-->>N: current view and both process generations
  N->>Q: recheck expected profile
  Q-->>N: current immutable expectations
  N->>N: require stable identities/profile and fresh oldest evidence
  alt [all comparisons match]
    N-->>P: immutable partial observation and profile fingerprint
  else [mismatch, unavailable, stale or timeout]
    N-->>P: categorical refusal
  end
  Note over N,G: No private-key selectors, active probe or policy mutation
  Note over P,Q: Profile semantics/native nftables/fault qualification and writer fencing remain required
```

The observer never approves its own capture or grants complete VPN, source/rate policy,
payload-write blocking or activation. A matched synthetic test profile is not a deployable
profile or proof that traffic cannot escape. Missing qualification keeps runtime wiring disabled.
