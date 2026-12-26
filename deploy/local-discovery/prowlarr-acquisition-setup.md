# Prowlarr acquisition setup

This research-backed operator procedure describes the indexer configuration needed by the #313 PopCornTV branch; it does not provision a service or enable retrieval.

## Status and scope

Checked on 2026-12-13 against the [official quick start](https://wiki.servarr.com/prowlarr/quick-start-guide), [indexer settings](https://wiki.servarr.com/prowlarr/indexers), [application settings](https://wiki.servarr.com/prowlarr/settings) and upstream source. The repository pins Prowlarr `3.1.0.5792`; current upstream documentation and definitions may differ from that snapshot. The isolated replay below covers the pinned application. No live acquisition instance or VPN route has been qualified.

The owner has not confirmed any configured staging indexer. The existing #327 installation is an **empty, internal-only acceptance installation**. Its controller checks that indexers, download clients and application links remain empty. Adding one there conflicts with that contract and can cause lifecycle verification to refuse and withdraw the services. Preserve its state; do not use a normal `discovery-start/status` as an acquisition launcher.

## Deployment direction for review

Scores are engineering judgments, not performance measurements. No deployment choice is applied by this document.

| Criterion | Weight | A: separate acquisition instance | B: migrate the empty controller contract | C: let Prowlarr submit directly to qBittorrent |
|---|---:|---|---|---|
| Preserve accepted installation and evidence | 40 | 5 — separate state/lifecycle | 2 — migration and acceptance rewrite | 4 — separate setup possible |
| Keep PopCornTV admission/cache/scheduler ownership | 40 | 5 — API reads only | 5 — same application boundary possible | 0 — bypasses required submission boundary |
| First-film implementation simplicity | 20 | 3 — new bounded topology needed | 4 — reuse, with migration work | 4 — standard UI setup but incompatible |
| Total /500 | 100 | **460** | 360 | 240 — excluded for #313 |

Moving ten points from simplicity to preservation gives A 480, B 340, C 240 (excluded). A is the recommendation; B remains a design change requiring controller/state reconciliation. Further analysis remains available. A still needs the actual bounded VPN/proxy topology and native observation; this guide does not implement them.

## Operator configuration after topology qualification

On the Pi, use the [set-up command](../local-retrieval/README.md#prowlarr-source-636) (#636): it creates the account and adds
Internet Archive with the settings below, without opening the page. The steps here describe the page itself.

1. Open the dedicated acquisition instance through its authenticated administration endpoint. Keep authentication required and certificate validation enabled. Obtain its API key from **Settings → General → Security**; keep it in operator-private server configuration with expiry metadata. Never put it in browser settings or a shared URL.
2. Open **Indexers → Add Indexer**. Select the actual provider definition. Use **Generic Torznab** only when the provider exposes a compatible torrent API; an arbitrary website URL is insufficient. Supply the provider-specific URL and credentials in its own form.
3. Enable the indexer. For the current torrent-body path, leave **Redirect** disabled and select a torrent-file download link when the definition offers that choice. Definitions requiring redirects are not compatible with this initial path. Disabling Redirect does not convert magnets into torrent files.
4. Check the provider's movie categories/capabilities and configured query/grab limits. Use **Test**, then **Save**, after its authorized network path is ready. Test performs provider IO; a green check proves neither compatible result metadata nor film playback.
5. Keep **Settings → Download Clients** empty for this integration. PopCornTV reads Prowlarr search/metainfo and owns stopped native submission; Prowlarr's direct grab UI must not bypass that boundary. An entry under **Settings → Apps** is also unnecessary for the direct adapter; that menu synchronizes indexers to supported applications such as Radarr/Sonarr.

Indexer proxies require matching indexer/proxy tags. Their settings alone do not prove the
project's VPN, DNS and metainfo rate-limit policy; those require independent runtime checks.

## PopCornTV server wiring

The server holds no Prowlarr URL or key ([ADR-0049](../../docs/architecture/decisions/0049-relay-prowlarr-through-the-native-socket.md)). It sends `list_indexers`, `search` and `read_metainfo` requests (protocol version 7) to the retrieval engine's `search.sock`, beside `control.sock` in the same private directory, signed with the same frame credential. The [server configuration](../../apps/server/src/config.ts) refuses `PROWLARR_URL` and `PROWLARR_API_KEY` at startup. Search requires the retrieval runtime and a valid `TMDB_API_KEY`.

The engine holds the key with its name and expiry (90 days at most), builds every URL itself and reaches Prowlarr on `127.0.0.1` inside the client namespace through the fixed `client-prowlarr-guard`, bracketed by the same network observation as provider torrent bodies. Only the fixed indexer, status, search and indexer download routes are reachable; no redirect, 2 MiB, 20 s. Do not silently relax this route list or reuse an unrelated administration endpoint. Engine-side provisioning of the key and the socket service lands with the engine entrypoint (#313, step 3).

The [discovery adapter](../../apps/server/src/discover/prowlarr-discovery.ts) checks enabled torrent indexers, movie category, identity, positive reported seed count, valid v1 info hash and coherent size. The Archive exception requires the explicit mapping below. A source may pass Prowlarr's Test but fail these checks. No match is inferred from a title string alone.

The [metainfo reader](../../apps/server/src/retrieval/prowlarr-metainfo-reader.ts) holds only an opaque locator id issued by the engine for a torrent-body link on Prowlarr's own origin (1,024 entries, 15 minutes). An unknown or expired id grants nothing; the server searches again. Without a qualified engine, search is unavailable; there is no HTTP fallback.

## The Pirate Bay finding

The [upstream TPB definition](https://github.com/Prowlarr/Indexers/blob/master/definitions/v11/thepiratebay.yml) extracts an info hash and has no torrent-file download field. The [Cardigann parser](https://github.com/Prowlarr/Prowlarr/blob/develop/src/NzbDrone.Core/Indexers/Definitions/Cardigann/CardigannParser.cs) derives a public magnet from that hash. The [download controller](https://github.com/Prowlarr/Prowlarr/blob/develop/src/Prowlarr.Api.V1/Indexers/NewznabController.cs) can redirect to a magnet even when ordinary indexer Redirect is disabled.

That upstream definition is not evidence that the owner's pinned instance or the remote service currently works. It establishes a compatibility issue: the current PopCornTV torrent-body path does not implement magnet metadata acquisition. Adding TPB to Prowlarr alone cannot complete this application journey. Keep this explicit until bounded metadata-only acquisition, original hash/layout admission and native lifecycle qualification are implemented and tested.

## Owner-selected Internet Archive trial

On 2026-12-14 the owner selected the public Internet Archive indexer (not yet configured) and
*Night of the Living Dead* (1968) for the first film trial. This confirms the intended source;
it does not confirm a running configuration or authorize a different download path.

### Indexer settings for the trial

On the dedicated instance choose **Internet Archive**, leave **Redirect** off and
enable title-only search and torrent-only downloads. Choose **downloads** in
descending order. On 2026-12-14 a public movie-category search for
`Night of the Living Dead` returned 257 matches. The selected
[item](https://archive.org/details/NightOfTheLivingDead-MPEG) ranked fifth by
downloads and was absent from the first 100 by publication date. Ranking can change.
The [indexer definition](https://github.com/Prowlarr/Indexers/blob/master/definitions/v11/internetarchive.yml)
reports a constant seeder count of one. This cannot establish peer availability.

Set the private `archiveMovie` mapping only after confirming the dedicated
instance's numeric `indexerId`. The remaining trial fields are:

| Field | Verified trial value |
|---|---|
| `tmdbId` | [10331](https://www.themoviedb.org/movie/10331) |
| `imdbId` | [tt0063350](https://www.imdb.com/title/tt0063350/) |
| `identifier` | `NightOfTheLivingDead-MPEG` |
| `searchTitle` | `Night of the Living Dead` |
| `infoHash` | `a282c6d3f6603ab49dd52b00086ea032b2698abb` |
| `filename` | `NightOfTheLivingDead.mp4` |
| `payloadBytes` | `598512838` |

The file size comes from the selected entry in the verified multi-file torrent.
The catalogue size covers the item. The torrent-only response contains an empty
hash and no provider IMDb identity. The exact indexer, Archive details URL,
movie identity and private proxy link are required. Contradictory hashes fail.
The returned metadata must still match the pinned hash and selected layout.

### Isolated replay

Prowlarr 3.1.0.5792 processed a captured public search response with a temporary
copy of the upstream definition. The search path pointed to a local fixture
and the details URL was made absolute to retain the Archive origin. PopCornTV
selected one of 100 results using fixture movie metadata. The authenticated
Prowlarr proxy returned the exact 31,719-byte local torrent with HTTP 200 and
`application/x-bittorrent`. No live indexer request from Prowlarr, tracker
contact, peer transfer or staging activation occurred. The disposable setup
did not change the empty discovery installations.

## Acceptance evidence

| Check | Required evidence |
|---|---|
| Administration and secrets | Exact instance/image/version, authenticated access, private named credentials and expiry |
| Network | Qualified provider/proxy/VPN path and positive kill-switch/DNS/rate-limit evidence |
| Indexer | Saved enabled torrent indexer, successful operator Test, supported movie/result metadata |
| Metainfo | Actual bounded torrent-body response or separately implemented magnet path; exact admitted hash/layout/trackers |
| Application | Owned cache, authorized stopped registration, confirmed scheduling and authenticated playback on the exact candidate |

Source configuration, source availability, local integration tests and deployed film acceptance are separate results. No real provider query, download, configuration write, VPN change or deployment was performed during this research.
