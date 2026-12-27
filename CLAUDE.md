# CLAUDE.md — PopCornTV

Project context for any AI agent session. Inherits the machine-global rules in
`~/.claude/CLAUDE.md` and `~/.agent-rules/common.md`; this file only adds what is specific
to PopCornTV.

## What this project is

A self-hosted media server + web player built from scratch, taking the best of Jellyfin
(free, self-hosted), Plex (automatic metadata) and Netflix (browsing and playback UX). It
serves the owner's own media files, plus single titles retrieved on demand (epic #306,
redefined 2026-11-23: prefetch when a sheet opens, progressive playback, deletion 48 h after the
last playback, favourites keep the first third; VPN only, video and subtitle files only, never
inside `MEDIA_ROOT`; requirements `docs/requirements/08-on-demand-retrieval.md`, spec
`docs/architecture/specs/on-demand-retrieval.md`, ADR-0043–0047).

## Working method

Conception precedes code (owner rule, conception gate in `common.md`):

1. Requirements — `docs/requirements/`
2. UML 2.5 in Mermaid (skill `uml-diagram-new`) — `docs/architecture/diagrams/<feature>/`
3. Decisions — MADR ADRs with an MCDA matrix — `docs/architecture/decisions/`
4. Implementation, one issue per brick, tests mandatory

## Stack (ADR-0001)

All-TypeScript pnpm monorepo. `apps/server` (Fastify 5, Drizzle + better-sqlite3, pino,
zod), `apps/web` (React 19 + Vite, hls.js), `packages/shared` (contracts). FFmpeg is an
external process driven by the server (HLS transcode when the browser cannot direct-play).
Metadata from TMDB. Node ≥ 22.

Hard rules: TypeScript strict, no `any`, named exports only, design tokens for colors /
spacing / typography, tests with every feature (Vitest unit, Playwright e2e later).

## Conventions

- Chat in French; code, comments, commits, PR bodies, docs in English.
- Conventional Commits; dedicated branch off `main` per issue; PR closes the issue.
- After every merged PR, report estimated overall project progress and current-epic progress to the owner before starting the next brick. State the basis and distinguish delivered features from test coverage.
- Every chat is named `#N Issue title` and works on that single issue.
- Log every merged PR and decision in `PROJECT_LOG.md` (skill `project-log-discipline`).
- Commit small, coherent increments throughout development. Before a session break or
  context handoff, commit completed work instead of leaving it staged. An incomplete local
  checkpoint must explicitly record its limitations and failed or unrun checks; never bypass
  hooks, weaken tests or imply delivery. Pushes retain the existing review gate.
- Keep active worktrees in durable storage, not `/tmp`. Before an interruption, record the
  branch, commit, unfinished changes, validation evidence, blockers and next action in the
  task's tracked handoff or review record. Keep secrets out of that record.
- Before pruning a missing worktree, inspect and preserve its retained index: its branch
  tip alone does not reveal staged work. A recovery archive supplements a checkpoint commit;
  it does not replace one.
- Containers follow skill `docker-hardening` (non-root, HEALTHCHECK, pinned bases, Hadolint,
  Trivy).

## Git / GitHub

- Local git email `bbd.concept@gmail.com` (personal); GitHub account `benoit-bremaud`.
- Repo **public** until the first production deployment, then private (owner rule
  2026-10-15; Public Release Checklist in the global `CLAUDE.md`).
- Default labels only until a label triptych is adopted in a dedicated PR.

## Penpot (skill penpot-mcp)

The homelab Penpot (skill penpot for daily use). The laptop instance on `localhost:9001` is
retired. Never write in another team; run the file-id test of skill penpot § 3 before every write.
The Chrome profile serves the whole project, not only Penpot (owner decision 2026-12-22).

- Instance: `https://penpot.bb-homelab.local`
- Account: `popcorntv@penpot.local`
- Chrome profile: `popcorntv`
- Penpot team: `PopCornTV`, id `9a379255-0d06-801d-8009-1358ba8a5cee`
- Penpot project: `00_readme`, id `9a379255-0d06-801d-8009-16713b26165c`
- Penpot project: `01_foundations`, id `9a379255-0d06-801d-8009-16713b418a32`
- Penpot project: `10_components`, id `9a379255-0d06-801d-8009-16713b48014d`
- Penpot project: `20_surfaces`, id `9a379255-0d06-801d-8009-16713b5059c9`
- Penpot project: `50_work`, id `9a379255-0d06-801d-8009-14f6552a82bb`
- Penpot project: `90_archive`, id `9a379255-0d06-801d-8009-1358bad02178`
- Penpot file: `00_readme`, id `9a379255-0d06-801d-8009-167143f0f795`
- Penpot file: `04_wireframes`, id `9a379255-0d06-801d-8009-14f65534239a`
- Penpot file: `02_art-direction`, id `9a379255-0d06-801d-8009-135e43129b6c`
- MCP variable: `PENPOT_MCP_KEY_POPCORNTV`, key file `~/.local/opt/penpot/keys/popcorntv.key` (`mcp-popcorntv-2026`), expires `2027-06-20`

Roles of the projects (tree of skill `design-study` § 1; study map `docs/design/README.md`):
`00_readme` workspace map (file `01_benchmark`: competitor screenshots, private);
`01_foundations` tokens and `10_components` components (from #399); `20_surfaces` validated
screens (`04_wireframes`); `50_work` the step being drawn (empty between steps); `90_archive` closed or superseded work (`02_art-direction`: style tiles A–C, D on page
`D · Spatial gallery`; `99_spikes`). The empty placeholders imported from the laptop instance
(`90_archive-local`, two `50_work` files) were deleted on 2026-12-22.

Promotion: draw in `50_work`, owner validates, move the file to `20_surfaces` (or
`01_foundations` / `10_components`); a superseded file goes to `90_archive`. Project moves go
through the Penpot RPC from a signed-in browser page (the plugin has no session cookie).

## Useful commands

- `pnpm install` — install the workspace (`better-sqlite3` and `esbuild` builds allowed).
- `pnpm dev:server` — Fastify API on <http://localhost:3000> (`GET /health`). Builds
  `packages/shared` first: its `exports` point types at `src/` and the runtime at `dist/`
  (Node refuses to strip types under `node_modules`, which is where the Docker image puts
  it). Re-run after editing the shared contracts; tests alias `src/` and need no build.
- `pnpm dev:web` — Vite dev server on <http://localhost:5173> (`/api` proxied to `API_URL`, default
  `http://localhost:3000`; e.g. `API_URL=http://localhost:3001 pnpm dev:web`).
- `pnpm typecheck` · `pnpm lint` · `pnpm format:check` · `pnpm test` · `pnpm coverage` ·
  `pnpm build`.
- `make staging-up` — local rehearsal of the production image of HEAD on
  <https://localhost:8443> (`deploy/staging/compose.yml`, env `.env.staging`).
  `make staging-logs` · `make staging-down` (keeps data) · `make staging-reset`.
- Run product QA on the independent [Pi staging deployment](deploy/pi-staging/README.md).
  Use the [FULL staging checklist](docs/testing/qa-full-staging-checklist.md).
- `make lint-docker` · `make scan-docker-config` ·
  `make scan-docker-image IMAGE=…`.
- `mise x -- just setup` — pinned tools, including the Python infra toolchain (uv, `uv.lock`,
  ruff, mypy strict, pytest). `mise x -- just fast | check | gate` — local signed gate
  (`scripts/local-ci.py`, spec `docs/architecture/specs/local-gate-operation.md`);
  `mise x -- just merge <n>` is the only merge path.
- `node scripts/check-design-tokens.mjs` — validates the redesign token master
  (`docs/design/design-system/tokens/`, ADR-0050) and its contrast table, in the gate; `--write`
  regenerates the table.
- `mise x -- just retrieval-check` (component suite, in the gate) · `retrieval-contract` (Docker
  inspect semantics, client seccomp profile, gateway namespace read by uid 1000, gateway administration routes, source set-up on the real Prowlarr image, real quota and view helpers
  in a disposable privileged container, with the pinned gateway image restored and after `retrieval-client-build` and `retrieval-prowlarr-build`). Owner-run only, with the real VPN file: `retrieval-build`, `retrieval-init
  /abs/storage /abs/wireguard.conf MAXIMUM_RATE` (bytes/s), `retrieval-start | retrieval-status | retrieval-stop /abs/storage`,
  `retrieval-fault-f01 | retrieval-fault-f02` (`deploy/local-retrieval/README.md`).
- `mise x -- just discovery-build /abs/sixlabors.lic` then `mise x -- just discovery-init |
  discovery-start | discovery-status | discovery-stop` — empty local Prowlarr / Radarr on loopback
  (`deploy/local-discovery/README.md`).

## Current state

MVP bricks, one issue each. Done: bootstrap (repo, tooling, CI, Docker, vision, UML,
ADR-0001); #3 library scan (spec `docs/architecture/specs/library-scan.md`, ADR-0002 own
name parser, Drizzle schema `libraries` / `media` / `streams`, routes `POST|GET
/libraries`, `POST /libraries/:id/scan`, `GET /libraries/:id/media`; library roots are
confined under `MEDIA_ROOT`, `HOST` defaults to loopback); #4 TMDB metadata (spec
`docs/architecture/specs/tmdb-metadata.md`, ADR-0003: plain `fetch` client, id-first
matching, metadata columns + JSON `genres` / `cast` on `media`, documentary derived from
genre 99, artwork cached by digest under `ARTWORK_DIR`, scan chains the enrichment,
`POST /libraries/:id/enrich`, `GET /artwork/:file`); #5 catalog grid (ADR-0004); #7 direct
play (spec `docs/architecture/specs/direct-play.md`, ADR-0005: pure `decidePlayback` in
`packages/shared` fed by `canPlayType`, `GET /media/:id/file` with single-range 206 and the
path guard re-run per request, Play + native `<video>` player in `DetailDialog`); #8 HLS
transcode (spec `docs/architecture/specs/hls-transcode.md`, ADR-0006: every Play posts
`/playback/sessions`, the server confirms direct play with `directPlayMime` or runs FFmpeg
into an in-memory session — H.264/AAC copied, the rest re-encoded, MPEG-TS EVENT playlist,
60 s idle watchdog + 20 s web heartbeat, hls.js loaded on demand; #74
ADR-0012: at the limit a Play takes over the caller's own oldest session, else for an owner
the oldest viewer one); #9 resume (spec
`docs/architecture/specs/resume-playback.md`, ADR-0007: `watch_progress` keyed by
`profile_id` `'default'` until #10, `PUT /media/:id/progress` (now under `/profiles/:profileId/`, #10) every 10 s / on pause / on
close, `GET /progress`, `startSec` → FFmpeg `-ss` + `offsetSec` in the answer, Next episode
button); #10 profiles (spec `docs/architecture/specs/profiles.md`, ADR-0008: `profiles`
table seeded with `default` / `Me`, `watch_progress.profile_id` FK cascade, progress
routes under `/profiles/:profileId/`, "Who's watching?" remembered in `localStorage`,
profile management per user since #18, last profile undeletable); #24 subtitles
(spec `docs/architecture/specs/subtitles.md`, ADR-0009: embedded text tracks only, pure
`subtitleTracks` in `packages/shared`, `GET /media/:id/subtitles/:index?offsetSec=` extracts
with FFmpeg on demand, caches the unshifted WebVTT under `TRANSCODE_DIR/subtitles` and shifts
the cues for a resumed HLS timeline, one `<track>` per offered track); #18 lot 1 accounts
(spec `docs/architecture/specs/auth.md`, ADR-0010: `users` / `sessions` / `auth_tokens` /
`auth_events`, `profiles.user_id`, opaque session token stored as SHA-256 in
`pctv_session` / `__Host-pctv_session`, `PUBLIC_URL` required, CSRF by `Origin` /
`Sec-Fetch-Site`, one-time setup link in the log, routes declare `config.access`
`public` | `owner`, profiles and playback sessions per user; invitations, resets, account
administration and the event list are lot 2); #73 lot 2 (`token-repository` single-use
invite / reset links redeemed by `POST /auth/redeem`, owner `user-routes` for accounts,
devices, links and `GET /auth/events`, last owner protected, web `RedeemForm` +
`AdminPanel` from the account menu); #72 global rate limit (ADR-0011, spec auth R13:
`@fastify/rate-limit` as the first root `onRequest` hook keyed on `clientKey`, 300 / min per
client, `MEDIA_ROUTE` routes in a 3000 / min bucket, `buildApp` is async); #123 library management
(spec `docs/architecture/specs/library-management.md`, ADR-0014: owner `GET
/libraries/folders` lists the direct sub-folders of `MEDIA_ROOT`, `PATCH|DELETE
/libraries/:id`, overlapping roots refused `409 root_in_use`, delete under the library lock,
synchronous scan, web `LibrarySection` in `AdminPanel` + "Add a library" on the empty
catalog; an empty JSON body is accepted on every route, #122); #131 continue-watching row
(ADR-0015); #132 scheduled scan (spec `docs/architecture/specs/scheduled-scan.md`,
ADR-0016: `SCAN_INTERVAL_MIN`, default 60, `0` off, an in-process unref-ed timer runs the
route's `scanLibrary` on every library in turn, a busy one skipped, no overlap, stopped and
awaited in `preClose`); #133 watched marks (spec `docs/architecture/specs/watched-marks.md`,
ADR-0017: nullable `watch_progress.watched_at`, `finished` = mark or ≥ 90 %, `PUT|DELETE
/profiles/:profileId/media/:id/watched`, a series applies to its episodes, unwatched forgets
the row, poster ✓ via `WatchedContext`); #134 progress carry-over (spec
`docs/architecture/specs/progress-carry-over.md`, ADR-0018: before missing rows are pruned,
their `watch_progress` moves to the one present file of the same title, pure `identity`);
#135 search (spec `docs/architecture/specs/search.md`: client-side `searchItems` over titles
and cast names, accent- and case-folded, title matches first, the results grid replaces the
rows); #136 audio track (spec `docs/architecture/specs/audio-track.md`, ADR-0019: pure
`audioTracks` / `effectiveAudioIndex` / `matchAudioTrack` in `packages/shared`, `audioIndex`
0–99 on `POST /playback/sessions`, a non-default track forces HLS with `-map 0:a:N`, Audio
select in `DetailDialog` matched by language on each played episode); #127 Discover + wishlist (spec
`docs/architecture/specs/discover-wishlist.md`, ADR-0020: `src/discover/` routes over the
TMDB client — `GET /discover?list=trending|popular&kind=movie|tv` fresh 15 min, then served stale
while one shared call refreshes it, the four lists warmed on `onReady` (ADR-0027, #257),
`/discover/search`, `/discover/:kind/:tmdbId`, lazy `w342` posters through the artwork cache
at `/discover/poster/:file` for handed-out paths only — per-profile `wishlist` table (FK cascade), `PUT|DELETE
/profiles/:profileId/wishlist/:kind/:tmdbId` (`PUT` reads the facts from TMDB), "Available" is a join
on `media.tmdb_id`, web Library / Discover tabs, "Play in my library" opens the library
dialog; no Seerr request, #128); #182 logging (spec `docs/architecture/specs/logging.md`,
ADR-0021: `LOG_LEVEL` validated, pino redact, one `http.request` line per answer through
the `OneLinePerRequest` log controller, `event: "<domain>.<action>"` on every domain line,
`auth_events` mirrored into the log by `EventRepository.record` without `usernameTried`,
`scripts/log-coverage.mjs` in `pnpm lint` refuses a silent `catch`); #162 + #92 running version (spec
`docs/architecture/specs/app-version.md`, ADR-0022: `APP_VERSION` build argument, `dev`
by default, signed-in `GET /version`, `/health` answers `{ status }` only, shown in the
account menu); #169 Back closes layers (spec `docs/architecture/specs/history-back.md`,
ADR-0024: `useHistoryLayer` pushes `{ pctvLayer }` per open `<dialog>`, `popstate` closes it,
a button / Escape close goes back, a hand-off reuses the entry, a reload leaves it; amended by ADR-0041, own paths per view and title); #177 real 404 (ADR-0025, spec deploy-homelab R3a: no
`index.html` fallback in Caddy, `handle_errors 404` → static `404.html` (second Vite entry)
with the `(popcorntv_headers)` snippet, amended by ADR-0041 (Caddy rule revisited in #400), raw-path `/api` misses answer JSON,
`make check-not-found` replays the matrix).
#176 duplicate titles (spec `docs/architecture/specs/duplicate-titles.md`, ADR-0026: pure
`titleKey` / `collapseCopies` in the web catalog, one card per title across libraries, the
first copy as a stable card, the most recently saved copy drives progress and mark, TMDB key per movie / TV namespace, `loadCatalog` returns `{ libraries, media }`, a Copy select
in `DetailDialog`; series never collapsed).
#118 confined FFmpeg input (ADR-0028: `localInputArgs()` from `src/ffmpeg-input.ts` before every
`-i` — `-protocol_whitelist file` + `-format_whitelist` of the scanner's containers and MPEG-TS).
#184 where to watch (spec `docs/architecture/specs/where-to-watch.md`, ADR-0029: `GET
/discover/:kind/:tmdbId/providers` reads TMDB watch providers for `FR` only, fresh 24 h then
stale-while-refresh, 500 titles LRU; link pinned to `https://www.themoviedb.org`, none → no
offer; logos at `w92` via `GET /discover/logo/:file`, issued paths only; web `WhereToWatch` in
`TitleSheet` and `DetailDialog` (film / series with a `tmdbId`), every offer opens the TMDB
watch page in a new tab, `noopener noreferrer`; no third-party stream ever touched).
#645 film time on the playback bar (ADR-0055, spec hls-transcode §2.4: pure `withFilmTime` puts
`EXT-X-GAP` segments up to `offsetSec` before the converted ones in the served playlist, the web
gives the known length to hls.js, so the player's time is the film's time everywhere and subtitles
are asked unshifted; a jump outside the converted part closes the session and opens one there, a
film still arriving goes back with a message).
#277 wishlist notifications (spec `docs/architecture/specs/wishlist-notifications.md`, ADR-0030:
in-app only — `notifications` table + header `NotificationBell` polled every 5 min, `PUT
…/notifications/read` on open; "my providers" per profile in `profile_providers`, toggled from
`WhereToWatch`; `WISHLIST_CHECK_INTERVAL_MIN` (default 60, `0` off) runs `availability-check`
serially on the shared providers `StaleCache`, pure `availabilityEvents` diffs `wishlist.seen_in_library`
/ `seen_provider_ids` — first provider look is a baseline, only flatrate / free / ads of my providers
notify; the timer helper `src/timer.ts` is shared with the scheduled scan).
#278 personal title link (spec `docs/architecture/specs/title-link.md`, ADR-0031: `title_links`
keyed by `(kind, tmdb_id)`, `GET /title-links/:kind/:tmdbId` answers `{ url, editable }` to any
signed-in caller, `PUT | DELETE` owner-only, pure `normaliseTitleLink` in `packages/shared`
(http(s), host, no credentials, ≤ 2048), web `TitleLink` under *Where to watch* opens it in a
new tab; the server never fetches it, never logs it).
#327 local discovery services (epic #306; spec `docs/architecture/specs/local-discovery-topology.md`,
ADR-0036: separate Compose project `deploy/local-discovery/` — pinned Prowlarr, Radarr rebuilt from
source with the corrected ImageSharp (Six Labors license as BuildKit secret), one Caddy ingress built
from source; applications on an internal network with no host port, the two administration ports on
`127.0.0.1` only after the private authentication proof; Python controller
`scripts/local_discovery.py` (init / start / status / stop, state under ignored
`data/local-discovery/`, 90-day credentials, fail-closed: any failed proof withdraws the ports or
stops the owned services); no source configured, nothing retrieved; the gate rebuilds and replays
the real-container journey only for a diff touching `DISCOVERY_PATHS`, or when forced with
`LOCAL_CI_DISCOVERY=1`).
#328 VPN-only retrieval infrastructure (epic #306; spec `docs/architecture/specs/nordvpn-retrieval.md`,
ADR-0035: separate Compose project `deploy/local-retrieval/` — Gluetun rebuilt from source (WireGuard)
and a pinned qBittorrent sharing its network namespace, kill switch, no host port; Python controller
`scripts/local_retrieval.py` (init / start / status / stop, categorical refusals, manifest v2 keyed by
filesystem UUID, 90-day credentials, AMD64 and ARM64 pins); dedicated ext4/XFS mount
`nodev,nosuid,noexec`, 100 GiB at most (`scripts/create_retrieval_storage.py --size-gib`), 2 GiB
reserve, refused when it shares a tree with `MEDIA_ROOT` or when `MEDIA_ROOT` is undeclared (`none` = no library); empty client, nothing retrieved; owner-run
fault executors F01 / F02; the real VPN file and tunnel are never used by an agent or the gate).

Server layout (flat, component diagram 03): `src/library/` holds the pure `name-parser`
and `path-guard`, the `ffprobe` runner (only process egress), the `folder-lister` (one-level `readdir` of `MEDIA_ROOT`), the `scanner`, the pure `identity` (carry-over keys, ADR-0018), the `scheduler` (interval rescans, ADR-0016), the per-library
`lock` (scan + included enrich and explicit enrich never overlap), the Drizzle `repository`
and the `routes`; `src/playback/` the pure `range` parser, the
streaming `routes`, the pure `ffmpeg-args` and `film-time-playlist` (gap segments, ADR-0055), the `transcoder` (child-process egress to
FFmpeg sessions, `spawn` injected), the `keyframe-probe` (ADR-0023), the `session-manager` and the `session-routes`; `src/progress/` the `watch_progress`
`repository` and its `routes`; `src/profiles/` the `profiles` `repository` and its `routes`; `src/discover/` the `wishlist-repository`
(and the local `tmdb_id` match, the `seen_*` state), the `my-provider-repository`, the
`notification-repository` and `notification-routes` (#277), the `availability-check` (timer +
pure `availabilityEvents`, ADR-0030), the generic `stale-cache` (ADR-0027 pattern, lists and watch
providers) and the Discover `routes` (ADR-0020), the `title-link-repository` and `title-link-routes` (ADR-0031); `src/metadata/` the `tmdb-client` (only HTTP egress,
`fetch` injected), the pure `matcher` (match + map), the `artwork-cache`, its
`repository`, the `service` and the `routes`; `src/auth/` the `hasher` (only argon2 import), the `token` helpers, the `setup-token`, the
in-memory `limiter`, the `user` / `session` / `token` / `event` repositories, the access `hook`, the
`routes` (public and self-service) and the owner `user-routes`;
`src/timer.ts` the `startSerialTimer` behind both schedules;
`src/ffmpeg-input.ts` the `localInputArgs` put before every FFmpeg / ffprobe `-i` (ADR-0028);
`src/http.ts` the route helpers and the `Caller` type; `src/logging.ts` the logger options
(`LOG_LEVELS`, `REDACT_PATHS`, `loggerOptions`), `requestLevel`, the `OneLinePerRequest`
log controller and `registerRequestLog`; `src/db/`
the schema and `openDatabase` (migrations in `apps/server/drizzle`, generated by
drizzle-kit — build `packages/shared` first — applied at start).
