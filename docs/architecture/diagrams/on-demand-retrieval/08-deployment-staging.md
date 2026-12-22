# Deployment diagram — on-demand retrieval — full Pi staging topology

> **Feature**: epic #306, issue #313 steps 3–4
> **Related ADRs**: ADR-0035, ADR-0036, ADR-0049 (amendment 2026-12-18), ADR-0053
> **Realises**: UC40 · **See also**: `03-component.md`, `02-sequence-pi-staging-lifecycle.md`,
> `02-sequence-external-withdrawal.md`

## Context

Where every retrieval piece runs on the Pi, which root-owned files each reads, and which mounts
cross into containers. Two Compose projects stay separate (ADR-0053, B1): the existing
`popcorntv-pi-staging` project, extended by the opt-in overlay `compose.retrieval.yml` (F1), and
the controller-owned `pctv-retrieval-<id>` project. The owner installs, starts and qualifies
everything; agents never start the unit, a real client or the tunnel. Not covered: Penpot and
the media library paths.

## Diagram

```mermaid
---
title: dep — On-demand retrieval on the Pi (staging)
---
flowchart LR
  Qa(("QA browser on the tailnet"))
  Net(("Internet via VPN"))
  subgraph Pi ["«device» Raspberry Pi host (rootful Docker, no userns-remap)"]
    subgraph Systemd ["«executionEnvironment» systemd"]
      Unit["«artifact» retrieval-native-GEN.service + 10-lifetime.conf"]
    end
    subgraph Opt ["/opt/popcorntv (root, files 0444)"]
      Code["«artifact» retrieval_native_main.py + engine modules + network helper"]
    end
    subgraph Py ["«executionEnvironment» python3 -I as 1000:1000"]
      Engine["«artifact» native engine process"]
    end
    subgraph Run ["/run/popcorntv-retrieval (1000, 0700)"]
      Ctl["control.sock (0600)"]
      Srch["search.sock (0600)"]
    end
    subgraph Etc ["/etc/popcorntv (root)"]
      SrvCfg["«deploymentSpec» retrieval-server.json (root:1000, 0440)"]
      subgraph Native ["retrieval-native/ (never mounted)"]
        Cfg["«deploymentSpec» GEN.json"]
        Key["«artifact» GEN.prowlarr.json"]
        Qual["«artifact» GEN.qualification.json"]
      end
    end
    subgraph Usb ["USB disk"]
      Stage[("/mnt/appdata/popcorntv-staging")]
      Store[("retrieval storage (ext4, project quota)")]
    end
    subgraph Docker ["«executionEnvironment» Docker"]
      subgraph Staging ["project popcorntv-pi-staging + compose.retrieval.yml"]
        Caddy["«artifact» Caddy (8443 on tailnet IP)"]
        App["«artifact» server, retrieval-runtime image, 1000:1000"]
      end
      subgraph Retr ["project pctv-retrieval-ID (controller-owned)"]
        Gluetun["«artifact» Gluetun v3.41.3-pctv.4"]
        subgraph Ns ["Gluetun network namespace"]
          Client["«artifact» guarded qBittorrent + client-prowlarr-guard"]
          Prowlarr["«artifact» acquisition Prowlarr"]
        end
      end
    end
  end
  Qa -->|"HTTPS"| Caddy
  Caddy -->|"stage bridge"| App
  App -->|"bind read-only, same path"| Run
  App -->|"bind read-only, single file"| SrvCfg
  App -->|"bind read-write: retrieval/application (cache, quarantine)"| Store
  App -->|"bind read-only: retrieval/transfer/downloads"| Store
  App --> Stage
  Unit -->|"ExecStart"| Engine
  Code -.->|"loaded at start, re-measured by the lifetime digest"| Engine
  Engine --> Ctl
  Engine --> Srch
  Engine -.->|"read at start"| Cfg
  Engine -.->|"read at start, never argv or env"| Key
  Engine -.->|"read per measurement"| Qual
  Engine -->|"docker exec -i, key on stdin"| Client
  Client -->|"loopback in namespace"| Prowlarr
  Client --> Store
  Gluetun -->|"WireGuard"| Net
```

## Notes

- **Two projects (B1)**: one `down` of the staging project never touches the tunnel; the
  retrieval project is driven only by its controller, never by a plain `docker compose up`.
- **Overlay (F1)**: `compose.retrieval.yml` adds the server's user `1000:1000`, the read-only
  socket-directory and single-file config binds, `RETRIEVAL_ENABLED=1`, the storage binds (`retrieval/application` read-write for the cache and
  quarantine, `retrieval/transfer/downloads` read-only) and the
  `retrieval-runtime` image. Without it, staging starts with retrieval disabled.
- **Never mount `/etc/popcorntv` as a directory**: the gid-1000 server could then read the
  Prowlarr key (ADR-0049, condition 3). `start.sh` refuses such a mount.
- **Acquisition Prowlarr (A3)**: created by a fixed Python creator with
  `--network container:<exact gateway id>`, like the guarded client; separate from the discovery
  instance (acquisition guide, option A); no host port.
- **Engine code (C2)**: installed from the verified archive; every module is part of the lifetime
  package, so any drift reads `lifetime` False and the engine refuses.
- **ARM64 images (D1)**: built and scanned natively on the Pi from the verified archive, staging
  stopped during the build.
- **Restart hazard**: systemd removes and recreates `/run/popcorntv-retrieval` when the unit
  restarts; the running server then holds a stale mount and refuses, so the owner restarts it.
- **Capacity**: about 3.5 GiB of container limits with retrieval; the capacity review precedes
  enabling the overlay.
- **Fail-closed**: until the owner qualifies the Pi (#509), registration, promotion and control
  refuse. ADR-0053 requires a read-only host parent and separate writable state mounts.
  Only the guarded client receives a writable downloads view after promotion.
