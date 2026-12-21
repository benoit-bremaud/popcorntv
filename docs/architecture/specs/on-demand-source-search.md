# On-demand source search

Issue #310 implements the read-only search boundary of UC40, before version admission (#437), retrieval scheduling (#438) and playback (#313).

## Contract

The owner validated selective reuse of the trial Prowlarr adapter on 2026-11-27. This refines [the accepted behaviour](on-demand-retrieval.md), REQ-46, REQ-55 and NFR-18, without reinstating daily wishlist processing. The existing [prefetch sequence](../diagrams/on-demand-retrieval/02-sequence-prefetch-and-play.md) remains the slice-level interaction.

- `POST /profiles/:profileId/retrieval/movies/:tmdbId/search` requests a search when a film sheet opens. The ordinary session, cross-site request protection and profile ownership checks apply. Current accounts are adults; child accounts remain unavailable until #316.
- `GET` on the same path observes the last outcome without external IO. Answers expose only `state`, `candidateCount` and `retryAtMs`. Source identities and URLs never reach the browser.
- A sheet does not need a wishlist entry. Searches are shared by movie identity across profiles, coalesced in one process and fenced with a persisted token across processes. Found-source and unsupported outcomes are reused for five minutes; inconclusive outcomes for one minute. Stopped searches may be retried immediately. A crashed search may be reclaimed after two minutes; a stale completion cannot replace the newer result.
- One process runs searches serially, with at most 32 pending distinct movies, 16 enabled torrent indexers, 100 candidates per indexer, 30 seconds per relayed read and 60 seconds per request, including queue residence. Fresh results bypass the queue. Overflow returns a bounded `busy` state; the sheet reports it. There is no timer or automatic restart catch-up.
- Search runs only when the retrieval runtime is configured: the server reaches Prowlarr through the engine's `search.sock` relay ([ADR-0049](../decisions/0049-relay-prowlarr-through-the-native-socket.md)) and holds no Prowlarr URL or key. `PROWLARR_URL` and `PROWLARR_API_KEY` are refused at startup. TMDB is required for a trusted movie identity. No configured source is contacted by automated tests. The existing discovery network is internal and empty; this change neither opens its egress nor connects it to the VPN. A fixed loopback origin does not prove VPN isolation. Real-source use remains blocked on the separately reviewed discovery/VPN wiring and owner-run qualification before #315.
- Query each enabled torrent indexer separately. Persist its bounded backoff independently. Inspect Prowlarr indexer status before and after search because a successful empty array can conceal an indexer failure. Empty results remain inconclusive. A failed indexer never erases candidates found through a healthy one.
- Reuse the trial adapter's bounded HTTP reader, trusted TMDB/IMDb matching, torrent hash validation, conflict rejection and safe error handling. Drop its one-file-only/18 GiB trial restrictions: search candidates are provisional, never admitted or playable. #437 probes files, classifies languages/quality and selects a version. A candidate carries only a verified identity match, content hash, size, peer count and original-language metadata; these are not proof of file contents or audio tracks.
- Candidate evidence expires logically after five minutes; title outcomes follow their state-specific retry delays. Records are removed after 24 hours on the next explicit search. Indexer backoff survives restart. No profile/wishlist/history is stored in these tables.
- A sheet that observes another process’s `searching` lease offers an explicit recheck; an expired lease can be retried. Closing the server aborts current network IO and drains queued work before database shutdown. Source URLs, response bodies, keys and raw errors are neither returned nor logged.

## Threat model

The browser controls movie/profile identifiers, never destinations, queries or credentials. Validate identifiers and ownership before source IO. Repeated opens share work and observe the persisted cooldown. Rate limiting, a bounded pending set, per-read byte/time limits and a movie deadline bound resource use. Untrusted Prowlarr results must match trusted metadata and the requested indexer. Reject contradictory sizes for one hash. Search alone never fetches returned download/magnet URLs or follows redirects. The #313 [torrent-body acquisition boundary](on-demand-retrieval.md#prowlarr-torrent-body-acquisition) can retain a validated private key-free proxy locator for later independent admission; it never exposes it to the browser. The source receives a title query only, with no household identifiers. Local SQLite and the fixed loopback authenticated service are trusted boundaries under the existing local-discovery deployment contract; remote deployment needs its own topology approval.

## Verification and traceability

| Requirement | Evidence to execute |
|---|---|
| REQ-46, UC40 | Sheet-open POST, no wishlist mutation, concurrent open coalescing, cached reopen, GET without IO |
| REQ-55 (search only) | Trusted identity, malformed/unbounded payloads, cross-indexer deduplication, conflicting hashes rejected |
| NFR-18 | Exact outbound requests contain no profile/history, browser answers and operational logs omit source data |
| Bounded failures | Independent indexer backoff, masked empty failure, restart, stale token, shutdown, queue saturation |
| NFR-17 | Injected HTTP responses, real temporary SQLite, no real indexer or retrieval |

Requirements, dependency direction, proportionality and pattern-fit review: routes authorize and validate, `MovieSourceSearch` coordinates shared work, `SourceSearchRepository` owns SQLite arbitration, and the injected Prowlarr adapter owns external IO. No scheduler, downloader, notification or permanent-library import is introduced here. The small sheet status is temporary wiring on the current interface; the redesigned Play button and version menu remain #440.
