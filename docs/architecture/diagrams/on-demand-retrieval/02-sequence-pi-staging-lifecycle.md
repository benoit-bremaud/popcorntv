# Sequence diagram — Pi staging retrieval lifecycle

SEQ-pi-staging-lifecycle fixes the owner-run install, start and stop order of the retrieval
stack, the native engine and the staging project on the Pi (ADR-0050); it qualifies nothing.

> **Feature**: epic #306, issue #313 step 4
> **Related ADRs**: ADR-0035, ADR-0049, ADR-0050
> **See also**: `08-deployment-staging.md`, `02-sequence-external-withdrawal.md`,
> `02-sequence-guarded-client-creation.md`

## Install and start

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
  O->>L: start the tracked installation
  L->>D: compose up gateway only (project pctv-retrieval-ID)
  L->>D: create guarded client on container:exact gateway id
  L->>D: create acquisition Prowlarr on container:exact gateway id
  L->>D: read back exact ids and namespace
  alt [any id or namespace differs]
    L->>D: stop in reverse order
    L-->>O: categorical refusal
  else [all match]
    L-->>O: client id, gateway id, namespace
  end
  O->>O: bind configs to the actual client id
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
- A replaced gateway namespace means an ordered rebuild of client and Prowlarr and new
  configs (ADR-0035 consequences).
- Every step here is owner-run; tests double Docker and systemd with synthetic fixtures.
