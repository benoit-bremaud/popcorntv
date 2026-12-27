# Sequence diagram — source set-up in the acquisition Prowlarr

SEQ-indexer-setup shows how the owner creates the Prowlarr account and adds Internet Archive, without opening its page.

> **Feature**: epic #306, issue #636
> **Status**: implemented and tested offline on the AMD64 image, not run on the Pi
> **Related ADRs**: ADR-0035, ADR-0049, ADR-0053
> **Contract**: [spec § 11](../../specs/on-demand-retrieval.md#11-retrieval-session-564)
> **See also**: [retrieval session](02-sequence-retrieval-session.md)

```mermaid
sequenceDiagram
  title sd — Add Internet Archive to the acquisition Prowlarr (Pi)
  actor O as Owner (uid 1000 on the Pi)
  participant C as Set-up command
  participant H as Host (systemd, Docker, storage)
  participant P as Acquisition Prowlarr
  participant D as Prowlarr definition server
  participant A as Internet Archive
  Note over P,A: Prowlarr leaves through the VPN only
  O->>C: run (generation, storage)
  C->>H: read engine configuration, key, server, film, containers, network, settings, requests still running
  H-->>C: observed state
  break [any check fails]
    C-->>O: refused, nothing changed
  end
  C->>P: wait for an answer {t ≤ 1 min}, then read account, clients, applications, proxies, sources
  P-->>C: current configuration
  break [no answer, wrong key, another account or source, or any client, application or proxy]
    C-->>O: refused, nothing changed
  end
  opt [source missing]
    loop [every 15 s until the definition is there, 2 min at most]
      C->>P: read the source types
      opt [definition server reachable]
        P->>D: download the definitions
        D-->>P: definitions
      end
      P-->>C: source types
    end
  end
  break [definition or setting still missing]
    C-->>O: refused, nothing changed
  end
  C->>O: ask the password, hidden (twice when there is no account)
  O-->>C: password
  break [no terminal, new password too weak, or two different passwords]
    C-->>O: refused, nothing changed
  end
  C->>H: check everything again
  H-->>C: observed state
  C->>P: read the configuration again
  P-->>C: current configuration
  break [something changed during the prompt]
    C-->>O: refused, nothing changed by this command
  end
  opt [no account]
    C->>P: create the account
    P-->>C: result
  end
  break [account refused, or no answer]
    C-->>O: refused, run again
  end
  C->>P: sign in
  P-->>C: result
  break [wrong password, or no clear answer]
    C-->>O: refused, account not reset
  end
  alt [source missing]
    C->>P: create Internet Archive, enabled
    P->>A: test search
    A-->>P: result
    P-->>C: accepted or refused
    opt [test not refused]
      C->>P: read the sources again
      P-->>C: sources
    end
  else [exact source already there]
    C->>P: test it
    P->>A: test search
    A-->>P: result
    P-->>C: accepted or refused
  end
  break [refused, existing source not clearly accepted, or exact source not found]
    C-->>O: refused, account kept, run again later
  end
  C->>H: check everything again
  H-->>C: observed state
  C->>P: read the configuration again
  P-->>C: current configuration
  alt [everything still right, owner account and exact source present]
    C-->>O: number of the source
  else [something changed]
    C-->>O: refused, with the reason
  end
```

## Notes

- **Order**: the source is looked for before the password is asked, so a missing definition changes nothing.
- **Prompt**: it has no time limit. Everything is read again after it, so an account or a source created meanwhile is
  never replaced.
- **Creation**: Prowlarr tests an enabled source before it stores it. Unless the test is refused, the list is read
  again: only the stored source counts.
- **Existing source**: it is tested again. Without a clear success, the command refuses.
- **Requests**: each one is a `docker exec` in the exact recorded container. Nothing is opened, so nothing has to be
  closed. The last check proves that the gateway publishes no port and that no request is left.
- **Interruption**: a cut request can run for one minute in the container. The command refuses to start before it ends.
  Prowlarr may still store the source after that: the next run tests it before it accepts it.
