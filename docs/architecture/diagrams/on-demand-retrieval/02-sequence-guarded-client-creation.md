# Sequence diagram — guarded client creation

SEQ-guarded-client-creation separates stopped container creation from the existing one-way writer launch.

> **Feature**: epic #306, UC40
> **Source spec**: `docs/architecture/specs/on-demand-retrieval.md`, code map
> **Related ADRs**: ADR-0035, ADR-0044, ADR-0048
> **See also**: `02-sequence-writable-mount-primitive.md`

```mermaid
sequenceDiagram
  title sd — UC40 Create a guarded stopped client before anchoring its writer
  participant O as Session command (uid 1000 step)
  participant C as GuardedClientCreator
  participant D as Docker daemon
  participant W as WriterLifecycle
  O->>C: independently approved immutable profile and fixed installation plan
  C->>C: lock, verify local files, storage identity, empty cache and native history
  C->>D: require fixed client name absent and exact owned gateway running
  C->>C: capture actual gateway process identity
  C->>D: exec the fixed namespace read inside the gateway
  D-->>C: gateway network namespace
  C->>D: create only, pull never, no restart, guarded non-root readonly profile
  D-->>C: foreground CID or unknown outcome
  alt [exact foreground CID]
    C->>D: inspect exact CID, require never-started guarded configuration
    D-->>C: actual created metadata
    C->>C: recheck policy, local state and unchanged gateway identity
    alt [all checks match]
      C-->>O: ClientCreationReceipt, no writer or launch authority
      O->>W: separate qualified prepare for the returned exact CID
      W->>W: persist never-started writer anchor under an empty qualified parent
      O->>W: separate qualified one-way launch
    else [evidence changed or authority withdrawn]
      C-->>O: refuse, retain stopped object for diagnosis
    end
  else [uncertain command]
    C-->>O: refuse, retain object for operator diagnosis
    Note over C,D: No automatic retry, name adoption, remove, replace or start
  end
```

Creation cannot launch a payload writer. A delayed creation remains stopped and cannot bypass
the exact-CID writer anchoring/launch protocol. The creator latches its issued attempt; fresh
invocations refuse an occupied fixed name. It does not claim a durable cross-process creation
receipt or resolve an unknown outcome. The session command (#564) calls this component
during its installation step. The owner qualification stays mandatory before its first use.
