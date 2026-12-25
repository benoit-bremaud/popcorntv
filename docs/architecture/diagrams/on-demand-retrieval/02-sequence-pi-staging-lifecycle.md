# Sequence diagram — Pi staging retrieval lifecycle

SEQ-pi-staging-lifecycle fixes the owner-run install, start and stop order of the retrieval
stack, the native engine and the staging project on the Pi (ADR-0053); it qualifies nothing.

> **Feature**: epic #306, issue #313 step 4
> **Related ADRs**: ADR-0035, ADR-0049, ADR-0053
> **See also**: `08-deployment-staging.md`, `02-sequence-external-withdrawal.md`,
> `02-sequence-guarded-client-creation.md`

## Install and start

> The session command now runs the installation, the start and the engine steps in this order (#564).

```mermaid
sequenceDiagram
  title sd — Install and start retrieval on the Pi (owner-run)
  actor O as Owner (root shell on the Pi)
  participant I as Engine installer
  participant L as Tracked retrieval lifecycle
  participant D as Docker
  participant S as systemd
  participant E as Native engine
  participant T as start.sh (retrieval mode)
  participant P as Staging project
  O->>I: verified git archive and its sha256
  I->>I: check sha256, extract the fixed module list only
  I->>I: write /opt/popcorntv as root, files 0444
  I-->>O: lifetime package with every module (digest)
  O->>O: write /etc/popcorntv files (generation config, Prowlarr key, server config)
  opt [first installation only: no tracked record, no owned container]
    O->>L: install the tracked installation
    L->>D: compose up gateway only (project pctv-retrieval-ID)
    L->>D: create guarded client stopped on container:exact gateway id
    L->>D: create acquisition Prowlarr stopped on container:exact gateway id
    L->>L: record the three exact ids (tracked.json, 0600)
    L-->>O: client id, gateway id
    O->>O: bind configs to the actual client id
  end
  O->>L: start the tracked installation
  L->>D: inspect owned containers against the recorded ids
  alt [gateway id differs]
    L-->>O: gateway_replaced_rebuild_required
  else [a dependent runs while the gateway is stopped]
    L-->>O: refusal, never restart the gateway under dependents
  else [Prowlarr settings missing, without login or off loopback]
    L->>D: stop Prowlarr, client, gateway
    L-->>O: prowlarr_settings_*
  else [recorded ids and settings match]
    L->>D: docker start exact gateway id, wait healthy
    L->>D: docker start exact Prowlarr id (the client stays stopped)
    L->>D: exec the fixed namespace read inside the gateway
    D-->>L: gateway network namespace
    L->>L: compare it with /proc ns/net of Prowlarr and of a running client
    alt [any namespace differs]
      L->>D: stop Prowlarr, client, gateway
      L-->>O: gateway_replaced_rebuild_required
    else [one shared namespace]
      L-->>O: started
    end
  end
  O->>S: systemctl start retrieval-native-GEN.service
  S->>E: ExecStart python3 -I retrieval_native_main.py --generation GEN
  E->>E: lifetime digest over unit, helper and every module
  E-->>S: control.sock and search.sock ready (1000, 0600)
  O->>T: start.sh with the retrieval overlay
  T->>T: check socket dir, sockets, config file, storage UUID, unit active, ARM64 ids
  alt [any check fails]
    T-->>O: refuse, staging not started
  else [all pass]
    T->>P: compose up with compose.retrieval.yml
    P-->>O: server healthy, retrieval fail-closed until #509
  end
```

## Stop

> Superseded by "Stop everything before closing" in [SEQ-retrieval-session](02-sequence-retrieval-session.md) (#564).

```mermaid
sequenceDiagram
  title sd — Stop retrieval on the Pi (owner-run)
  actor O as Owner
  participant P as Staging project
  participant S as systemd
  participant E as Native engine
  participant L as Tracked retrieval lifecycle
  participant D as Docker
  O->>P: compose down (server stops first)
  O->>S: systemctl stop retrieval-native-GEN.service
  S->>E: SIGTERM
  E->>E: drain search, close search.sock
  E->>E: withdraw control, close control.sock
  E-->>S: exit 0 only on confirmed withdrawal
  S->>S: remove /run/popcorntv-retrieval
  O->>L: stop the tracked installation
  L->>D: stop Prowlarr, then client, then gateway
```

## Engine restart while staging runs

> Superseded (#564): a stopped engine ends its session. The server part stays true.

```mermaid
sequenceDiagram
  title sd — Engine restart with the server running
  actor O as Owner
  participant S as systemd
  participant A as Server container
  O->>S: restart retrieval-native-GEN.service
  S->>S: remove and recreate /run/popcorntv-retrieval
  A->>A: verifyNativeSocket on the stale bind mount
  A-->>A: refuse every native exchange (fail-closed)
  O->>A: restart the server container
  A->>A: bind the new directory, exchanges resume
```

## Notes

- Order is fixed by dependencies: the configs bind the actual client id, the engine needs the
  client and Prowlarr running, the server needs the sockets.
- Create once per session, then reuse the exact ids until it is closed (decision of 2026-12-18, amended
  on 2026-12-23 by #564). The engine alone starts the client.
- One command now runs these steps in order:
  [SEQ-retrieval-session](02-sequence-retrieval-session.md). It replaces the `systemctl stop` and the
  engine restart shown here: a stopped engine ends its session, which must be closed.
- A Gluetun restart keeps its container id but replaces its namespace, and running dependents
  silently lose their network; the lifecycle therefore compares namespaces, not ids.
- The gateway runs as root, so Linux hides its `/proc/<pid>/ns` links from the uid 1000 caller. Its
  namespace is read from inside it; uid 1000 containers are read from the host (#583).
- A replaced gateway namespace means an ordered rebuild of client and Prowlarr and new
  configs (ADR-0035 consequences); the guarded client creator refuses once the journal has
  history, so the rebuild stays owner-run.
- Every step here is owner-run; tests double Docker and systemd with synthetic fixtures.
