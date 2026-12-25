# Sequence diagram — native transfer control

SEQ-native-transfer-control preserves exact-job control uncertainty across application and provider restarts.

Amended 2026-12-18: the independent authority's `_qualify` step calls the production
`ProductionEnforcementReader` (`scripts/retrieval_enforcement.py`), which measures every boolean;
the unqualified quota, all-writers and rate facts read False until the owner qualifies the Pi, so
registration, promotion and control all refuse (fail-closed, ADR-0049 amendment). Protocol version 6 (`observe_source`) is
retired (ADR-0049 amendment D3).

Concrete provider composition is implemented in `NativeAuthorityProvider`. The service factory
shares the exact source inspector, writer and guard profile across registration, preparation,
transfer, finite grants and supervision. Independent physical/all-writer/lifetime/source/rate
qualification is read by the production enforcement reader (see the amendment above); quota,
all-writers and rate stay False until the owner qualifies the Pi. The disposable quota report is not that qualification.

Preparation measurement may observe its controller's pending intent without granting mutation.
Strict supervision and ordinary writable transfer inspection still require settled history.
The invoking controller alone checks its exact intent, genuine foreground receipt and replay
exclusion. Writable preparation readback may inspect a journaled pending promotion's fixed
project/origin; it cannot settle that promotion or make a restarted uncertain transition eligible.

```mermaid
sequenceDiagram
  title sd — UC40 Apply one native transfer command
  participant E as Movie retrieval engine and pinned generation
  participant T as TypeScript private Unix transport
  participant S as Authenticated native socket service
  participant W as Independent owned writer lifecycle
  participant N as Native transfer controller
  participant P as Native source and pin inspector
  participant D as Existing application SQLite ledger
  participant F as Actual cache descriptors
  participant R as Concrete writable runtime inspector
  participant A as Independent physical qualification and grant authority
  participant X as ProductionEnforcementReader
  participant J as Existing locked operator journal
  participant Q as Exact immutable client
  E->>D: retain durable writer barrier and temporary operation pin
  E->>T: immutable selectors and fixed operation, retain cache pin
  T->>S: bounded half-closed frame, request UUID and HMAC
  S->>S: peer identity, credential, freshness and canonical schema
  S->>J: read-only resolve completed dispatch and relocation
  S->>N: original native binding and generation, fixed operation
  N->>A: require independently qualified physical policy, credentials and grant
  A->>X: _qualify: read enforcement observation
  X->>X: re-measure writer, guard profile, root device/inode, lifetime digest
  X->>Q: fixed quota helper on the observed view, within the time left of the check
  Q-->>X: project id and live limits, or refusal
  X->>X: qualification record vs those limits, all-writers scan, rate limit, guarded source
  X-->>A: typed observation (unmeasured or unqualified facts are False)
  alt [concrete runtime composition configured]
    N->>R: original binding and exact generation
    R->>W: require settled live PID/start identity
    R->>J: require exact completed promotion policy and origin
    R->>R: source ownership and first inherited project/quota reading
    R->>F: actual guarded writable process and mount identity
    R->>R: compare exported network policy, re-read quota limits
    R->>W: recheck same writer incarnation
    R->>R: recheck retained source and promotion history
    R-->>N: oldest inspection-only observation or refusal
  else [standalone source inspector]
  N->>P: original binding and exact generation, under lifecycle lock
  P->>D: fresh accepted registration, epoch, retained writer barrier and reservation
  P->>F: readonly no-follow descriptors and actual birth timestamps
  P->>D: separate fresh snapshot, require unchanged source and barrier
  P-->>N: oldest observation time, never continuous lease or quota authority
  end
  N->>J: require completed dispatch and relocation, no conflicting intent
  N->>Q: bounded complete inventory and exact layout observation
  N->>J: remove finished commands beyond the last 64 and commit started command, before IO
  N->>A: revalidate one-shot permit immediately before POST
  N->>Q: one exact-hash stop, start or positive rate command
  Q-->>N: genuine foreground receipt or unknown effect
  N->>N: revoke retained permit on every outcome
  alt [known foreground success and bounded fresh desired-state readback]
    N->>J: commit complete
    N-->>S: fresh exact transfer snapshot
  else [unknown receipt or readback]
    N-->>S: refusal, durable started command remains
    S->>W: fence exact owned client after releasing controller lock
    W-->>S: positively observed exit or unconfirmed withdrawal
  end
  S-->>T: authenticated snapshot or unavailable, response EOF
  T-->>E: settle private operation after socket close
  E->>E: release cache operation pin only after private idle
```

A repeated completed request performs read-only observation while its row is kept. Each new command removes
the finished ones beyond the last 64, so the number of commands never blocks a stop (#614). A frame older
than 5 s is refused before the history is read. An incomplete request cannot be
replayed or completed from a matching client state. Readback is telemetry; cache hashing alone
determines which bytes may be decoded. The application cannot send a pathname, mount identity or quota/policy proof. Disconnects do not
cancel a native journal transition; unknown withdrawal grants no cache eviction authority.
Periodic native supervision now runs between bounded serialized requests, independently of
application traffic. It checks recorded writer/promotion identity, source/barrier and current
policy/rate authority. Failure latches the channel unavailable and attempts independent writer
fencing; only withdrawal is retried after that latch. Graceful close drains and attempts owned
writer fencing, exposing confirmation separately. No shutdown result grants cache eviction.
The entrypoint and unit compose the reader by design; owner qualification of quota, all-writers
and rate on the Pi remains a separate operator step.
