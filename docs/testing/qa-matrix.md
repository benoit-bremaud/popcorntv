# QA coverage ledger — PopCornTV

Historical evidence by screen or flow, kept separately from future test preparation. Cell format: `date · SHA · environment · OK | KO #N | — (reason)`. Baselines include [2026-11-08 Pi](../architecture/qa/2026-11-08-full-pass-pi.md), [2026-11-10 Pi](../architecture/qa/2026-11-10-full-pass-pi.md), [2026-11-11 full staging](../architecture/qa/2026-11-11-full-pass-staging.md) and [2026-11-12 targeted TMDB staging](../architecture/qa/2026-11-12-tmdb-pass-staging.md). The original table below retains its original viewport/tool limitations; later dated sections record subsequent checks. A row is complete when every cell carries a date or a reason.

The #308 experimental rows at the end record local recovery/player evidence separately from
deployed-product QA. They do not supersede the historical Pi/staging results or certify the
wishlist-to-ready workflow.

## Next full staging session — preparation 2026-11-18

Use the [full staging QA checklist](qa-full-staging-checklist.md) on the exact
deployed production image through its real staging ingress. It covers all ten
FULL domains and P0–P2 items, with input boundaries, state transitions, regression
replay, accessibility, inspector/server logs, fault recovery and resource evidence.
Every case starts **NOT TESTED**. Preparing it is not a deployment or an executed
QA pass. Update ledger cells only after observing the corresponding case on the
recorded staging SHA; local gate and historical Pi results remain separate.

| Area | Planned project cases | Current session status |
|---|---|---|
| Setup, sign-in, invitations, reset, password/device/account lifecycle | STG-01–04, STG-06 | NOT TESTED — future disposable seeded accounts |
| Profiles and per-account isolation | STG-05, STG-15, STG-18–20 | NOT TESTED — future staging session |
| Libraries, scan, metadata and existing schedules | STG-07–09 | NOT TESTED — fixture roots/media and pass-window logs required |
| Catalog, search, dialogs, history and episode navigation | STG-10–11, STG-16 | NOT TESTED — real browsers and populated fixtures required |
| Direct/HLS playback, audio, subtitles and progress | STG-12–15 | NOT TESTED — direct/transcode/multitrack/series fixtures required |
| Discover, providers, wishlist, notifications and title links | STG-17–19 | NOT TESTED — valid authorized staging TMDB configuration required |
| #309 persistent preparation request contract | STG-20 | NOT TESTED — no acquisition/readiness claim from persistence alone |
| Input sweep, past defects and exploration | STG-21–23 | NOT TESTED — replay both staging baselines and all applicable ledger sections |
| #327 separate discovery infrastructure | Discovery annex in the checklist | NOT TESTED on staging — only if explicitly included in that topology |
| #328 VPN-only retrieval infrastructure | E328-02/03 replayed on the deployed topology | NOT TESTED on staging — owner-run, see the #328 section below |
| #315 A complete-file acquisition trial | Separate milestone acceptance | BLOCKED until #310/#311/#314 A are integrated and real-service writes separately authorized |
| Progressive readiness, child acquisition policy, second backend | #312/#313/#314 B/#316/#325 | No current delivery claim; reassess applicability at the deployed SHA |

Security execution additionally requires the confirmed read-only scope and test
cards. Historical rate-limit bursts are not replay instructions. Blocked checks,
missing screen-reader/viewport/media capabilities and absent server logs never
become a fresh PASS by linking an earlier test. See the checklist for exact
reporting, redaction, ownership/cleanup and staging-attestation conditions.

## Historical flow ledger

| Flow | Nominal | Error | Offline | Back | Accessibility | Responsive |
|---|---|---|---|---|---|---|
| Sign-in / setup | — (owner session in use, no sign-out) | — (needs sign-out or a new account, forbidden by the rules of this pass) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | — (not reachable) | — (A11Y-08 not reachable) | — (window floor 619 px, 320/390 not reachable) |
| Redeem link | — (no link redeemed (would consume or create one)) | — (needs sign-out or a new account, forbidden by the rules of this pass) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | — (not reachable) | — (not reachable) | — (window floor 619 px, 320/390 not reachable) |
| Profile picker + management | 2026-11-08 · 0698684 · Pi · OK | 2026-11-08 · 0698684 · Pi · OK (XSS, empty, RTL, whitespace probes; alert shown) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · 0698684 · Pi · OK (reload keeps profile) | 2026-11-09 · 15b9179 · unit (jsdom) + e2e · OK (A11Y-02 false positive, [report](../architecture/qa/2026-11-09-issue-173-profile-picker-name.md)); 2026-11-10 · 11b2edd · Pi · OK ([report](../architecture/qa/2026-11-10-full-pass-pi.md)) | — (window floor 619 px, 320/390 not reachable) |
| Library catalog + rows | 2026-11-08 · 0698684 · Pi · OK · [shot](../architecture/qa/2026-11-08-full-pass-pi/03-continue-watching-and-top-rated.jpg) | 2026-11-08 · 0698684 · Pi · OK (empty/missing artwork states) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · 0698684 · Pi · OK | 2026-11-08 · 0698684 · Pi · KO #170 · [shot](../architecture/qa/2026-11-08-full-pass-pi/03-continue-watching-and-top-rated.jpg) | 2026-11-08 · 0698684 · Pi · OK (619 px) · [shot](../architecture/qa/2026-11-08-full-pass-pi/17-narrow-619-home.jpg) |
| Search | 2026-11-08 · 0698684 · Pi · OK · [shot](../architecture/qa/2026-11-08-full-pass-pi/07-library-search-results.jpg) | 2026-11-08 · 0698684 · Pi · OK (%, tags, 500 chars, whitespace) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · 0698684 · Pi · OK | 2026-11-10 · 11b2edd · Pi · OK ([report](../architecture/qa/2026-11-10-full-pass-pi.md)) | 2026-11-08 · 0698684 · Pi · OK (619 px) |
| Detail dialog | 2026-11-08 · 0698684 · Pi · OK | — (no error path in this flow) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · f5ef04f · e2e · OK (#169, [report](../architecture/qa/2026-11-08-issue-169-history-back.md)) | 2026-11-10 · 11b2edd · Pi · OK ([report](../architecture/qa/2026-11-10-full-pass-pi.md)) | 2026-11-08 · 0698684 · Pi · OK (619 px) · [shot](../architecture/qa/2026-11-08-full-pass-pi/18-narrow-619-dialog.jpg) |
| Direct play | 2026-11-08 · 0698684 · Pi · OK · [shot](../architecture/qa/2026-11-08-full-pass-pi/20-direct-play-sprite-fright.jpg) | — (no error path in this flow) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · bdc52fc · unit (jsdom) · OK, pending Full QA (#169, [report](../architecture/qa/2026-11-08-issue-169-history-back.md)) | — (player controls native, not audited) | — (window floor 619 px, 320/390 not reachable) |
| HLS play | 2026-11-08 · 0698684 · Pi · OK · [shot](../architecture/qa/2026-11-08-full-pass-pi/06-hls-player-sintel.jpg) | — (no error path in this flow) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · bdc52fc · unit (jsdom) · OK, pending Full QA (#169, [report](../architecture/qa/2026-11-08-issue-169-history-back.md)) | — (player controls native, not audited) | — (window floor 619 px, 320/390 not reachable) |
| Resume | 2026-11-08 · a0aedb0 · local prod build · OK (#55 fixed: copied resume reports the real start) · [report](../architecture/qa/2026-11-08-issue-55-resume-offset.md) | — (no error path in this flow) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · 0698684 · Pi · OK | — (not audited) | — (window floor 619 px, 320/390 not reachable) |
| Next episode | — (no series with episodes in the libraries) | — (no series) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | — (no series) | — (no series) | — (window floor 619 px, 320/390 not reachable) |
| Subtitles | — (no file with a text track reached) | 2026-11-08 · 0698684 · Pi · OK (index 999 / -1 / 0 probes: 404/400/200) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | — (no track) | — (no track) | — (window floor 619 px, 320/390 not reachable) |
| Audio track | 2026-11-08 · 0698684 · Pi · KO #157 | — (no multi-audio file) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | — (no multi-audio file) | — (no multi-audio file) | — (window floor 619 px, 320/390 not reachable) |
| Watched marks | 2026-11-08 · 0698684 · Pi · OK | 2026-11-08 · 0698684 · Pi · OK (double click, delete twice) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · 0698684 · Pi · OK | — (not audited) | — (window floor 619 px, 320/390 not reachable) |
| Continue watching | 2026-11-08 · 0698684 · Pi · OK · [shot](../architecture/qa/2026-11-08-full-pass-pi/03-continue-watching-and-top-rated.jpg) | — (no error path in this flow) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · 0698684 · Pi · OK | 2026-11-08 · 0698684 · Pi · KO #170 · [shot](../architecture/qa/2026-11-08-full-pass-pi/03-continue-watching-and-top-rated.jpg) | — (window floor 619 px, 320/390 not reachable) |
| Discover rows | 2026-11-08 · 0698684 · Pi · OK | 2026-11-08 · 0698684 · Pi · OK (bad list/kind, ids probes: 400/404) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · 0698684 · Pi · OK | — (not audited) | — (window floor 619 px, 320/390 not reachable) |
| Discover search | 2026-11-08 · 0698684 · Pi · OK | 2026-11-08 · 0698684 · Pi · OK (XSS, SQL-ish, empty, 300 chars) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · 0698684 · Pi · OK | 2026-11-10 · 11b2edd · Pi · OK ([report](../architecture/qa/2026-11-10-full-pass-pi.md)) | — (window floor 619 px, 320/390 not reachable) |
| Discover with TMDB unreachable (#179) | — (error-only flow) | 2026-11-08 · local prod build · OK (502 on rows, search, sheet, add) · [report](../architecture/qa/2026-11-08-issue-179-tmdb-unavailable.md) | 2026-11-08 · local prod build · OK (proxy to a closed port) | — (no navigation in this flow) | — (no UI change) | — (no UI change) |
| Title sheet | 2026-11-08 · 0698684 · Pi · OK | 2026-11-08 · 0698684 · Pi · OK (movie/abc, -1, 99999999) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · bdc52fc · unit (jsdom) · OK, pending Full QA (#169, [report](../architecture/qa/2026-11-08-issue-169-history-back.md)) | — (not audited) | — (window floor 619 px, 320/390 not reachable) |
| My list | 2026-11-08 · 0698684 · Pi · OK | 2026-11-08 · 0698684 · Pi · OK (random profile 404, book kind 400) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · 0698684 · Pi · OK | — (not audited) | — (window floor 619 px, 320/390 not reachable) |
| Play in my library | 2026-11-08 · 0698684 · Pi · OK | — (no error path in this flow) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · bdc52fc · unit (jsdom) · OK, pending Full QA (#169, [report](../architecture/qa/2026-11-08-issue-169-history-back.md)) | — (not audited) | — (window floor 619 px, 320/390 not reachable) |
| Admin: accounts | 2026-11-08 · 0698684 · Pi · OK | — (no destructive action by rule) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · 0698684 · Pi · OK | 2026-11-10 · 11b2edd · Pi · OK ([report](../architecture/qa/2026-11-10-full-pass-pi.md)) | — (window floor 619 px, 320/390 not reachable) |
| Admin: devices | 2026-11-08 · 0698684 · Pi · OK | — (no revoke by rule) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · 0698684 · Pi · OK | 2026-11-10 · 11b2edd · Pi · OK ([report](../architecture/qa/2026-11-10-full-pass-pi.md)) | — (window floor 619 px, 320/390 not reachable) |
| Admin: links | 2026-11-08 · 0698684 · Pi · OK | — (no link created or revoked by this pass) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · 0698684 · Pi · OK | 2026-11-10 · 11b2edd · Pi · OK ([report](../architecture/qa/2026-11-10-full-pass-pi.md)) | — (window floor 619 px, 320/390 not reachable) |
| Admin: events | 2026-11-08 · 0698684 · Pi · OK | — (no error path in this flow) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · 0698684 · Pi · OK | 2026-11-10 · 11b2edd · Pi · OK ([report](../architecture/qa/2026-11-10-full-pass-pi.md)) | — (window floor 619 px, 320/390 not reachable) |
| Libraries add / edit / delete / scan | 2026-11-08 · 0698684 · Pi · KO #163 | 2026-11-08 · f69a401 · inject tests · OK, staging owner replay pending (#163, [report](../architecture/qa/2026-11-08-issue-163-library-root.md)) | — (BLOCKED: Claude in Chrome cannot cut the network, ROB-01) | 2026-11-08 · 0698684 · Pi · OK | — (not audited) | — (window floor 619 px, 320/390 not reachable) |
| Unknown paths (#177) | 2026-11-10 · 11b2edd · Pi · OK (`/`, assets 200) | 2026-11-10 · 11b2edd · Pi · KO #256 (19 / 26 lines fail, [report](../architecture/qa/2026-11-10-full-pass-pi.md)) | — (static page, no network call) | — (no layer) | — (not audited) | — (not audited) |
| Scheduled scan | — (timer needs server logs, ROB-07) | — (needs server logs) | — (BLOCKED) | — (no UI) | — (no UI) | — (no UI) |

## Library root checks (#163)

Replay on every pass that touches library creation or the path guard (owner, `POST /api/libraries`):

1. A missing folder under `MEDIA_ROOT` (`/app/media/nonexistent-qa`) answers `409
   root_unreadable` and `GET /api/libraries` lists nothing new; the admin form shows "The
   server cannot read this folder."
2. A file instead of a folder, a link under `MEDIA_ROOT` pointing outside it, and a dangling
   link answer the same `409 root_unreadable`.
3. NUL (`\u0000`), newline, tab, DEL and a C1 control in `rootPath` answer `400
   invalid_request`; the same characters inside `name` answer 400 on create and on rename
   (`PATCH`), and the old name stays.
4. A trailing slash is stored without it; surrounding whitespace in the name is trimmed (a
   final newline too, so it is accepted).
5. Accented folder names (NFC and NFD) that exist are accepted as written.
6. Unchanged: `/etc`, `../etc`, `/app/media/../../etc` answer 400, an existing root `409
   root_in_use`, a link to another library's root `409 root_in_use`.

## Not-found checks (#177)

Replay on every pass that touches a Caddyfile, the web build entries or the deploy:

1. `make staging-up` then `make check-not-found`: every line is `ok` (unknown paths,
   dotfiles, trailing slash, deep paths, `HEAD`, query strings, `/index.html/x`, encoded
   dots answer `404 text/html`; `/`, `/index.html`, a hashed asset and the favicon `200`).
2. `/api`, `/api/artwork/..%2f..%2fetc%2fpasswd`, `/api/%2e%2e/nope` answer `404
   application/json`, never HTML; `/api/health` still `200`.
3. The 404 page renders with the token styles (no CSP violation in the console) and its
   link lands on the catalog.
   The spilled popcorn box (#264) shows above the code, the four kernels in the air hop for a
   few seconds then rest (under 5 s), nothing moves with reduced motion, and at 320 / 390 px the
   illustration shrinks without a horizontal scroll; a screen reader skips it.
4. A setup or redeem link (`/#…`) still opens its form: the hash flows only use `/`.
5. On the Pi, after an owner deploy that copies the homelab Caddyfile: same matrix with the
   Pi origin (`scripts/not-found-check.sh https://popcorntv.bb-homelab.local`).

## Discover TMDB failure checks (#179)

Replay on every pass that touches Discover, the title sheet or the wishlist:

1. Start the server with `TMDB_API_KEY` set and TMDB unreachable (`NODE_USE_ENV_PROXY=1
   HTTPS_PROXY=http://127.0.0.1:9`, a closed port): `GET /discover`, `/discover/search`,
   `/discover/movie/1` and `PUT …/wishlist/movie/1` answer `502 tmdb_unavailable`, never
   `500`; the log has one `discover.tmdb.failed` line per call, without the API key.
2. A `200` whose body is not JSON cannot be produced by hand (`API_BASE` is fixed to
   `https://api.themoviedb.org`, TLS pinned by the CA store): covered by the client and
   route tests only.
3. After TMDB comes back, the next call answers normally (no poisoned state).
4. The web Discover tab shows its muted line instead of a row, never a blank page.

## Resume checks (#55, ADR-0023)

Replay on every pass that touches playback, with an H.264 file copied to HLS (not
re-encoded) and one with a text subtitle track:

1. Resume at a position a few seconds after a keyframe: the picture, the subtitles and the
   position saved after 10 s agree with the media time (no forward drift on the next
   resume).
2. Resume exactly on a keyframe: same agreement (FFmpeg backs its seek off with B-frames).
3. Resume a file whose audio leads the video keyframe (e.g. an MKV remuxed from a TV
   recording): same agreement.
4. The server log shows `playback.session.opened` with `offsetSec` ≤ `startSec` and no
   `playback.keyframe.failed`.

## Continue watching checks (#140)

Replay on every pass that touches the catalog, the detail dialog or the player:

1. Play a film from the row for a minute, close the player then the detail dialog at once
   (Escape twice): the row shows the new position without another dialog close.
2. Same with the network throttled (DevTools "Slow 4G"): the row updates once the last
   `PUT …/progress` answers, never to the older position.
3. Open and close a detail dialog without playing: the row reloads at once.
4. Open and close two titles quickly in turn: the row keeps the latest answer.

## Back navigation checks (#169)

Replay on every pass that touches a dialog (spec history-back, ADR-0024):

1. Open a title, press Back (phone Back gesture): the dialog closes, the app stays.
2. Open a title, Play, Back: the player closes and the detail stays; Back again closes it.
3. Close a dialog by its button or Escape, then Back: nothing reopens and the app stays
   only if there was an entry before it (no dead Back press).
4. Double Back fast from the player: both layers close, the position is saved.
5. Open a title, reload: the catalog shows, no dialog; Back does not reopen one (amended by
   ADR-0041: flips to reopening the title sheet in #400).
6. Discover → title sheet → Back closes the sheet; "Play in my library" → Back from the
   detail returns to the catalog in one press.
7. Close then reopen a title at once: the new dialog stays open.

## Account menu checks (#164)

Replay on every pass that touches the header:

1. Open the account menu, press Escape: it closes and focus is on the name button
   (a visible focus ring with the keyboard).
2. Open it, click empty catalog space (mouse) or tap it (phone): it closes. A click on a
   poster both closes the menu and opens the title (the click is not swallowed).
3. Open it, click "Change password", type in the fields: the menu stays open.
4. Owner: open it, click Administration: the menu closes and the administration shows.
5. Open the menu, Tab to a poster, Enter: Escape closes the detail, not the menu; a
   second Escape closes the menu and focus stays on the poster.
6. Open the menu, Tab to the search box, type, Escape: the query clears, the menu closes,
   focus stays in the search box.
7. Sign out with the server stopped: the menu stays open and shows the error.

## Search announcement checks (#165)

Replay with a screen reader (Orca on Firefox, then NVDA or VoiceOver when available):

1. Library tab, type "heat" quickly: one announcement "1 result for “heat”" after the
   pause, not one per letter.
2. Type a query that matches nothing: "No match for “…”" is read; the visible line says
   "No title or person matches “…”".
3. Clear the field (Escape or select-all + Delete): no stale count is read afterwards.
4. Type only spaces: nothing is announced and the rows stay.
5. Discover tab, search and press Enter: "Searching for “…”…" then the count; with the
   network cut, "TMDB could not be reached." is read.
6. Empty catalog: once it has loaded, the viewer hears "Nothing to watch yet." and the
   owner hears the welcome line (same region, its text changes).
7. DOM check: exactly one `role="status"` region per tab, present before the first search
   and before the catalog loads.

## Discover live search checks (#166)

1. Discover tab, type "dune" and wait: results appear about 0.4 s after the last
   keystroke, without Enter; the network panel shows one `/discover/search?q=dune`.
2. Type "dune" quickly letter by letter: a single request goes out, not one per letter.
3. Type "dune" and press Enter at once: results appear immediately and no second
   request follows after the pause.
4. Add trailing spaces to a successfully searched query: no new request.
5. Type only spaces: no request, the rows stay, nothing is announced.
6. Escape in the field: the field, the results and the announcement clear; the rows show.
7. Throttle the network, type "da", pause, then "dark": the "da" answer arriving late
   never replaces the "dark" results.
8. Cut the network, search "dune" (failure read), restore it, press Enter: the search is
   retried. With Japanese input, no request goes out before the candidate is confirmed.
9. Screen reader: each pause reads "Searching for …" then the count, once per pause.
10. Empty and failure states are unchanged: "No title matches." and "TMDB could not be
   reached." (network cut).

## Placeholder contrast checks (#167)

1. Catalog search, Discover search, profile name, library Path ("Other folder…") and
   library Name fields: each placeholder reads `rgb(163, 154, 148)` (`--color-text-muted`) in DevTools.
2. Measured contrast: ≥ 5.9:1 on `.input` (`--color-surface-raised`), ≥ 6.5:1 on the
   catalog and Discover searches (`--color-surface`); the user-agent grey was 3.6:1 and 3.9:1.
3. Firefox: the placeholder is not dimmed further (`opacity: 1`).
4. Typed text stays `--color-text`; the placeholder never looks like a filled value.

## Identity autofill checks (#168)

1. With a password manager or identity extension active, focus the catalog search, the
   Discover search, "Add a profile" (and a profile edit name), library Name, library Path
   ("Other folder…"), the Rename field and the delete confirmation: no contact or identity
   suggestion opens.
2. Submit a new profile and a new library: no "Save contact info" prompt follows.
3. DevTools: each of those inputs carries `autocomplete="off"` and its `name` (`q`,
   `profile-name`, `library-name`, `library-path`, `library-rename`, `library-confirm`).
4. Sign-in still offers the saved username and password (`username` /
   `current-password`); setup, invitation, reset and password change still offer to
   generate and save a password (`new-password`); the setup token stays `off`.

## Title dialog action checks (#172)

1. Library dialog, film never played: "▶ Play" and "Mark as watched" sit in one row, same
   pill shape, both 44 px high (DevTools box model), one `--space-2` gap, aligned edges.
2. Film with a saved position: "▶ Resume from …", "Start over" and the watched toggle in
   that same row; the row wraps cleanly at 390 px.
3. Series: the row holds the watched toggle alone; the genre tags start one `--space-4`
   below the row (no 8 px crowding).
4. Discover sheet: "Play in my library" and "+ My list" match the library dialog row.
5. Both dialogs label the cast "Cast:" (muted) followed by the names; no "With …" line;
   no cast line when TMDB gives none.
6. The ✕ close button measures 44×44 px in both dialogs and in the player, keyboard focus
   ring visible.
7. A long title ("Harry Potter and the Philosopher's Stone") in the Discover sheet and in a
   library dialog without backdrop never runs under the close button.

## Profile picker accessible name checks (#173)

1. "Who's watching?": in DevTools › Accessibility (or the axe / Playwright
   `getByRole('button', { name })` tree), each profile button's computed name is the
   profile name alone ("Me"), never "MMe". Read the accessibility tree, not `textContent`
   or `innerText`: those include the `aria-hidden` avatar initial and give a false "MMe".
2. A profile named in RTL script with an emoji (e.g. "مريم 🎬") is announced intact, with
   no initial before it.
3. The avatar span carries `aria-hidden="true"`; the header profile switcher is named
   "Me, switch profile" with no initial before it (Chromium shows "Me , switch profile":
   the flex items add a space).

## Device label checks (#174)

1. Administration › Accounts › Devices: each device reads "<Browser> on <System>" (e.g.
   "Chrome on Linux", "Safari on iOS"), never the raw `Mozilla/5.0 …` string; hovering it
   shows the full raw User-Agent.
2. Sign in from Edge or Opera: the label says "Edge" / "Opera", not "Chrome".
3. An iPad reports "Macintosh" by default (desktop mode since iPadOS 13): "Safari on
   macOS" is expected; in mobile mode it reads "Safari on iPadOS". A Samsung TV reads
   "Device on Tizen".
4. A session opened by a non-browser client shows its raw User-Agent (e.g. `curl/8.x`); a
   session with no User-Agent header shows "Unknown device".

## Administration panel polish checks (#175)

1. Administration: every date (last sign-in, invitation expiry, shown link validity,
   device last seen, sign-in activity) reads ISO 8601 in the browser's time zone with
   its offset (e.g. "2026-11-09 00:34 +01:00", "Z" for UTC), 24 h clock, never "11/8/2026, 12:34:05 AM",
   whatever the browser language.
2. An account with one live session reads "1 device", none "0 devices", two "2 devices".
3. Add a library on a 1440 px window: the Folder, Path, Name and Kind labels sit on one
   line, the boxes have the same height, and "Add" follows the Kind box; "Create an
   invitation link" sits right after its Role select, not at the far right.
4. Revoke reset link is disabled (tooltip "No pending reset link") for an account without
   a pending link; issuing a reset link enables it; revoking shows "Reset link of <name>
   revoked." and disables it again; a role change also disables it.
5. Two owner tabs: revoke in one, then in the other (stale list) → "No pending reset link
   for <name> any more: the list was refreshed." and the button turns disabled.

## Duplicate title checks (#176)

1. Put the same film in two libraries (e.g. Films and Animation), scan both: every row,
   the type grid and search show one card; its dialog reads "In: Films · Animation" and
   offers a Copy select.
2. Pick Animation, play a minute, close: the card keeps the keyboard focus, its progress
   follows the Animation copy, Continue watching shows the title once, and reopening the
   dialog starts on Animation.
3. Mark the other copy watched from the Copy select: a mark counts as a save, so that copy
   becomes the current one, the card shows ✓ and reopening starts on it.
4. Two parts of one film (`Part 1`, `Part 2`) and the same title with two different years
   stay two cards; a series present in two libraries still shows twice (spec R2).
5. Discover › a title held twice › "Play in my library": the dialog opens on the title's
   current copy.
6. Two versions in one library (`Heat (1995) - 1080p.mkv`, `- 2160p.mkv`): one card, the
   Copy select reads "Films — <path>" for each.
7. Pick French audio on one copy, switch copy: the Audio select is back on the first track.

## Discover list freshness checks (#257, ADR-0027)

1. Restart the app container, wait 10 s, open Discover: the four rows fill without a
   "Loading…" lasting more than a second; the log has no `/discover` `http.request` above
   1 s.
2. Leave Discover for more than 15 minutes, open it again: the rows show at once (the
   previous lists); the `/discover` `http.request` lines are under 100 ms and the log has
   no `discover.list.refresh_failed`.
3. Start with TMDB unreachable (`NODE_USE_ENV_PROXY=1 HTTPS_PROXY=http://127.0.0.1:9`):
   one `discover.list.warm_failed` per list (with `list` and `kind`), the app starts,
   Discover shows "TMDB could not be reached".

A stale list kept while its refresh fails needs TMDB to go away on a running server, which
the proxy trick cannot do: the route tests cover it (`routes.test.ts`, ADR-0027).

## Confined FFmpeg input checks (#118, ADR-0028)

1. Next to a real `ok.mkv`, put a text file `trap.mkv` holding `ffconcat version 1.0` and
   `file 'ok.mkv'` (relative), then scan: the log has `library.scan.skipped` with
   `reason: probe_failed` for `trap.mkv` and it is not in the catalog (before #118 it was
   added, probed as `concat`).
2. No-regression: a DASH manifest (`<MPD …>` whose `BaseURL` points at a host you watch)
   named `trap2.mkv` is skipped the same way and the watched host gets no request.
3. Play one real file of each kept container (mkv, webm, mp4, m4v, mov, avi), one direct
   play and one HLS transcode with a resume and a subtitle track: all work as before.
4. Opt-in automated check: `FFMPEG_IT=1 pnpm --filter server exec vitest run src/ffmpeg-input`.

## Replay of #165–#169 and #172–#177 on the Pi (2026-11-10)

Source: [pass of 2026-11-10](../architecture/qa/2026-11-10-full-pass-pi.md).

| Checks | Result |
|---|---|
| #165 search announcements 1, 2, 7 | 2026-11-10 · 11b2edd · Pi · OK (DOM only; screen reader not run) |
| #166 Discover live search 1, 2, 5, 6 | 2026-11-10 · 11b2edd · Pi · OK |
| #167 placeholder contrast 1 | 2026-11-10 · 11b2edd · Pi · OK |
| #168 identity autofill 3 | 2026-11-10 · 11b2edd · Pi · OK |
| #169 back navigation 1, 2, 4 | 2026-11-10 · 11b2edd · Pi · OK |
| #172 title dialog actions 1, 2, 5, 6 | 2026-11-10 · 11b2edd · Pi · OK |
| #173 profile picker name 1, 3 | 2026-11-10 · 11b2edd · Pi · OK |
| #174 device label 1 | 2026-11-10 · 11b2edd · Pi · OK |
| #175 admin polish 1, 2, 4 (disabled state only) | 2026-11-10 · 11b2edd · Pi · OK (3, 5 not run; issue / revoke not run on the live instance) |
| #176 duplicate titles 1 | 2026-11-10 · 11b2edd · Pi · OK (2–7 not run: no matching data) |
| #177 not-found 5 | 2026-11-10 · 11b2edd · Pi · KO #256 |

## Replay on local staging (2026-11-11)

Source: [full pass of 2026-11-11](../architecture/qa/2026-11-11-full-pass-staging.md), production image of `1088e1a` on the local staging tier. TMDB key was a placeholder, so TMDB-dependent checks are not run.

| Checks | Result |
|---|---|
| #164 account menu 1–7 | 2026-11-11 · 1088e1a · local staging · OK |
| #165 search announcements 1–4, 7 | 2026-11-11 · 1088e1a · local staging · OK (5, 6 screen reader not run) |
| #166 Discover live search 2, 5, 6 | 2026-11-11 · 1088e1a · local staging · OK (1, 3, 4, 7–10 BLOCKED: no TMDB) |
| #167 placeholder contrast 1 | 2026-11-11 · 1088e1a · local staging · OK (ratio 6.52) |
| #168 identity autofill 3 | 2026-11-11 · 1088e1a · local staging · OK (1, 2, 4 not run) |
| #169 back navigation 1–4, 7 | 2026-11-11 · 1088e1a · local staging · OK |
| #172 title dialog actions 1, 2, 5, 6 | 2026-11-11 · 1088e1a · local staging · OK (3, 4, 7 not run) |
| #173 profile picker name 1, 3 | 2026-11-11 · 1088e1a · local staging · OK |
| #174 device label 1–4 | 2026-11-11 · 1088e1a · local staging · OK (Firefox, WebKit, curl user agents) |
| #175 admin polish 1, 4, 5 | 2026-11-11 · 1088e1a · local staging · OK (2, 3 not run) |
| #176 duplicate titles 1, 2 (3–7 per screenshots) | 2026-11-11 · 1088e1a · local staging · OK |
| #177 not-found 1–5 | 2026-11-11 · 1088e1a · local staging · OK (`make check-not-found`, 26 / 26) |
| #118 confined FFmpeg input 1–4 | 2026-11-11 · 1088e1a · local staging · OK (avi, mov HLS; m4v, webm direct; seek and resume; avi seeks only within the transcoded part, ADR-0006) |
| #184 where to watch | 2026-11-11 · BLOCKED (no TMDB key) |
| #257 discover list freshness | 2026-11-11 · BLOCKED (no TMDB key) |
| #277 wishlist notifications 5, 9 | 2026-11-11 · 1088e1a · local staging · 5 OK, 9 KO #295 (fix verified in component tests, Pi staging retest pending); 1–4, 6–8 BLOCKED (no TMDB) |
| #278 personal title link API 3–6 | 2026-11-11 · 1088e1a · local staging · OK (UI 1, 2, 7 BLOCKED: no TMDB) |
| #170 first poster aligned with the title | 2026-11-11 · 1088e1a · local staging · KO #170 (still reproduces, screenshot added) |
| #171 account trigger | 2026-11-11 · 1088e1a · local staging · KO #171 (still reproduces, screenshot added) |
| Rate limits #72 (300 / min API, 3000 / min media) | 2026-11-11 · 1088e1a · local staging · OK (429 then recovery after the window, buckets independent) |
| Lighthouse, sign-in page | 2026-11-11 · 1088e1a · local staging · OK (100 / 100 / 100 / SEO 90, #299) |
| Username format hint on the invitation form | 2026-11-11 · 1088e1a · local staging · KO #298 |
| Responsive 320 px | 2026-11-11 · 1088e1a · local staging · KO #296 (329 px scroll width). 2026-11-20 · product build e02ee78 · local Chromium · OK for the catalog, title dialog, administration and static 404 page. [Browser regression](../../apps/web/e2e/catalog.smoke.spec.ts). Pi staging retest pending. |
| axe-core catalog | 2026-11-11 · 1088e1a · local staging · KO #297 (`landmark-unique`) |
| Profile name control characters | 2026-11-11 · 1088e1a · local staging · KO #293 |
| Mark watched with the backend down | 2026-11-11 · 1088e1a · local staging · KO #294 |

## Replay with a real TMDB key on local staging (2026-11-12)

Source: [TMDB pass of 2026-11-12](../architecture/qa/2026-11-12-tmdb-pass-staging.md), production image of `8c1ea1f` on the local staging tier, valid TMDB key (temporary `.env.staging` lines removed afterwards). Replays the BLOCKED rows of the section above; the rows marked — stay to replay.

| Checks | Result |
|---|---|
| #166 Discover live search 1, 3, 4, 7, 8, 10 | 2026-11-12 · 8c1ea1f · local staging · OK · [shot](../architecture/qa/2026-11-12-tmdb-pass-staging/03-live-search-dune.jpg), [cut network](../architecture/qa/2026-11-12-tmdb-pass-staging/04-search-network-cut.jpg) (9 screen reader not run) |
| #257 Discover list freshness | 2026-11-12 · 8c1ea1f · local staging · OK · [shot](../architecture/qa/2026-11-12-tmdb-pass-staging/02-discover-rows.jpg) |
| #184 where to watch 1, 4, 5, 6 | 2026-11-12 · 8c1ea1f · local staging · OK · [offers](../architecture/qa/2026-11-12-tmdb-pass-staging/06-where-to-watch-offers.jpg), [none](../architecture/qa/2026-11-12-tmdb-pass-staging/05-where-to-watch-no-offer.jpg), [load error](../architecture/qa/2026-11-12-tmdb-pass-staging/13-offers-could-not-be-loaded.jpg) |
| #184 check 2 (offer link: new tab, `window.opener` null, no `Referer`) | 2026-11-12 · — (offer links not opened: third party) |
| #277 wishlist notifications 1–4, 6 (interval `0` half), 7 | 2026-11-12 · 8c1ea1f · local staging · OK · [bell](../architecture/qa/2026-11-12-tmdb-pass-staging/09-bell-badge.jpg), [library line](../architecture/qa/2026-11-12-tmdb-pass-staging/10-bell-library-line.jpg), [provider line](../architecture/qa/2026-11-12-tmdb-pass-staging/19-bell-provider-line.jpg); Discover shows "TMDB could not be reached." for a missing key, KO #304 (wording) |
| #277 case 6, no-key half (no TMDB call, no library notification) | 2026-11-12 · — (worker not observed with the key unset) |
| #277 case 8 (database without migration 0009) | 2026-11-12 · — (no pre-0009 database available) |
| #278 title link UI 1 (form, save, link shown), 2 | 2026-11-12 · 8c1ea1f · local staging · OK · [form](../architecture/qa/2026-11-12-tmdb-pass-staging/14-link-form.jpg), [refused](../architecture/qa/2026-11-12-tmdb-pass-staging/15-link-refused.jpg), [saved](../architecture/qa/2026-11-12-tmdb-pass-staging/16-link-saved.jpg), [viewer](../architecture/qa/2026-11-12-tmdb-pass-staging/18-viewer-link-no-edit.jpg) |
| #278 title link UI 1 (open: new tab, `window.opener` null, no `Referer`) | 2026-11-12 · — (saved link not opened: third party) |
| #278 title link UI 7 (focus, attributes) | 2026-11-12 · 8c1ea1f · local staging · KO #303 · [shot](../architecture/qa/2026-11-12-tmdb-pass-staging/17-link-edit-remove.jpg) |
| #172 case 3 (Cast line) | 2026-11-12 · 8c1ea1f · local staging · OK · [shot](../architecture/qa/2026-11-12-tmdb-pass-staging/20-series-dialog-cast.jpg) |
| Metadata coverage (OBS-01) | 2026-11-12 · 8c1ea1f · local staging · KO #258 (root cause: TMDB year 2024 vs file 2021, `[tmdbid-891761]` recovers it), KO #259 (overview null), KO #302 (`Show/Season.01/` layout unparsed) |
| Discover with TMDB unreachable | 2026-11-12 · 8c1ea1f · local staging · OK · [shot](../architecture/qa/2026-11-12-tmdb-pass-staging/21-discover-tmdb-down.jpg) |

## Deploy parity and data checks (added 2026-11-10)

Replay on every Pi deploy:

1. `sh scripts/not-found-check.sh https://popcorntv.bb-homelab.local`: every line `ok` (the
   bb-homelab Caddyfile is copied by hand and can drift, #256).
2. Restart the app container, load the home page at once: catalog shown with LCP ≤ 2.5 s (PERF-01); note
   the slowest `/api` call (#257).
3. Per library: unmatched titles and matched titles without a synopsis are counted and each
   one explained (#258, #259).
4. Check that the audio select and native captions menu show `Français` for `fre` or `fra`
   (#260). Check the raw fallback for `und` or an unrecognized code and the numbered label
   when no code is present. In DevTools, confirm that choosing a different audio track
   sends its numeric `audioIndex` when playback starts.
5. Profile avatars are told apart at a glance (#261).

## Where to watch checks (#184, ADR-0029)

1. Open a recent popular film in Discover: **Where to watch (France)** lists offers grouped
   Subscription / Free / With ads / Rent / Buy with logos and "Data: JustWatch via TMDB".
2. Click an offer: the TMDB watch page of the title opens in a new tab; `window.opener` is
   null there (noopener) and no `Referer` reaches it.
3. Open a library film with a TMDB match: the same block shows; an episode shows none.
4. A title with no French offer (an obscure one): "No legal offer in France for now".
5. TMDB unreachable on a title never opened: "Offers could not be loaded", the sheet works.
6. `GET /discover/logo/abc.png` for a path never handed out → 404 `artwork_not_found`.
7. DevTools Network: no request to any provider domain until the click; no media stream.

## Wishlist notification checks (#277, ADR-0030)

1. On a title sheet with a Subscription offer, **My providers** shows one toggle per
   subscription / free / ads provider (none for Rent / Buy); pressing Netflix persists across a
   reload and per profile (another profile sees it unpressed).
2. Add a title on Netflix to My list, mark Netflix mine: no notification after a check (the
   first look is a baseline, R5).
3. Add a title to My list, then drop its file in a library and scan; after the next check
   (`WISHLIST_CHECK_INTERVAL_MIN=1` on staging) the bell shows **1**; opening it lists
   "*Title* is now in your library" and the count clears; a further check adds nothing.
4. Click a line: the Discover tab opens the title sheet; Play in my library works from it.
5. A profile of another account never sees these lines (`GET /profiles/<theirs>/notifications`
   → 404 `profile_not_found`).
6. `WISHLIST_CHECK_INTERVAL_MIN=0`: no `wishlist.check.done` line in the log; `TMDB_API_KEY`
   unset: no TMDB call, and only titles enriched earlier can match (a new file has no
   `tmdb_id`), so no new library notification.
7. Server log: one `wishlist.check.done` per run; one `notification.created` per line; a TMDB
   outage logs `wishlist.check.title_failed` and the next run catches up.
8. Upgrade an instance whose wishlist already holds titles on disk: no notification for them
   (migration 0009 baseline).
9. Keyboard and screen reader: the bell is reachable by Tab, announced "Notifications, N unread",
   and `aria-expanded` follows the panel. With focus inside the open panel, press Escape and
   confirm that the panel closes and focus returns to the bell. Reopen it, tab to a control
   outside the panel, and press Escape. Confirm that the outside control keeps focus.
   Reopen it and press a focusable control outside the panel to verify pointer dismissal.
   With an open modal above the panel, verify that the first Escape closes only the modal.

## Personal title link checks (#278, ADR-0031)

1. As the owner, on a Discover title sheet choose **+ Add my link**, paste
   `https://example.org/watch`, Save: **Open my link** appears; it opens a new tab with
   `window.opener` null and no `Referer`.
2. The same title in the library detail dialog (film or series with a TMDB match) shows the
   same link; an episode or an unmatched file shows none.
3. Signed in as a viewer: the link shows, no **Edit link**; `PUT /api/title-links/movie/<id>`
   from the console → 403 `forbidden`.
4. Save `javascript:alert(1)`, `data:text/html,x`, `https://u:p@example.org/`: refused with
   "Enter an http(s) link."; the same bodies sent by `curl` → 400 `invalid_request`.
5. **Edit link** → **Remove**: the button disappears for every viewer.
6. The server log and the container egress (`ss -tnp`) show no connection to the link's
   host; the log has `title_link.set` / `title_link.removed` without the URL.
7. Keyboard: the button, the field and Save / Remove / Cancel are reachable by Tab; the error
   is announced (`role="alert"`).

## Progressive recovery experiments (#308, 2026-11-12)

Sources: [backend/VPN](../architecture/qa/2026-11-12-issue-308-backend-vpn.md),
[controlled-writer player](../architecture/qa/2026-11-12-issue-308-player.md),
[combined backend/player](../architecture/qa/2026-11-12-issue-308-combined.md).
Tier: **local**, isolated synthetic content; built web bundle and real application routes via a
loopback experiment transport. This is neither a Pi deployment nor the full staging release pass.
Code baseline for the combined replay: `3433352`; final replay/review results are recorded
in the linked combined report. Status is scoped to the exact observation, not the whole design case.

| Case | Required observation | Result / remaining scope |
|---|---|---|
| E308-01 / T-13 | Contiguous cache bytes independently match the reference; short reads, corruption and regression refuse advancement | 2026-11-12 · 3433352 · local unit · OK; actual qBittorrent bytes also checked in extended replay |
| E308-02 / T-18 | Player opens actual backend target read-only and does not copy/truncate it; paused setup preserves inode/size/mtime | 2026-11-12 · 3433352 · local combined experiment · OK in extended replay (31 tests passed) |
| E308-03 / T-24 | Caption input is an immutable snapshot of verified target bytes, not the complete control; real API VTT equals the complete-reference oracle | 2026-11-12 · 3433352 · local combined experiment · OK for one complete early cue only |
| E308-04 / T-24 | Derived subtitle cache is cleared; browser parses the real track before segment release and cue is active at the first frame | 2026-11-12 · 3433352 · local Chromium experiment · OK in extended replay; no general embedded-track readiness claim |
| E308-05 / T-18 | Independent disk evidence proves incomplete cache at first frame; recovery and playback advance, video reaches normal end | 2026-11-12 · 3433352 · local real backend + Chromium · OK in extended replay (31 tests passed) |
| E308-06 / T-19 | Close during real recovery gets DELETE 204 with no browser/transport failure; readers/processes close | 2026-11-12 · 3433352 · local real backend + Chromium · OK (DELETE 204, incomplete cache, clean shutdown) |
| E308-07 | Rejected backend resume never opens the caption barrier or reports a frame, and resources are cleaned | 2026-11-12 · 3433352 · local negative browser experiment · OK (no barrier release/frame event, cleanup completed) |
| E308-08 / T-NFR-7 | Missing caption readiness times out closed; abort wakes blocked segment requests before server shutdown | 2026-11-12 · 3433352 · local unit · OK for gate timeout/abort; rejected-resume shutdown also passed in extended replay |
| E308-09 / T-NFR-7 | EPIPE and failed coverage abort readers promptly; one failed close does not skip subsequent cleanup | 2026-11-12 · 3433352 · local unit · OK |
| E308-10 / T-NFR-7 | Consumer cleanup failure plus backend FD failure preserves original error and unsafe-cleanup marker | 2026-11-12 · 3433352 · local unit · OK; actual FD-close failure not injected into Docker run |
| E308-11 | Missing/malformed consumer evidence cannot set browser/HLS verification flags | 2026-11-12 · 3433352 · local unit · OK |
| E308-12 | Missing/wrong cue or HTTP 200 with incomplete VTT cannot declare ready | PARTIAL (wrong/absent active cue tested in units; whole-VTT equality asserted; negative extractor/API replay still required) |
| E308-13 | Arbitrary-film VO/VF/French-subtitle readiness, default-audio progressive direct play and progressive resume/seek | — (not implemented/validated; current proof is the synthetic French HLS path) |
| E308-14 | NordVPN connection, controlled stop blocks IPv4/direct DNS, recovery; IPv6 disabled | 2026-11-12 · 0d6fab3 · local VPN namespace experiment · OK; separate from internal-peer combined run; crash/packet loss/Pi not validated |
| E308-15 | Wishlist automatic acquisition, daily reconciliation, per-episode bell notices and child-account enforcement | — (planned implementation bricks; no positive product QA claim) |
| E308-16 | Progressive Back/reload, screen-reader controls, mobile/responsive and other browser engines | — (not replayed in these recovery experiments; existing product QA rows remain unchanged) |

Overall #308 status remains **PARTIAL**. Full-file fallback is required if complete mandatory
caption readiness cannot be established. Do not publish a ready notification from a partial
experimental result, and do not interpret existing skipped application tests as executed QA.


### Recovery and generation follow-up — 2026-11-13

Evidence: [measured report](../architecture/qa/2026-11-13-issue-308-recovery.md), code `e7174ab`.
The original dated rows remain historical observations; these rows add limited experiments.

| Case | Verification | Evidence and limits |
|---|---|---|
| E308-17 / T-13 | Real slow transfer waits for complete verified file before decode | OK: 65,873 ms completion, 65,932 ms first frame; explicit experiment gate, not product adaptive policy |
| E308-18 / T-23 | Controlled stop and graceful client restart before completion restores coherent bytes | OK: 327,680 observed bytes before stop, 606,208 restored; reference-matching decode after resume; no crash or product state-machine claim |
| E308-19 / T-18 / T-24 | Active descriptor survives rename while stale new open rejects replacement | OK for immutable POSIX synthetic inode; original decode matches, renamed identity revalidated; actual arr import/in-place mutation not tested |
| E308-20 / T-NFR-7 | Close failures and concurrent decoder/mutation failures preserve unsafe cleanup and attempt later closes | OK: mocked FS close boundary plus real directories, negative mutation experiment; six latest generation tests pass |
| E308-21 / T-NFR-7 | Bounded run/command budgets and sanitized resource snapshots | OK for helper boundaries and point samples of two private clients; no Pi or whole-application peak/capacity claim |


### Hash-reader decision follow-up — 2026-11-13

Evidence: [proposed conclusion](../architecture/qa/2026-11-13-issue-308-conclusion.md) and
[ADR-0034](../architecture/decisions/0034-verify-pieces-before-progressive-playback.md).

| Case | Verification | Evidence and limits |
|---|---|---|
| E308-22 / T-13 / T-NFR-9 | Authenticated API piece metadata feeds a bounded manifest; exact read buffers pass protocol hashes before standalone decode | OK: 96 pieces / 1,572,516 bytes, first frame incomplete; reader has no full-reference argument, but poll/browser still use the fixture oracle |
| E308-23 / T-NFR-7 | Malformed/sparse/oversized/mutable metadata, wrong indices/states and short/corrupt/failed reads cannot expose unchecked bytes | OK: two new boundary tests with real hashing and doubled filesystem reads; no production cache admission/lease claim |
| E308-24 | First-frame chronology includes the private peer request after metadata admission | OK: named backend_peer_request origin; 19,343 ms first frame / 29,236 ms completion in latest standalone replay; not a UI startup latency benchmark |


### Refreshed local application validation — 2026-11-13

[Execution evidence](../architecture/qa/2026-11-13-issue-308-final-local-ci.md), checked `08156c1`.

| Case | Verification | Result and limits |
|---|---|---|
| E308-25 | Existing application suites with real FFmpeg integration enabled | 1,363 passed, zero skipped; shared/server/web line coverage 100%/98.63%/98.96%; supersedes the earlier seven opt-in skips for this head |
| E308-26 | Production web bundle catalog/detail/back/reload smoke | Two Chromium journeys passed; API network responses stubbed, no whole deployed-system or progressive-product claim |
| E308-27 | Fresh local Sonar, typecheck, build, offline full-history secret scan | Passed; Sonar apps/packages only, Gitleaks 250 commits clean; no signed merge/release attestation or Pi QA claimed |


### Accepted research decision and source diversity — 2026-11-13

The owner accepted A and ADR-0034's weights/contract, requiring future source diversity. Earlier
proposed-status records remain historical. REQ-28/T-28 covers multi-indexer discovery in #310;
REQ-29/T-29 covers client-independent identities and the deferred second backend #325. These are
planned runtime cases; no second client, automatic failover or source independence is claimed
as implemented. Final publication/merge checks still govern #308 closure.


### Happy, sad and boundary audit — 2026-11-13

The [case table](../architecture/qa/cases/adaptive-wishlist.md) maps TC-01–16 to source requirements,
qualitative risks, cheapest test levels and actual test names. It distinguishes implemented research
behavior from future source/client and household runtime cases.

| Case | Verification | Evidence and limits |
|---|---|---|
| E308-28 | Valid minimum/exact maximum piece/count admission; one-byte and exact-multiple final reads | Two new unit tests; existing invalid-side checks retained; no real download needed |
| E308-29 | New tests detect their intended off-by-one defects | Four seeded boundary/partition defects in temporary copies are detected; baseline passes; no whole-module mutation score |
| E308-30 | Invalid admission/index/state does not touch the cache; later source mutation does not change returned verified bytes | Read counter and returned-buffer snapshot assertions; corruption, short read, missing state and read error remain covered |


### Late completion-observer sad path — 2026-11-13

| Case | Verification | Evidence and limits |
|---|---|---|
| E308-31 / TC-17 | A failed final resource observation cannot become success merely because byte coverage is complete | Real private-driver regression, injected only at the measurement boundary; pre-fix temporary copy returns false success and fails the rejection assertion; latest green replay recorded in review-local |
| E308-32 | Failed poll diagnostics identify the safe operation phase and complete-prefix state | Assert completion-resources and complete=true; no raw command, credentials or upstream output logged |

### Durable automatic wishlist requests — #309

[Contract](../architecture/specs/adaptive-wishlist-requests.md),
[case mapping](../architecture/qa/cases/adaptive-wishlist-requests.md),
[review scope](../architecture/qa/2026-11-13-issue-309-implementation.md).
Final checked SHA and measured gate results are in [review-local](../architecture/review-local.md).

| Case | Verification | Evidence and limits |
|---|---|---|
| E309-01 / TC-01–04 | Atomic owned wishlist/interest writes, duplicate HTTP additions and rollback | Real SQLite + authenticated route injection; final consolidated gate pending |
| E309-02 / TC-05–10/18 | Namespace boundaries, private subscription lifetimes, account deletion, migration and restart | Movie/TV collision, season zero, invalid boundaries, two-user backfill and disk reopen |
| E309-03 / TC-11–15/20/21 | One unresolved attempt, fresh tri-state resolution, stale token refusal and guarded retirement | Real DB uniqueness/CAS; retirement invalidates evidence atomically, injected failure rolls back |
| E309-04 / TC-17 | Sanitized errors and categorical transition logs | Persistence failure returns 500 without SQL/title parameters; upstream reference absent from logs |
| E309-05 / TC-16/19 | Actual local-playability resolution and external dispatcher/provider finality | Partial: repository guards covered; adapters and real-service proofs remain #310/#311 |
| E309-06 | Local quality/security/browser gate on a clean recorded head | Results pending final run; no deployment, child-policy or real-acquisition acceptance claimed |

### Legacy Sonar maintainability — #331

| Case | Verification | Evidence and limits |
|---|---|---|
| E331-01 | Last-element and parent-folder lookups preserve empty/shallow-path behavior | Existing movie/episode cases plus empty and separator-only path cases; no filesystem IO in parser |
| E331-02 | Supported a–d multi-part letters retain their numeric meaning | Added a/D boundaries and rejected e case; existing numeric and b cases retained |
| E331-03 | Synchronous library listing preserves HTTP responses | Existing authenticated API tests cover populated and empty arrays; installed Fastify auto-sends synchronous return values |
| E331-04 | Seven specified old Sonar findings disappear without suppressing rules | Final source SHA, full CI and issue inventory are recorded in review-local after execution; regex performance finding stays #330 |

### Parser suffix complexity — #330

[Case design](../architecture/qa/cases/330-parser-separator-scan.md) and
[preservation/measurement protocol](../architecture/qa/2026-11-13-issue-330-parser-complexity.md).
Final measured results and checked SHA follow in review-local.

| Case | Verification | Evidence and limits |
|---|---|---|
| E330-01 / TC-01–06 | Literal expected cleanup, Unicode membership, raw fallback and metadata facts | 38 added unit cases; no domain mocks, IO or timing threshold |
| E330-02 / TC-07 | Actual frozen baseline/current complete parser outputs agree | Deterministic exhaustive short corpus plus explicit metadata/Unicode fixtures; final execution pending |
| E330-03 / TC-08 | Matching/nonmatching suffix scaling measured separately from unit assertions | Bounded real-parser benchmark, five medians, observable checksum and source hashes; oversized inputs do not prove production exploitability |
| E330-04 | Final local gate and resolution of S8786 | Exact checked SHA/results recorded after execution; no suppression or artificial filename limit |

### Signed local gate — #329

[Case design](../architecture/qa/cases/329-signed-local-gate.md),
[accepted protocol](../architecture/specs/local-gate-protocol.md) and
[operating instructions](../architecture/specs/local-gate-operation.md).
These are local infrastructure results, not deployed-product or real-acquisition QA.

| Case | Verification | Evidence and limits |
|---|---|---|
| E329-01 / TC-01–05,15 | Actual Git notes and SSH trust, canonical host/repository/SHA, revocation | Real temporary keys/repos; only GitHub transport substituted |
| E329-02 / TC-06–10,14 | Failed/unconfirmed publication, exact retry bound, preserved unrelated notes and gate/merge lock | Real subprocesses/OS locks; five-attempt boundary and SHA-pinned merge rejection |
| E329-03 / TC-11,13 | Real staged-secret redaction, hooks, frozen-lock mismatch and pinned runtime | Disposable fixtures; no real personal secret or network dependency installation |
| E329-04 / TC-12 | Bounded full application suite with real FFmpeg, no exclusive/skipped/todo tests | Explicit shared/server/web package inventory; fresh JSON reports, existing timeouts unchanged |
| E329-05 | Required Python and browser tests cannot succeed through incomplete execution | Real Python/Vitest boundary fixtures plus checked Playwright reports; browser API remains stubbed |
| E329-06 | Real signed gate on the final clean pushed head | 2026-11-14 · e7e555e · local · OK: 22 checks exit zero, real SSH note and success status separately verified; PR #340 merged at 6a3c4ac |
| E335-01 | OSV findings removed without exclusions; tooling compatibility preserved | Two parent-qualified overrides, frozen install, real disposable Drizzle generation; no real DB migration |
| E339-01 | Subtitle concurrency test remains correct when filesystem admission reverses request order | Real IO with an explicit reversed-boundary fixture; nine targeted tests pass, no production change |
| E339-02 | Regression detects the old fixture deadlock and broken admission limit | Disposable mutations reproduce the 5-second timeout and exact two-versus-one invocation failure; not full-suite green evidence |

The [#329 validation chronology](../architecture/qa/2026-11-14-issue-329-local-gate.md)
preserves the failed first gate separately from pre-push successes and corrected-head results.


## Local discovery infrastructure — 2026-11-15

These rows record targeted infrastructure acceptance, not a new deployed-product
QA pass. Source snapshots are `d0cfa62` and the first-listen correction `bedfe9f`.
See [the dated cases](../architecture/qa/cases/327-local-discovery.md) for exact
execution boundaries and historical failed evidence. Global CI is deferred to
#315 before deployment; no signed gate or Pi promotion is claimed.

| Case | Targeted evidence | Remaining boundary |
|---|---|---|
| E327-01 | Local empty Prowlarr/Radarr startup, authenticated API and UI, persistence across restart | Real external indexers deliberately absent |
| E327-02 | Effective UID/caps/CPU/memory/PIDs, tmpfs, read-only root and log rotation for three services | ARM64/Pi budgets not validated |
| E327-03 | TCP/DNS denied with ingress present, same-image positive controls before/after and real canary counters | No VPN retrieval proof in this brick |
| E327-04 | Two synthetic sources respond; one 503 failure is contacted while the other supplies a fresh result; payload URLs 410 | Future #310 scheduling/backoff and real-source configuration |
| E345-01 | Actual loopback bindings and authenticated requests through fixed Caddy; apps attached only to internal network | Central Pi Caddy integration remains separate |
| E345-02 | Component cases reject null/wide/duplicate/wrong bindings and foreign networks; effective rollback verified | Global exact-head validation pending |
| E346-01 | Forms enabled before first listen; anonymous initialization denied before user provisioning and after rejected setup | Adversarial verification closed at 16327d2; global validation pending |
| E346-02 | Generated operator keys replaced; new keys valid, old keys refused; private state retained | No assertion of prior third-party access |
| E346-03 | Fixture HTML/XML injection scan corrected; targeted Semgrep zero findings | Last complete L1 was red before this fix; global rerun pending |

Accessibility, responsive layout and browser navigation are not applicable to
these infrastructure-only rows; existing product UI QA rows remain historical.

The final targeted Python run adds the leaky-backend stop regression: **93 passed,
91.08% combined coverage**. The full global CI/Sonar/production workflow remains
explicitly deferred; the previous complete L1 failure is not retroactively green.

The final XML-refusal case passed separately in 0.25 seconds. Independent
adversarial verification of `16327d2` reports Must 0 / Should 0; no new aggregate
94-case execution, global gate or deployment is inferred from that review.

## Local VPN retrieval infrastructure — #328, 2026-11-26

These rows record component and historical infrastructure acceptance, not a deployed-product
QA pass. See [the QA record](../architecture/qa/2026-11-26-issue-328-local-retrieval.md) and
[the designed cases](../architecture/qa/cases/328-nordvpn-retrieval.md). Every run with the
real VPN file or tunnel is owner-run.

| Case | Evidence | Remaining boundary |
|---|---|---|
| E328-01 | Component suite: 347 passed, 93.13 % coverage (controller, configuration, storage, fault executors) | Not a runtime proof |
| E328-02 | November runs: connected start, restart, namespace identity, zero host ports, anonymous API denied, no secret in logs | Not repeated on this head; owner-run |
| E328-03 | November runs: IPv4/DNS/IPv6 denied during gateway stop, abrupt exit (F01) and endpoint interruption (F02), positive controls before and after | Tunnel-only failure, outside packet observation |
| E328-04 | Hard quota: dedicated ext4/XFS mount `nodev,nosuid,noexec`, 100 GiB ceiling, 2 GiB reserve, `ENOSPC` fixture (F03, November) | Admission reservations arrive with #311 |
| E596-01 | Project quota: a new volume mounted with `prjquota` gets limits once, a write past the limit is refused, the same limits are read after a new mount; a volume without `prjquota` is refused | Real reading on the Pi is owner-run (#509) |
| E328-05 | Mount equal to, containing or inside `MEDIA_ROOT` refused (`storage_inside_media_root`); unset, empty or relative variable refused (`media_root_undeclared`), a mistyped or missing directory too (`media_root_not_a_directory`), by the provisioner too | Subtle: a host without a library must declare `MEDIA_ROOT=none`; stop never needs the variable |
| E328-06 | Image of 3–100 GiB accepted, 2 or 101 GiB refused; host needs the size plus 2 GiB free | Subtle: boundary at exactly the reserve |
| E328-07 | AMD64 and ARM64 pins selected by host architecture; other architecture or platform-mismatched image refused | ARM64 runtime not qualified |
| E328-08 | Manifest of another version, changed filesystem UUID or persisted `BT_backup` refused; no migration command | Subtle: an old installation needs new storage, never an in-place upgrade |
| E328-09 | Expired 90-day credential metadata refuses start and status; explicit stop still works | No in-place rotation yet (#453): a new installation on new storage |

Accessibility, responsive layout and browser navigation are not applicable to these
infrastructure-only rows.

## Film files on the Pi — #566, 2026-12-23

These rows come from local tests only. The runs on the Pi wait for the owner's qualification (#509).

| Case | Evidence | Remaining boundary |
|---|---|---|
| E566-01 | The real server transport and the engine create, measure and promote one same file | Docker, client and Pi are simulated |
| E566-02 | A lost answer, asked again, returns the same empty file | Not run on the Pi |
| E566-03 | Server restarted during a transfer: the client stays, the transfer can only be read and stopped. Limit: a restart during any command other than a read or a film creation stops the client, and a new session is needed | Not run on the Pi |
| E566-04 | Subtle: restart in the middle of a check. The engine looks once more, and stops the client if that fails too | The length of a check on the Pi is not measured |
| E566-05 | Subtle: server away until the rate grant expires during a transfer: the engine stops the client | A new session is needed (#564) |
| E566-06 | Deleting a film is refused on the Pi | Waits for the owner's decision |
| E566-07 | Subtle: the answer to a start is lost, then the server restarts: the transfer is stopped before anything else. Limit: if the restart falls during a command still running, the client is stopped instead | Not run on the Pi |
| E566-08 | Subtle: too little space for a new film after a restart: the server still takes the film back and stops it. Limit: when the volume falls below its reserve, the engine stops the client and a new session is needed | Not run on the Pi |

## Retrieval session — #564, 2026-12-23

These rows come from local tests only. Docker, systemd and root are simulated unless stated.
The runs on the Pi wait for the owner's qualification (#509).

| Case | Evidence | Remaining boundary |
|---|---|---|
| E564-01 | A start runs every step in order. A failure at any step after the marker spends the session, and the close then succeeds. Docker, systemd and mounts are doubles, and this test replaces the container removal | Real run on the Pi |
| E564-02 | A failure before the marker changes nothing, and the same generation starts afterwards | Real run on the Pi |
| E564-03 | Subtle: a close interrupted after each step is finished by the same command | Real run on the Pi |
| E564-04 | Two commands at once: one runs, the other changes nothing | Real lock files, one computer |
| E564-05 | Subtle: a queued start is cancelled, a running start ends on the revoked permit | Real disposable user units, not system units |
| E564-06 | Subtle: one or all containers pruned after a reboot: closing lists the ids, accepts them once confirmed, and a new session can start | Synthetic Docker answers, real run on the Pi |
| E564-07 | A session that holds an unknown file is not closed | Real files, one computer |
| E580-01 | A session that holds a film changes nothing until the owner names this exact film. It is then deleted, and a new session can be prepared | Real files, synthetic Docker answers, real run on the Pi |
| E580-02 | Subtle: a removal cut before or after each step is finished by the same command | Real files, one computer |
| E580-03 | Subtle: a replaced file or folder, a second film, an extra file, a link or a damaged journal is refused and nothing is deleted | Real files, one computer |
| E580-04 | Subtle: after a closed session that held a film, the server starts with the next session and keeps the record of any other client | Real database, synthetic configuration, real run on the Pi |
| E564-08 | Subtle: an owner record that already gives an observed id, or whose two parts disagree, is refused before anything changes | Real engine configuration decoder, synthetic values |
| E564-09 | Subtle: an engine that has bound its sockets but does not listen yet is not reported ready | Real kernel socket table, synthetic engine |
| E564-10 | Subtle: Ctrl-C, a lost connection or a killed command during a step: no other command gets the lock before the step has ended | Real processes and lock, no Docker, no `sudo` |
| E564-11 | A first start without the engine's folder, the download folder or the media option is refused before the session is spent | Synthetic root tree |

## Gateway administration routes — #613, 2026-12-24

| Case | What is checked | Limit |
| --- | --- | --- |
| E613-01 | Real gateway image, offline: only the version route answers, every other route refuses | AMD64 only, not run on the Pi (#509) |
| E613-02 | Subtle: without the role file the image accepts a tunnel command without a login, so the file is what protects | Same |
| E613-03 | Start and status refuse a missing, empty or wider role file, and an owned stop still works | None |
| E613-04 | Subtle: the session command refuses such a file before the session is spent, and again before the gateway starts | Docker is simulated |

## Prowlarr login before the start — #514, 2026-12-25

| Case | What is checked | Limit |
| --- | --- | --- |
| E514-01 | Real Prowlarr image, offline, with the documented file: it listens on `127.0.0.1` only, sends an anonymous visitor to the login page, answers 401 without the API key and 200 with the key of the file, lets nobody in without an account, and keeps the file at `0600` | By hand on 2026-12-25, AMD64 image `sha256:f6275e6c3e77`, not run on the Pi (#509) |
| E514-02 | Another login setting, another address, a missing, repeated, unreadable or malformed setting, or a container variable that replaces a setting is refused | Synthetic files and Docker answers |
| E514-03 | Subtle: the session command refuses before the session is spent, and again before Prowlarr starts; the second refusal stops all three containers | Docker is simulated |

## Prowlarr source set-up — #636, 2026-12-26

| Case | What is checked | Limit |
| --- | --- | --- |
| E636-01 | Real Prowlarr image, offline: the command creates the account, refuses a source that does not answer, then stores and tests it. A second run gives the same number | AMD64, synthetic source, gateway and systemd. Not run on the Pi (#509) |
| E636-02 | Subtle: a request left by Ctrl-C blocks the next run, but the health check of the image does not | Same |
| E636-03 | Subtle: an existing source whose test gives no clear answer is refused, even if it is in the list | Synthetic answers |
| E636-04 | A film, a running server, a stopped engine, another session, a published port or an unsafe login is refused before any request, and again at the end | Docker and systemd are simulated |
| E636-05 | No key and no password in an argument, an output or a log, also with quotes, accents, `&`, `%` and `+` | Real image for the Prowlarr logs, simulated for the arguments |
| E636-06 | Subtle: an account, a source or a server that appears while the owner types the password is refused, and nothing is replaced | Synthetic |
| E636-07 | Subtle: a slow read of the source list is tried again, within two minutes in all | Synthetic clock |
| E636-08 | To do by the owner: the real Internet Archive test through the VPN on the Pi, and the memory used | After #509 |
| E643-01 | The replacement shows the new engine and its helper, keeps the old one, and the installer accepts the next generation | Real files and real builder, temporary root |
| E643-02 | Subtle: a power cut before every rename, sync or deletion, and in the middle of the copy: the engine is whole or absent, and the same command or `restore` finishes | Simulated cut, one computer |
| E643-03 | An open session or a running session command refuses both operations, and no start can take the lock during the change | Real lock and markers |
| E643-04 | Subtle: a session planned with the old engine is refused by the new one, and accepted again once the old one is back | Real start check, synthetic records |
| E643-05 | Subtle: an engine that cannot be checked is deleted only when the owner says so, and bytecode left by root is not a damage | Simulated builder and disk failures |
| E643-06 | To do by the owner: one replacement and one return on the Pi, with real units and systemd | After the first installation (#509) |

## Client command history — #614, 2026-12-25

| Case | What is checked | Limit |
| --- | --- | --- |
| E614-01 | After 1,024 finished commands, a rate, a start and a stop still pass; the last 64 and the new one are kept | Synthetic client, not run on the Pi (#509) |
| E614-02 | Subtle: an uncertain command still blocks the next one, and a refused command removes nothing | Same |
| E614-03 | Subtle: when the new command cannot be recorded, no old one is lost and nothing is sent | A synthetic database error |
| E614-04 | Subtle: an old request whose record was removed is refused after 5 s and never runs again | By the wall clock: a clock set back could accept it, but the server never resends one |

## Gateway namespace — #583, 2026-12-23

| Case | Evidence | Remaining boundary |
|---|---|---|
| E583-01 | Real root gateway and uid 1000 client, both offline: the uid 1000 caller measures both | AMD64 only, not run on the Pi (#509) |
| E583-02 | A gateway in another namespace is refused at creation, at start and at each network check | The answer of the helper is simulated |
| E583-03 | Subtle: the gateway restarts during a check: its process, start time and namespace change, and the check is refused | The restart during a full check is simulated |

## Library without retrieval — #579, 2026-12-25

| Case | Evidence | Remaining boundary |
|---|---|---|
| E579-01 | Retrieval enabled, configuration missing or refused, or search access expired: the library is listed and a film plays; every demand, playback and source search answers 503 | Real files and database, no Docker |
| E579-02 | Same with a missing storage, no metadata, an expired control access, or an engine that hangs up; the log names the refused step | Real socket, synthetic engine |
| E579-03 | Subtle: after a refused start, no request reaches the engine or the source search, and no demand is recorded | Connections counted on a real socket |
| E579-04 | Subtle: the film sheet and the player say that retrieval is unavailable, show no progress, and stop asking the server. While a healthy engine is only busy with the film, they keep the progress, the button and the retries | Synthetic answers |
| E579-05 | On staging, engine running, put a past expiry in the server file only: the library plays, and the film sheet says that retrieval is unavailable. Restore the file afterwards | Owner only, on the Pi (#509) |
| E579-06 | On staging, after a closed session, start again without `PCTV_STAGE_RETRIEVAL`: the library plays | To check on the Pi (#509) |

## Player size — #615, 2026-12-24

| Case | Evidence | Remaining boundary |
|---|---|---|
| E615-01 | Subtle: in a window wider than 16:9, and on a phone in both directions, the whole video stays inside the window and the player does not scroll | Chromium only |
| E615-02 | On staging, on a wide window: pause, seek bar, volume and full screen are visible without scrolling | To check after the next staging update |

## Dotted show folders — #302, 2026-12-27

| Case | Evidence | Remaining boundary |
|---|---|---|
| E302-01 | Scan `The.Wire/Season.01/The.Wire.S01E01.mp4`: the series is "The Wire", season 1, episode 1 | Unit and scanner tests; TMDB match to check on staging |
| E302-02 | Subtle: a series already stored as "Season 01" moves to "The Wire" on the next scan, the episode keeps its progress, and "Season 01" disappears | Scanner test on a rebuilt row; to replay on staging |
| E302-03 | Subtle: the scan after that one reports nothing updated, also once TMDB has renamed the series | Scanner test |

## Playback bar — #645, 2026-12-27

| Case | Check | Evidence | Remaining boundary |
|---|---|---|---|
| E645-01 | A converted film shows its real length from the first picture | Real server and player, synthetic films: Chromium, Firefox, WebKit | Staging |
| E645-02 | Subtle: resume a converted and a copied film: the bar, the saved position and the subtitles all give the film's time | Real server and player, synthetic films: Chromium, Firefox, WebKit | Staging, a real film |
| E645-03 | Jump past the converted part, then before the resume point: the picture matches the bar | Real server and player, synthetic films: Chromium, Firefox, WebKit | Staging |
| E645-04 | Subtle: drag the bar back and forth quickly, then close: one session at most stays open, none after closing | Real server and player, synthetic films: Chromium, Firefox, WebKit; mouse drag in Chromium; `PlayerDialog.test.tsx` | Staging |
| E645-05 | Subtle: jump while paused stays paused; jump with the second audio track keeps it | Real server and player, synthetic films: Chromium, Firefox, WebKit for the pause; `PlayerDialog.test.tsx` for the audio track | Second audio track by ear |
| E645-06 | Film played while it arrives: real length, and a jump past the converted part gives the message and goes back | Real player on a stream still being converted: Chromium, Firefox, WebKit; `RetrievedPlayerDialog.test.tsx` | Simulated only until #509 |
| E645-07 | Subtle: copied film with irregular keyframes, resumed: playback goes on while the playlist grows | Real server and player, synthetic films: Chromium, Firefox, WebKit | Staging, a real film |
| E645-08 | Subtle: jump in full screen with subtitles on and a changed volume: all three are kept | Chromium: full screen, then subtitles and volume; Firefox: subtitles and volume | The *Preparing playback…* message is hidden in full screen |
| E645-09 | Subtle: resume, then close before the first picture; jump, then close before the picture: the saved position is unchanged | Real server and player, synthetic films: Chromium, Firefox, WebKit for the close during a jump; `PlayerDialog.test.tsx` | Staging |
| E645-10 | Subtle: jump while the old slot is still held (`202`, then `busy`): the film restarts without an error | `PlayerDialog.test.tsx` | Staging |
| E645-11 | Subtle: jump one second, then ten seconds before the converted part (WebKit too): playback starts at the point asked | One second: real server and player, synthetic films: Chromium, Firefox, WebKit. Ten seconds: prototype in the same engines | Staging |
| E645-12 | *Next episode* pressed while a jump starts: the next episode plays, one session open | `PlayerDialog.test.tsx` | Staging |
| E645-13 | On staging, time of a jump on the Pi, on a phone too | None yet | To check after the next staging update |
| E645-14 | Subtle: click far ahead on the bar of a playing film, close at once: the film resumes where it was, not at the click | Chromium, native bar; `PlayerDialog.test.tsx` | Staging, Firefox and Safari by hand |
| E645-15 | Subtle: arriving film that has caught up with what arrived, jump ahead: one return, then it goes on when more arrives | Chromium, Firefox, WebKit; `RetrievedPlayerDialog.test.tsx` | Simulated only until #509 |
| E645-16 | Subtle: copied film resumed exactly on a keyframe, then 5 and 8 s back: playback starts at the point asked, same session | Chromium, Firefox, WebKit; `hls-source.test.ts` | Staging, a real film |

## Playback and sheet defects — #646 to #651, 2026-12-27

"Real Chromium" is the built web player with simulated server answers and synthetic films.

| Case | Check | Evidence | Remaining boundary |
|---|---|---|---|
| E646-01 | Subtle: network cut, press **+ My list**, then **✓ In my list** on a listed title: a message, the label does not change, the retry works and clears the message | `DiscoverPage.test.tsx`; the addition in real Chromium | Staging |
| E647-01 | Series never started, in progress, finished: the top button plays the right episode; the episodes come before *Where to watch* | `DetailDialog.test.tsx`, `catalog.test.ts`; in progress at 390, 1280 and 1728 px in real Chromium | Staging, a real series |
| E647-02 | Subtle: a series with specials starts at season 1, and the specials come last | `catalog.test.ts` | Staging, a real series |
| E648-01 | The *Next episode* button stays off the native controls at 390, 844, 1280 and 1920 px wide | `catalog.smoke.spec.ts`, Chromium | Firefox and Safari by hand |
| E648-02 | Subtle: in full screen the button is hidden until the end; at the end the player leaves full screen and the button can be pressed | Real Chromium, driven by a script; `PlayerDialog.test.tsx` | By hand in the owner's Chrome; the iPhone's own player is not covered (#652) |
| E649-01 | Arriving film: the may-pause notice leaves after 5 s of steady playback; a real wait shows *Waiting for more video…*, which goes away on resume | Real Chromium, a playlist held open then closed; `RetrievedPlayerDialog.test.tsx` | Simulated only until #509 |
| E649-02 | Subtle: a wait or a pause restarts the 5 s; the closed playlist hides the notice at once | `RetrievedPlayerDialog.test.tsx`, `hls-source.test.ts` | Same |
| E650-01 | At 1728, 1280 and 390 px: the top of the hero image is visible and the account name is centred in its box | Real Chromium; `catalog.smoke.spec.ts` for the name | Staging, a real image |
| E651-01 | Closing a sheet, leaving the page or closing the tab sends one release; none when nothing was registered (not configured, forbidden, busy) | Real Chromium and a recording server, against two before; `movie-playback.test.ts` | Staging |
| E651-02 | Subtle: a first preparation still in flight when the sheet closes is released once; pressing Play then closing at once sends two, the second for the request in flight | Same | Staging |

## Defects of the staging QA pass — 2026-12-31

"Chromium" is the web player with simulated server answers.

| Case | Check | Evidence | Remaining boundary |
|---|---|---|---|
| E660-01 | Subtle: network cut, press a *My providers* button: a message, the button does not change, the retry works and clears the message | `WhereToWatch.test.tsx` | Staging |
| E294-01 | Subtle: network cut, press *Mark as watched*: a message, the mark and the resume offer stay, the retry clears the message | `DetailDialog.test.tsx`; the message in Chromium | Staging |
| E661-01 | Subtle: two tracks of the same language: the second one can be chosen and is the one played | `playback.test.ts`, `DetailDialog.test.tsx` | Staging, a real file |
| E157-01 | An undetermined language reads *Track N*, two identical labels carry their number, no Audio choice on a title that cannot play | `language.test.ts`, `DetailDialog.test.tsx` | Staging; the rest of #157 stays open |
| E662-01 | Subtle: a sheet is open, the wheel over the page behind moves nothing; the page is at the same place once closed; the content does not shift on a wide window, on a long page and on a short one | `catalog.smoke.spec.ts`; the width with visible scrollbars in Chromium | Under 40rem, a visible scrollbar gives its width back to the page while the sheet is open; Firefox and Safari by hand |
| E663-01 | A refused profile name shows its message under its own field, which is marked invalid; a server failure does not mark the name | `ManageProfiles.test.tsx` | Staging, a screen reader |
| E303-01 | Subtle: the focus goes to the link field on opening, back to the button after *Save*, *Remove* or *Cancel*, and stays in the field after an error | `TitleLink.test.tsx` | Staging |
| E379-01 | Buttons, chips, tabs and the search field are at least 44 px high | `catalog.smoke.spec.ts` for the library | Staging, on a phone |
| E382-01 | The title is under its poster, on two lines at most, and opens the sheet; a poster without artwork shows it once | `catalog.smoke.spec.ts`; at 390 and 1280 px in Chromium | Staging; the redesign may replace it |
| E605-01 | No retrieval service: one message, without a button, not even for the first second; a slow first answer shows the button after 1 s; it differs for an owner and a viewer | `MovieSourceStatus.test.tsx`, `MoviePlaybackControl.test.tsx` | Staging, both accounts |
| E297-01 | The two navigations of the library have their own names: *Catalog tabs* and *Catalog filters* | `catalog.smoke.spec.ts`; axe on the library, a title dialog, Administration and the 404 page: no violation | Staging, a screen reader |
| E299-01 | The application and the 404 page have a description | Lighthouse `meta-description` passes on both | Staging, Lighthouse |
| E611-01 | Static files carry the same `Cross-Origin-Resource-Policy` as the API, once per answer | Caddy with the staging file | The header, on staging after the next update |
| E664-01 | The answers no longer advertise HTTP/3 (`alt-svc`) | `caddy validate` on both staging files; no `alt-svc` from a local Caddy with the staging file | The header, on staging after the next update |
