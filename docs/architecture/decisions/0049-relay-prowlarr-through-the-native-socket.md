# ADR-0049 — Relay Prowlarr search and metainfo through the native socket

The server stops calling the acquisition Prowlarr over HTTP; the native engine performs the fixed search and torrent-body requests inside the VPN namespace and answers over its authenticated Unix socket.

- Status: accepted by the owner 2026-12-17 with the eight conditions below. Construction not started; nothing here is qualified on the Pi.
- Date: 2026-12-17.
- Related: #313, #306, ADR-0035, ADR-0036, [retrieval specification](../specs/on-demand-retrieval.md), [acquisition guide](../../../deploy/local-discovery/prowlarr-acquisition-setup.md).

## Verified context

- The acquisition Prowlarr must egress through the VPN only (ADR-0035). It therefore runs in the
  Gluetun network namespace, like the retrieval client (`network_mode: service:gluetun`), with no
  host port.
- The server accepts only `PROWLARR_URL=http://127.0.0.1:<port>` (`apps/server/src/config.ts`).
  Loopback is per network namespace, so the application container cannot reach that listener. The
  acquisition guide forbids relaxing the origin validator or reusing an administration endpoint.
- The Prowlarr API key is held by the server today (`PROWLARR_API_KEY`, expiry in
  `apiKeyExpiresAtMs`).
- The native engine already crosses that namespace boundary for torrent bodies:
  `scripts/retrieval_metainfo.py` runs a fixed guard binary with `docker exec -i` in the client
  container, bracketed by network observations and a permit.
- The native control socket serves one request at a time: `_Handler.handle` takes a non-blocking
  lifecycle lock and drops a concurrent request (`scripts/retrieval_native_socket.py`). Frame
  versions 1 to 6 are in use; the socket name is fixed to `control.sock`.

## Options and weighted decision

- A: run the application container in the Gluetun namespace.
- B: relay search and metainfo through the native engine's authenticated Unix socket.
- C: a `socat` sidecar in the Gluetun namespace exposing Prowlarr's port on a Unix socket mounted
  into the application.
- D: an internal Docker network between the application and Gluetun, with the origin validator
  widened to a service name.
- F: a filtering guard in the Gluetun namespace exposing a Unix socket mounted into the
  application; the server keeps its HTTP semantics and the key.

Excluded before scoring: a second Prowlarr outside the VPN (egress outside the tunnel, forbidden
by ADR-0035) and host networking for the application (removes the container network boundary).

Scores are design judgments, not measurements.

| Criterion | Weight | A | B | C | D | F |
|---|---:|---|---|---|---|---|
| Isolation and least privilege | 45 | 1: the whole web application joins the VPN namespace | 4: closed typed operations, key leaves the server | 3: full Prowlarr API reachable from the application | 2: Prowlarr reachable over a network, validator widened | 4: allow-listed routes, key stays in the server |
| Coherence with the existing design | 30 | 1: contradicts ADR-0035's two-namespace split | 4: reuses the socket, HMAC frames and the guard hop | 3: new component, same Unix-socket idea | 2: contradicts the acquisition guide | 3: new filtering binary beside the existing guards |
| Simplicity and delivery | 25 | 4: one Compose line | 2: protocol version, second channel, both suites | 4: one pinned sidecar | 4: one network and one validator change | 3: one small binary and a mount |

| Weighted points | A | B | C | D | F |
|---|---:|---:|---:|---:|---:|
| Isolation | 45 | 180 | 135 | 90 | 180 |
| Coherence | 30 | 120 | 90 | 60 | 90 |
| Simplicity | 100 | 50 | 100 | 100 | 75 |
| **Total / 500** | **175** | **350** | **325** | **250** | **345** |

B is selected, 5 points ahead of F. The margin is inside the noise of the scores: with simplicity
at 40 (isolation 40, coherence 20) F and C reach 340 and B 320; with isolation at 60 (coherence
25, simplicity 15) B reaches 370 and F 360. The owner validated these weights and B on
2026-12-17. F is the recorded fallback (condition 8).

## Conditions of the decision

1. **Separate search channel.** Search and metainfo never use the control slot. The engine serves
   them on a second socket, `search.sock`, in the same private directory, with its own lifecycle
   lock. A test proves that a control request is answered while a search is in flight.
2. **Protocol version 7, closed typed fields.** Version 7 is accepted on `search.sock` only;
   versions 1 to 6 are refused there, and 7 is refused on `control.sock`. Operations:
   - `list_indexers`: no argument.
   - `search`: `{indexerId, tmdbId, kind: "movie", query ≤ 200 characters, categories ∈ {2000}}`.
   - `read_metainfo`: one opaque locator id issued by an earlier `search`.
   The engine builds every URL: `GET` only, the fixed `/api/v1/indexer`, `/api/v1/indexerstatus`,
   `/api/v1/search` and indexer download routes, no redirect, 2 MiB, 20 s. No caller string
   becomes a path, a host or a header.
3. **The key leaves the server.** `PROWLARR_URL`, `PROWLARR_API_KEY` and `apiKeyExpiresAtMs` are
   removed from the server configuration. The engine holds the key with its name, expiry (90 days
   at most) and rotation record, and refuses every operation once it has expired.
4. **Guarded namespace hop.** The engine reaches Prowlarr through a fixed guard binary run by
   `docker exec -i` in the client container; the key travels on standard input, never in `argv`.
   Each request is bracketed by the same before/after network observation and permit as
   `retrieval_metainfo.py`; a changed observation discards the answer.
5. **One validator.** Locator and URL validation lives in Python only. TypeScript checks response
   shapes. Shared contract fixtures (request and response frames) run in both suites.
6. **Explicit degraded state.** When the engine is absent or unqualified, discovery reports
   "search unavailable". There is no fallback to direct HTTP.
7. **Rate limit and logging.** The engine limits requests per credential and logs a search by
   operation, indexer id and categorical result, never the query text, a locator or a URL.
8. **Reversal trigger.** If condition 1 cannot be met without weakening the control socket's
   single-operation guarantee, stop and switch to F.

## Construction

- **Locators.** `search` returns, per release, a closed projection of the fields the discovery
  adapter reads today (indexer id, info hash, size, seeders, identifiers, categories, info URL)
  plus a random 128-bit locator id when Prowlarr offers a torrent-body link on its own origin. The
  engine keeps the link in a bounded in-memory table (1,024 entries, 15 minutes). An unknown or
  expired id answers `locator_unknown`; the server searches again. The stored candidate field
  `metainfoPath` becomes the locator id; an old stored path grants nothing.
- **Frames.** Same authentication as versions 1 to 6 (HMAC-SHA256 over the domain and raw bytes,
  peer UID/GID check, canonical JSON, five-second validity). Requests stay under 16 KiB;
  responses under the existing 4 MiB bound (a 2 MiB torrent body is 2.7 MiB in base64).
- **Server.** `prowlarr-discovery.ts` and `prowlarr-metainfo-reader.ts` take a search transport
  instead of `fetch`, origin and key. Candidate filtering, ranking and the indexer backoff stay in
  TypeScript. Returned bytes remain unadmitted until the existing info-hash, geometry and tracker
  checks.
- **Deployment.** The application container mounts the private socket directory; the Pi Compose
  wiring follows in #313. The acquisition guide's "PopCornTV server wiring" section is rewritten
  with the implementation.

### Trust boundaries and abuse cases

- **Compromised server process.** It holds the frame credential, so it can search and read
  torrent bodies within the rate limit. It cannot choose a URL, reach another Prowlarr route, read
  the API key or start a transfer through this channel.
- **Search flood.** Bounded by the per-credential rate limit and the single search slot; the
  control socket is unaffected (condition 1).
- **Hostile Prowlarr or indexer answer.** Bounded size and count, strict shapes on both sides, no
  redirect followed; a torrent body is still checked against the expected info hash before
  registration.
- **Engine restart.** Locators are lost; the server searches again. No candidate becomes
  retrievable from stored data alone.
- **Tunnel down or namespace changed.** The bracketing observation fails and the answer is
  discarded; discovery reports "search unavailable".

## Consequences

- Search availability now depends on the native engine. Without it, the library and Discover keep
  working and source search is unavailable.
- Tests use synthetic Prowlarr answers and a doubled guard execution only. A real indexer, the
  real VPN file and the tunnel stay owner-run.

## Amendment (2026-12-18)

Owner decisions for #313 step 3, validated 2026-12-18. Scores are design judgments, not measurements.

- **D1 — meaning of `source_policy_enforced`.** It now means every source fetch goes only through
  the fixed guard binary in the exact client container image, inside the VPN namespace whose
  network profile fingerprint is the configured one, measured from the guard profile image id,
  the guard binary presence and a fresh typed `RegistrationNetworkObservation`. No proxy origin
  remains; `source` is always None in production. MCDA: A (guard-based measurement) 430/500,
  C 385, B 200. Reason: it measures the real egress path instead of an origin string.
- **D2 — two credentials.** `control.sock` and `search.sock` use two independent named frame
  credentials in the same configuration; the server reads both and rate limiting is per
  credential. MCDA: B (two keys) 445/500, C 355, A (one shared key) 320. Reason: a search flood
  or a leaked search key cannot reach transfer control.
- **D3 — retire protocol version 6.** `observe_source` is removed (code and tests, in the code
  step); the server no longer calls it. MCDA: retire 440/500, keep-refusing 325. Reason: dead
  surface that only refuses is still attack surface and test weight.

Consequences: the enforcement reader `scripts/retrieval_enforcement.py` measures every authority
boolean; unqualified quota, all-writers, rate and an unreadable quota project id read False.
Registration requires all-writers, rate, source, lifetime and the project id; only the physical
quota is waived before relocation. Registration, promotion and control therefore all refuse
(fail-closed) until the owner qualifies the Pi (step 4; owner decision 2026-12-18, MCDA
fail-closed 395/500, measure-now 380, relax-registration 325). The entrypoint `scripts/retrieval_native_main.py` and the generated
unit follow the [component](../diagrams/on-demand-retrieval/03-component.md) and
[deployment](../diagrams/on-demand-retrieval/08-deployment-staging.md) diagrams.

## Amendment (2026-12-26) — source set-up by the owner (#636)

Prowlarr has no host port, so the owner can neither create its account nor add a source from its page. The owner chose
option B1 on 2026-12-26. Scores are design judgments, not measurements.

| Criterion | Weight | A: private page, short relay | B1: fixed command, Internet Archive | B2: questions in the terminal | C: port on the Pi, reached by SSH |
|---|---:|---|---|---|---|
| Security | 35 | 4: full administration, also reachable by the PC's programs, but short | 5: a few fixed actions | 5: a few fixed actions | 2: open to all of the Pi |
| Works with any source | 20 | 5: Prowlarr's own forms | 1: one source | 2: each source has its own fields | 5: same page |
| Easy for the owner | 20 | 3: two machines, then the page | 5: one command, one password | 3: technical questions | 4: one SSH command |
| Closing proved | 15 | 4: checked by the command | 5: nothing opened | 5: nothing opened | 1: open all session |
| Little to build | 10 | 3: relay, account, closing checks | 4: account and one source | 2: every field type | 1: forwarder and gateway change |
| **Total /500** | 100 | 390 | **410** | 370 | 275 |

Sensitivity: moving 5 points from security to "any source" gives A 395 and B1 390. A stays the next step when a second
source is wanted.

**Decision**: `scripts/retrieval_indexer.py` creates the account `owner` and one source, Internet Archive, with the
recorded settings. Another source needs a new decision.

**Exception to conditions 2 and 4**: this command writes (`PUT` and `POST`), and it runs `curl` directly in the
Prowlarr container instead of the fixed guard. Its limits:

- The owner runs it by hand, never the engine or the server, with no film and with the server stopped.
- It uses only the exact container recorded for the session, in the network of the gateway measured for the engine.
- Its routes and settings are fixed in the code. The key and the password travel on standard input.
- It opens nothing. It ends with a check that no port is published and that no request is left.

The engine keeps its read-only route list and its guard. Sequence:
[SEQ-indexer-setup](../diagrams/on-demand-retrieval/02-sequence-indexer-setup.md).
