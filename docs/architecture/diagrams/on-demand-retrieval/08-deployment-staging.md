# Deployment diagram — on-demand retrieval — native engine on the Pi (staging)

> **Feature**: epic #306, issue #313 step 3
> **Related ADRs**: ADR-0035, ADR-0036, ADR-0049 (amendment 2026-12-18)
> **Realises**: UC40 · **See also**: `03-component.md`, `02-sequence-external-withdrawal.md`

## Context

Where the native retrieval engine runs, which root-owned files it reads, and how the server
container reaches it. The owner installs the unit as root; agents never start it, a real client
or the tunnel. Nothing here is qualified on the Pi yet. Not covered: the Penpot, Caddy and
media paths, and the Compose wiring details (#313).

## Diagram

```mermaid
---
title: dep — On-demand retrieval engine (staging)
---
flowchart LR
  subgraph Pi ["«device» Raspberry Pi host"]
    subgraph Systemd ["«executionEnvironment» systemd"]
      Unit["«artifact» retrieval-native-GEN.service + drop-in 10-lifetime.conf"]
    end
    subgraph Py ["«executionEnvironment» python3 -I, User and Group 1000"]
      Engine["«artifact» retrieval_native_main.py"]
    end
    subgraph Run ["runtime dir popcorntv-retrieval, mode 0700"]
      Ctl["control.sock"]
      Srch["search.sock"]
    end
    subgraph Etc ["/etc/popcorntv/retrieval-native"]
      Cfg["«deploymentSpec» GEN generation config"]
      Key["«artifact» GEN.prowlarr.json (root:1000, 0440)"]
      Qual["«artifact» GEN.qualification.json (root, 0440, owner-written)"]
    end
    subgraph Docker ["«executionEnvironment» Docker"]
      subgraph Server ["container PopCornTV server"]
        App["«artifact» server image"]
      end
      subgraph Vpn ["gluetun network namespace (VPN)"]
        Client["«artifact» client image + client-prowlarr-guard"]
        Prowlarr["«artifact» Prowlarr"]
      end
    end
  end
  Unit -->|"ExecStart, Requires and After docker.service"| Engine
  Engine --> Ctl
  Engine --> Srch
  Engine -.->|"read at start and per measurement"| Cfg
  Engine -.->|"read at start, never argv or env"| Qual
  Key -.->|"read at start"| Engine
  App -->|"Unix socket, mounted dir, control credential"| Ctl
  App -->|"Unix socket, mounted dir, search credential"| Srch
  Engine -->|"docker exec -i, key on stdin"| Client
  Client -->|"loopback in namespace"| Prowlarr
  Vpn -->|"WireGuard tunnel"| Net(("Internet via VPN"))
```

## Notes

- **Unit**: `Restart=no`, `KillMode=control-group`, `ExecStart=/usr/bin/python3 -I /opt/popcorntv/retrieval_native_main.py --generation <gen>`, only drop-in `10-lifetime.conf`; covered by the lifetime package digest.
- **Sockets**: the server container mounts the socket directory only; each socket has its own named credential (ADR-0049, D2).
- **Prowlarr key**: lives only in the root-owned file and on the guard's stdin; the server never holds it.
- **Qualification record**: absent means quota, all-writers and rate read False; registration, promotion and control all refuse (fail-closed).
- **Pending**: Pi Compose wiring, the owner installation of the unit and the qualification record.
