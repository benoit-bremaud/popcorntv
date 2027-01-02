# Project log — PopCornTV

Chronological operational logbook (newest first). Complements `git log` with the human
context: merged PRs, decisions, tags, infra events. Not a release changelog — that is
`CHANGELOG.md`. Entries before 2026-10-24 #27 use the former name, Popcorno.

## 2027-01-02 — SQLite CVE-2026-159452 accepted until 2027-02-07

- Merged: PR #666 `f98376d`, gate attested on `e170fca`.
- The scan of the application image started to report it in Debian's `libsqlite3-0` and blocked the gate of #666 and #659.
  Debian 13 has no fix and marks it as minor.
- The overflow is in FTS5. The application does not load that library. Its own copy in `better-sqlite3` (3.53.4) is also
  older than the fixed 3.55.0, but the application creates no FTS5 table: #529 follows that copy.
- Owner decision (MCDA A in #666 425, B own PR 330, C wait 265): accept this CVE for `libsqlite3-0` only. Re-check with #116.
- The waiver file makes the gate rebuild the discovery images, and a scan ahead of it found CVE-2026-154739 and
  CVE-2026-154740 in Alpine's `sqlite-libs` of Radarr and Prowlarr. Alpine has the fix: both pin `3.54.1-r2`, no waiver.
- Radarr also moves to `krb5-libs` `1.22.5-r0`: Alpine no longer serves `1.22.4-r0`. The retrieval Prowlarr uses the same
  recipe under an unchanged tag: rebuild it before its next start.

## 2026-12-31 — Staging runs `278f185`, QA pass done

- The owner updated the Pi staging to `278f185` (`main`), which brings the new interface and the fixes #645 to #651 and #302.
- The QA pass confirmed #645, #646, #647, #650 and #302 on it. #649 and #651 need retrieval, which is off there; leaving
  full screen (#648) is left to the owner by hand.
- It found five new defects, filed as #660 to #664, and saw eight known ones again. The owner asked to fix them all.

## 2026-12-31 — #643 the installed engine can be replaced

- The installer refused any other engine, so no correction could reach the Pi after the first installation.
- `replace_retrieval_engine.py` replaces the engine while no session is open, keeps the previous one and can put it
  back. Proposed in ADR-0053: two renames (430/500) over one folder per version (360) and a manual deletion (230).
- A session planned with the old engine was already refused by the start: a test now proves it.
- Not proved: the Pi (#509).

## 2026-12-31 — `js-yaml` 4.3.3 and `glob` 15.0.5 clear three more advisories

- Merged: PR #658 `231c5c8`, gate attested on `4cc6c43`.
- Published on 2026-12-30 in the evening, they blocked the gate of #654. The owner chose a separate fix again.
- `glob` 14 has no fix for GHSA-ph72-6qx5-m2gq and the stable `@fastify/static` accepts only `glob` 14, so the
  override forces a major version. The server never calls it. Remove it once `@fastify/static` accepts `glob` 15.
- A fourth advisory, GHSA-w4g8-mp59-hhc3 (low, `glob` before 15.0.14), followed at night. `glob` 15.0.19 and
  `minimatch` 11.0.30 ship with #654, on the owner's choice, to run one gate instead of two.

## 2026-12-30 — `minimatch` 11.0.25 clears a new advisory

- Merged: PR #657 `b8c6bb7`, gate attested on `53b77b1`.
- GHSA-p9q2-3w37-w9wr (moderate, CPU denial of service) was published today and made the gate refuse every pull
  request, starting with #653. The owner chose a separate fix.
- Two scoped overrides pin 11.0.25: under `typescript-estree` (lint only) and under `glob`, which `@fastify/static`
  brings into the production server.

## 2026-12-27 — #646 to #651 defects of the staging QA pass

- Merged: PR #656 `1c2cfc6`, gate attested on `7b92877`.
- One pull request, one commit per defect, on top of #645: #648 and #649 change the same players.
- #647: the top of a series plays the episode saved last, or the one after it. Specials come last.
- #648: the *Next episode* button moves under the close button. In full screen it cannot be shown, so the player leaves
  full screen when the episode ends.
- #651: the client keeps track of what the server may hold, so a release is sent once, also when a tab closes;
  a request still in flight adds one.

## 2026-12-27 — #645 real position and length on the playback bar

- Merged: PR #655 `37e4435`, gate attested on `b787f0e`.
- The owner chose solution A of ADR-0055 (415/500): the playlist declares the unconverted part as a gap.
- The bar of a converted film shows its own time and length. A jump outside the converted part restarts there; a
  film still arriving goes back to the last picture with a message.
- Tried with the real server and player in Chromium, Firefox and WebKit. That trial found a converted film frozen
  after a jump, now fixed. The review found a position saved too early and a refused jump without end, fixed too.
  Not proved: Safari (#652), the Pi, a full-size film.

## 2026-12-27 — #302 dotted show folders read as the show

- Merged: PR #654 `278f185`, gate attested on `cb1d4ff`.
- `The.Wire/Season.01/The.Wire.S01E01.mp4` was filed under a series named "Season 01". The scan now reads dots and
  underscores in the season folder, and `S01.E02`, like spaces.
- A scan skipped unchanged files, so series already filed wrongly would have stayed. It now stores again a file
  whose name reads differently: same row, progress kept, the empty wrong series and its
  TMDB data removed. The review found that this data could otherwise stay on an episode.
- Limit: a wrongly filed episode replaced by another file before that scan loses its progress.
- Not proved: a match on the real TMDB, and the replay on staging.

## 2026-12-27 — Pi staging updated to `27fe7ab`

- The owner updated the Pi staging, retrieval off, after a backup. The QA pass filed #645 to #651. The owner's
  acceptance is still pending.

## 2026-12-27 — #411 test plan for the family session

- Merged: PR #653 `a6eb5a4`, gate attested on `3fff4bd`.
- `docs/design/09-test-plan.md`: five tasks of #411 on the DVD case journey (#618), participants, what to observe,
  pass criteria and a results template. Proposed; no session has run.
- Written from the issues: the #618 study branch was not pushed. To check against the validated mockups (#481).
- Two pass criteria are new and wait for the owner: the case turned over without a hint, the animation tolerated.

## 2026-12-26 — #636 one command sets up the Prowlarr source

- Merged: PR #644 `4f0ca16`, gate attested on `2e35a39`.
- The owner chose a fixed command for Internet Archive (410/500) over a private page (390), terminal questions (370)
  and a port on the Pi (275).
- `retrieval_indexer.py` creates the account and adds the source without opening a page or a port. It never replaces
  an account or a source, and refuses without a clear test.
- Proved offline on the real AMD64 image. Not proved: the Pi, the VPN and the real Internet Archive (#509).
- It must be merged before the engine is first installed on the Pi: the installer cannot replace an engine.

## 2026-12-25 — #614 the number of client commands no longer blocks a session

- Merged: PR #642 `27fe7ab`, gate attested on `33a02c0`.
- After 1,024 commands, the engine refused every new one, stop included, until the session was closed. Each new
  command now removes the finished ones beyond the last 64, in the same transaction.
- An uncertain command is never removed and still blocks the next one.
- Not proved: the Pi (#509).

## 2026-12-25 — #579 library available when retrieval cannot start

- Merged: PR #638 `67e01ef`, gate attested on `509fb59`.
- A failed retrieval start stopped the whole server, local library included. The server now starts without
  retrieval, answers 503 to its requests and logs one reason. It never retries before a new start.
- Two more cases were found: a closed session removes the configuration file, and an expired access stopped the
  server too. The film sheet and the player now say that retrieval is unavailable.
- Not covered: on the Pi, Docker itself refuses a container whose file or folder is missing. The guide gives the
  command that starts the library alone.

## 2026-12-25 — #514 Prowlarr never starts without its login

- Merged: PR #639 `e5eba80`, gate attested on `3bd9a6f`.
- The session reads the Prowlarr settings before it is spent, and again before the containers start. It refuses a
  login that is not mandatory for every address, or an address other than `127.0.0.1`.
- Proved offline on the real AMD64 image. The review found that the guide left the first session with a wrong API
  key: the example now gives the key.
- Not proved: the Pi (#509). Still open: how the owner opens the Prowlarr page (#636).

## 2026-12-24 — Pi staging updated, #615 video kept inside the window

- The owner updated the Pi staging from `33dfc85` to `7d9940c`, retrieval off: rehearsed on a copy of the
  database, data backed up, previous image kept. Its database keeps unused tables of the #315 trial branch.
- Signed-in check in Chrome: version, data, direct play, conversion, subtitles, search, Discover, administration
  and access refusals passed. Found: #615 and #616 (slow start on a remote link).
- #615: the player row now takes the height of the window, so the picture and its controls stay visible.
- #613 was delivered by PR 617 (`f11da74`).

## 2026-12-24 — #613 gateway administration service closed

- Found by the security review of the retrieval code, then proved offline on the real image: a container of
  the session could act on the tunnel without a login. Availability only: traffic outside the tunnel stayed refused.
- A read-only role file now opens the version route only. Start and status refuse without it. The review found
  that the session command read the file after the gateway had started: it now checks before the session is spent.
- An installation created before this change must be initialized again on new storage. None runs today.
- #483 was delivered by PR 612 (`7d9940c`).

## 2026-12-24 — Backlog audit

- 7 duplicates and 2 finished issues closed, 31 issues added to the board.
- New `Priority` field (P0 to P3), set on the 220 open issues.

## 2026-12-24 — #483 ARM64 gateway image rebuilt on the Pi

- The owner built the `.4` gateway natively on the Pi in 314 s and scanned it: no HIGH or CRITICAL finding.
  The old `.2` image had known vulnerabilities, so the start scan would have refused it.
- The controller now pins `sha256:a3dd35f92d32…`. A copy and its digest are kept on the Pi's USB disk.
- The recipe loads the image directly into the engine, like the client. No service was started.
- Not proved: the image at work on the Pi (#509).
- #551 was delivered by PR 610 (`df6b15d`).

## 2026-12-24 — #551 no security exception left for Prowlarr

- The 30-day exception of 2026-12-22 is removed four weeks early: Prowlarr 3.3.0.5894 has YamlDotNet 18.1.2.
  The common scan finds nothing on the local discovery image.
- Its ignore file, its two Makefile targets, its branch in the controller and its tests are gone. The three
  discovery images now use the same scan as the application.
- #600 was delivered by PR 602 (`3f18ec2`).

## 2026-12-24 — #600 a session scans the images it really runs

- The start scanned the stock qBittorrent image, which a session never runs, and not the guarded client nor
  Prowlarr. The stock image now has HIGH findings, so every start would have been refused.
- Owner decision: scan the real images and rebuild ours, same qBittorrent (MCDA A 395, fallback B 370: qBittorrent
  5.3.1). The start now scans the gateway, the guarded client and Prowlarr by exact ID.
- The client image upgrades its Alpine packages and uses Go 1.27.5, like the server guards. Prowlarr moves to
  3.3.0.5894, which has the corrected YamlDotNet: a session needs no exception.
- Still open: the exception of the local discovery (#551), and the ARM64 images, built and scanned on the Pi (#483).
- #596 was delivered by PR 599 (`c89acd8`).

## 2026-12-24 — #596 storage with a real size limit for the Pi

- The storage read on the Pi cannot limit a project, so the engine would refuse every film. New images can, and
  ADR-0048 forbids converting the old one: the owner makes a new volume.
- `scripts/limit_retrieval_storage.py`, run once by the owner as root, puts the installation under one
  project and sets finite limits. It keeps the larger of 15 % and 2 GiB free and never changes existing limits.
- The independent review found that the engine subtracted the reserve twice: it measured the volume from inside
  the project, where the kernel shows the limit as the size. It now measures from the top of the volume.
- Checked on a disposable AMD64 volume: the engine check accepts the limits, and a write past the limit is
  refused, also after a new mount. Not checked: the Pi itself (#509) and a restart of the machine.
- Still open: the size of the new volume, and the same measurement in the server (#524).
- #506 was delivered by PR 598 (`7690d32`).

## 2026-12-24 — #506 Prowlarr version checked in its four places

- A unit test compares the Dockerfile digest, its label and the bake tag with the two constants of the
  controller. A mismatch no longer waits for the start of the services.
- #449 was delivered by PR 597 (`14798d9`).

## 2026-12-24 — #449 Pi build date test independent of midnight

- The test now sets the UTC date itself, on two days around a new year. It no longer reads the host clock,
  so a run that crosses midnight cannot fail by mistake.
- #554 was delivered by PR 595 (`6072170`).

## 2026-12-23 — #554 Pi staging tests checked by Ruff

- `just fast` and `just check` now lint and check the format of every `test_local_ci_pi_staging_*.py` file.
  The gate already ran these tests, so no test command was added.
- #591 was delivered by PR 594 (`c639669`).

## 2026-12-23 — #591 largest server configuration checked in both languages

- The largest valid configuration written by the start command is now given to the real server parser. A
  limit changed on one side only makes a test fail. No product code changed.
- #585 was delivered by PR 593 (`e2e5391`).

## 2026-12-23 — #585 a gateway image that can be restored

- The pinned AMD64 gateway image was gone from Docker, so local retrieval could not start and three tests
  failed. Without the build cache, a rebuild gives another ID.
- Owner decision: adopt the rebuilt image and keep a copy (MCDA A 445, fallback B 255: a small test image).
- The new image `sha256:74b3c7b5…` has no known HIGH or CRITICAL vulnerability. A second rebuild gave the
  same VPN program: only the Alpine package tool, its records and dates differ.
- The copy is a local file outside Git. The guide says how to check, restore and save it, and no longer
  asks for a rebuild on each setup. The tests name the guide when the image is missing.
- #580 was delivered by PR 592 (`b5e5c59`). Not covered: a real VPN start (#328 QA record), and
  the ARM64 image, to rebuild (#483). No copy of it was found on this computer.

## 2026-12-23 — #580 the close command deletes the film

- Owner decision: the close command deletes the film itself (MCDA F 410). It replaces the isolated tool
  chosen earlier the same day (A 405), which is now the fallback.
- Closing first shows the film and changes nothing. The owner names it with `--delete-film`. An
  interrupted removal is finished by the same command. An unknown or changed file is never deleted.
- The command cannot know whether the film is a favourite: the owner checks it before stopping
  the server.
- The server refused to start after such a close, because it still knew the film. The next start now
  names the removed containers, and the server forgets only their films.
- Reviews asked for a durability check on each retry, and for the case of a new installation.
- Automatic deletion and kept favourites come next. The Pi is not qualified (#509).

## 2026-12-23 — #586 first tests for cancelled, late and interrupted playback

- New tests cover cancelled source selection, late replies, refused starts, stalls, lost leases and
  stopped scheduling. A review broke the product code 52 times: 48 breaks were caught, one of them only
  by older tests. Two more are now covered, and the last two are duplicate guards.
- No threshold or exclusion changed. #586 stays open for the coverage report by component.
- Owner decision for #580: a film is deleted by a one-shot isolated tool (MCDA A 405, fallback B 340).
- #564 was delivered by PR 588 (`4c3dda5`).

## 2026-12-23 — #564 one command to start and close a retrieval session

- Nothing could start retrieval on the Pi: the steps depended on each other in a circle. One root command
  now plans, starts and closes a session. The engine starts the client itself.
- Owner decisions: one command (MCDA B 335), start and close first, without a film (C 330, fallback B).
- A session is used once. After an engine stop, a crash or a reboot, the owner closes it and starts a new
  one with new containers. This amends the rule of 2026-12-18 (ADR-0053).
- The engine could not read the namespaces of process 1 without root rights. The root helper records them
  before the engine starts. Fake `/proc` trees had hidden this defect, like in #583.
- One film per session remains. Closing a session that held a film comes next. The Pi is not qualified (#509).

## 2026-12-23 — #583 gateway namespace read without root rights

- The engine runs as uid 1000 and could not read the network namespace of the VPN gateway, which runs
  as root. It would have refused all work on the Pi. Unit tests used a fake `/proc` and missed it.
- The namespace is now read from inside the gateway: by the fixed network helper at each network
  check, and by one fixed command when the client is created and when the services start.
- The view check keeps the exact container, process, cgroup and start time of the gateway. The engine
  gets no extra right.
- Proved with two real offline containers on AMD64. The Pi stays with #509.

## 2026-12-23 — #566 film files created by the engine

- The server can no longer write retrieval files. It reserves the space, and the engine creates the
  empty file through a fixed helper of the guarded client. A lost answer is asked again.
- After a server restart, the running transfer can only be read and stopped. The new epoch takes the
  film back in one commit, because the engine checks every second and would otherwise stop the client.
- The review found that a restart in the middle of such a check also stopped the client for good. The
  engine now looks once more in full before it decides, and waits 0.25 s for a locked database.
- It also found that a lost answer to a start, or too little space for a new film, blocked every later
  start of the server.
  The server now stops the transfer, reads the paused state again, then takes the film back.
- Deleting a film on the Pi stays refused until the owner decides how. The Pi is not qualified (#509).

## 2026-12-23 — #562 live quota read through the client view

- The engine runs without privileges, so it could not read the project limits on the host. It now
  uses the fixed helpers of the guarded client, on the exact view it has observed, before and after
  promotion. No capability is added to the engine.
- The helper only gets the time left of the five-second check. A missing, late or changed answer
  reads as "not qualified".
- Timing on the Pi is not measured: it stays with #509.

## 2026-12-23 — #571 quota readable before promotion

- The kernel refuses `Q_GETQUOTA` on a read-only view, so the quota read before promotion always
  failed. The helpers now use `Q_XGETQUOTA`, which works on both views (measured on ext4, AMD64).
- A real-container test runs the shipped helpers on a disposable quota disk: quota, promotion, quota.
- ARM64 and the Pi stay with #509. XFS is not measured.

## 2026-12-23 — #570 fixed helpers refused by Docker's default filter (ADR-0054)

- The #566 trial showed that `docker exec --privileged` keeps the container's seccomp filter:
  promotion could not make the client's view writable. Unit tests simulated the kernel and missed it.
- Owner decision (MCDA A 365, B 335, C 310 eliminated, D 280): Docker's default profile plus
  `open_tree` and `mount_setattr`, denied to the client by the image guard.
- The review found that the quota helpers are refused for the same reason. `quotactl_fd` was added the
  same way and approved by the owner. A probe checks the profile on a real AMD64 container.
- The quota read also failed on a read-only view: fixed in #571.
- #566 decision the same day (A 380, D 325, C 320 eliminated, B 285): a fixed helper in the guarded
  client creates and removes the film file. The first trial passed. The product code is not started.
- The Pi check stays with #509.

## 2026-12-23 — #573 glibc CVE-2026-146838 accepted until 2027-02-07

- The scan of the application image started to report it and blocked the gate of #572. Debian 13 has
  no fix and marks it as minor.
- The overflow needs the CP1255 character set of the `yi_US` locale. The image has only `C`, `C.utf8`
  and `POSIX`.
- Owner decision (MCDA A 425, B in #572 400, C wait 320, D other glibc 285): accept this CVE for
  `libc6` and `libc-bin` only, in its own PR. Re-check with #116.

## 2026-12-23 — #563 global download limits compared in bytes/s

- `retrieval-init` wrote no global limit, so a new installation never passed the rate check.
- qBittorrent 5.3.0 stores its global limits in KiB/s and reports bytes/s (measured on the pinned
  AMD64 image). The engine read the reported value as KiB/s, so its check was 1024 times too strict.
- Owner decision (MCDA 460/500): prove the unit first, write both limits at installation, compare
  in bytes/s. `retrieval-init` now takes the maximum rate, and launch refuses installed limits
  that do not match the engine ceiling.
- Found on the way: #566 (film location), #567 (flaky shutdown test), #568 (diagrams that do not
  render). ARM64 is not measured; the Pi qualification stays with #509.

## 2026-12-22 — #481 art direction redecided: flat spatial gallery (ADR-0052)

- Owner asked the front end to follow "the latest space version in Penpot". A read of the team
  found only direction D (`90_archive/02_art-direction`); the 2026-12-17 files of
  `90_archive-local` and the `50_work` files are empty.
- Decision (owner, MCDA flat D 400 / full 3D D 385 / keep C 340): ADR-0052 supersedes ADR-0042;
  D's look in flat CSS, no WebGL. #512's colour, type and icon tokens change before the
  high-fidelity mockups.
- Penpot MCP set up for the project: account `popcorntv@penpot.local` (editor of the team
  only), Chrome profile `popcorntv` (serves the whole project, owner decision; convention change
  in agents-skills #681), key expiring 2027-06-20, `.mcp.json` and the `CLAUDE.md` block.
- Study audit: Penpot placeholders outside the tree deleted with the owner's yes
  (`90_archive-local`, two empty `50_work` files); wireframe exports to the repository still owed.
- Owner decisions (MCDA): two PRs for #481, this one for ADR-0052, tokens and setup (460 vs 300);
  competitor screenshots in the private Penpot file `00_readme/01_benchmark`, never in this
  public repository (410 vs 310 vs 300; list in the benchmark § 8).

## 2026-12-21 — #311 cache ledger, coordinator and ceiling floor

- Owner chose (2026-12-18) a free reserve of max(15 %, 2 GiB) for the REQ-53 ceiling (MCDA 445/500,
  option A), aligned in REQ-53, T-53, the spec and `cacheCeiling`.
- Adversarial round 1 closed the push gate with 5 Must: typecheck, an unprovisionable
  reservation wedging admission, recovery never finishing past its deadline, the ceiling
  formula and the stale ADR index. Round 2 found the old 15 % text left in the glossary and
  the disk-pressure activity diagram; fixed, and ADR-0044 carries an amendment note.
- Adversarial rounds 3 and 4: a silent per-row catch fixed; push gate open on `f932d47`.
  Shoulds and Nices filed as #521–#526. `Refs #311`: runtime integration and the guarded
  quota qualification remain.

## 2026-12-21 — #116 OpenSSL waivers retired

- CVE-2026-124709 and CVE-2026-107494 (waivers expiring 2026-12-22) are fixed in
  trixie-security `3.5.10-1~deb13u1` (DSA-6682-1); the runtime image's `apt-get upgrade`
  installs it, so both entries are removed, not extended. The rebuilt image scans clean with
  the SQLite FTS5 waivers of #531.

## 2026-12-21 — #116 four stale Trivy waivers dropped

- PR #536 merged as `0a6a587`; refs #116 (the standing re-check issue stays open).
- Removed: CVE-2026-85091 (zlib), CVE-2026-124709 and CVE-2026-107494 (OpenSSL, due to expire
  on 2026-12-22) and CVE-2026-76844, which Debian lists as webpack-dev-middleware (the zlib
  attribution was likely a typo). Trivy 0.76.0 on the gate image without the ignore file reports
  none of them; the image's `apt-get upgrade` installs the fixed `libssl3t64` and `zlib1g`. The
  15 remaining entries all still match. #409 and #444 left the waiver header.
- Review: adversarial round 1 found 1 Must (stale header), fixed in `4fbc9d8`; round 2 clean.
  Gate attested green on `4fbc9d8`. Codex: no finding. Follow-up #533 (arm64 Pi image never
  scanned).

## 2026-12-21 — #528 Debian libsqlite3 FTS5 CVEs accepted

- PR #531 merged as `5f25b51`; closes #528. `make scan-docker-image` turned `just gate` red on
  every branch (found on PR #527): CVE-2026-154739 and CVE-2026-154740, HIGH, in Debian
  `libsqlite3-0` 3.46.1-7+deb13u2, no Debian fix.
- Owner decision (MCDA): dated waiver 440/500; waiting for Debian 345 (blocks every merge);
  removing the package 335. Scoped to the package, expires 2027-02-07, re-check #116. Only
  liblastlog2 links Debian libsqlite3; the three older sqlite statements, which said "unused",
  were aligned; `SECURITY.md` points to the waiver header.
- Review: two adversarial rounds (0 Must; 2 Should and 1 Nice fixed). Gate attested green on
  `62beb3b`. Codex: no finding. Follow-ups #529 (SQLite 3.53.4 bundled in better-sqlite3, FTS5
  on) and #530 (DS-0002 missing from `SECURITY.md`).

## 2026-12-18 — #446 TV focus map (epic #401)

- PR #520 merged as `5c5884e`; closes #446. Branch `docs/446-tv-focus-navigation`.
- Delivered: `docs/design/wireframes/2026-12-18-tv-focus-map.md` (13 common rules, TV left rail,
  stop tables for the 15 TV screens and their states, S10 player states, checks for #411) and
  `docs/architecture/diagrams/redesign/05-state-player-focus.md`; handoff TV key table aligned.
- Decisions (MCDA): rail entered with ← at the first column and Back at a section root (430/500);
  no wrap at row ends (410/500); scrubber as the player's initial stop (435/500).
- Scope: the owner amended the done criterion (option A, 435/500; waiting for #466 scored 300,
  Penpot through the browser RPC 310). The Penpot overlay on `04_wireframes` moves to #496.
- Review: docs-only, no adversarial round. Codex: 2 findings (Ended initial stop without a next
  episode; child accounts keep local trailers, ADR-0040), fixed in `bbd0541`. A first `just gate`
  ran while that commit landed and refused the moved head; re-run green and attested on
  `bbd0541`, no skipped step, no waiver.

## 2026-12-18 — #399 design system (phase 6 of epic #401)

- PR #512 merged as `c3ad34e`; closes #399. Branch `docs/399-design-system`.
- Delivered: DTCG 2025.10 tokens in five sets (primitive, semantic.dark, viewport.web,
  viewport.tv, component) under `docs/design/design-system/tokens/`; component inventory, UX
  writing, accessibility review, component handoff; ADR-0050 (DTCG JSON as the token master)
  and ADR-0051 (custom player controls with an in-player track panel). Avatar colours go
  through `avatar.fill.*` component tokens; the avatar palette is the identity palette.
- `scripts/check-design-tokens.mjs` in the gate: types, value shapes, colour hex, aliases, layer
  closure (semantic → primitive, component → semantic or primitive, viewport → primitive only),
  own-key lookups only, and the WCAG contrast table (46 pairs). 31 tests, 100 % coverage.
- Review: three adversarial rounds before the PR (gate open, 0 Must). The first `just gate`
  failed on the SonarQube gate (4 new issues in the checker: cognitive complexity, unsorted
  compare, `Set`, `Number.parseInt`); fixed in `6080e06`, then two verify rounds (`44e8bc6`,
  `6f8864b`: code-unit name order, prototype `$type` refused, tighter refusal tests). Gate
  attested green on `6f8864b`, no skipped step, no waiver. Codex: no finding.
- Owner validated the phase on 2026-12-17. Penpot library drawing moved to #496. Follow-ups
  #492, #493, #494, #495. Blocked first by #490 / #502, merged in PR #504.

## 2026-12-18 — #502 Gluetun manifests: golang.org/x/net and Go raised

- Trivy refused `golang.org/x/net` v0.62.0 in `deploy/local-retrieval/gluetun/go.mod`
  (CVE-2026-97044, CVE-2026-97047, HIGH, fixed in v0.64.0); `make scan-source-security` turned
  `just gate` red on every branch (found on PR #501, #490); no waiver. Each fix kept the other's
  gate red, so the owner merged both in one PR: #490's three commits cherry-picked here, PR #501
  superseded (MCDA 440 / 500; a scoped waiver on either PR to merge the other first scored 255).
- Resolved with the pinned Go image against the pinned Gluetun v3.41.3 source: `go get`
  v0.64.0 then `go mod tidy` (stale sums removed). Minimum version selection also raised
  `x/crypto` 0.60.0, `x/sys` 0.50.0, `x/text` 0.44.0, `x/mod` 0.42.0, `x/sync` 0.25.0, `x/tools`
  0.52.0, and added `golang.org/x/crypto/openpgp` v0.1.0-deprecated (split out of `x/crypto`;
  reached only from a ProtonMail test package, not linked into the binary).
- The image scan then refused the Go 1.27.4 stdlib in the binary (same advisories plus
  CVE-2026-97048/97049/97050/97053, fixed in 1.27.5): builder raised to `golang:1.27.5-alpine3.24`.
- Version `v3.41.3-popcorntv.4`; AMD64 image rebuilt (Go tests pass), Trivy image and source
  scans clean, Compose pin moved to `sha256:9b2075c3…`. The ARM64 pin still names the `.2`
  candidate: native rebuild is owner-run (#483). Connected start on `.4` pending (owner-run).
- The gate's image scan then refused two new unfixed HIGH Debian 13 CVEs in the app image,
  blocking main as well: `libsqlite3-0` CVE-2026-119586 and `dpkg` CVE-2026-91094. Owner chose
  scoped `.trivyignore.yaml` entries (MCDA 485 / 500, against removing the packages 270 and a merge
  waiver 210), as for #110, #409 and #444: purl-scoped, expiry 2027-02-07, re-check #116.
- #503 absorbed: `.trivyignore.yaml` is a discovery path, so the gate rebuilt the discovery
  images and failed on `busybox=1.37.0-r32`, no longer served by Alpine. Owner decision (MCDA
  420 / 500, against a separate #503 PR 340 that hits the same Debian findings, and a discovery
  waiver 270): fix it here. Busybox, busybox-binsh and ssl_client pinned at `1.37.0-r35` in the
  Prowlarr, Radarr and ingress layers; ingress builder Go 1.27.5; checked-in Caddy manifests
  (`deploy/local-discovery/caddy/`) raise `x/net` 0.62.0 → 0.64.0, as for Gluetun; minimum
  version selection also raises `x/crypto` 0.60.0, `x/sync` 0.25.0, `x/term` 0.48.0, `x/sys`
  0.50.0, `x/text` 0.44.0, `x/tools` 0.52.0.
- The rebuilt Prowlarr and Radarr images then failed their scans on new HIGH findings (.NET
  runtime 10.0.15, `krb5-libs`, `sqlite-libs`). Owner decision: fix them here too (option B,
  340 / 500), an owner override of the top score (a discovery waiver with its own issue, 380;
  a separate PR scored 330): fix in place, no waiver. Prowlarr
  repinned to nightly `3.2.1.5868-ls39` (.NET 10.0.16); Radarr built with SDK 10.0.405, its
  `10.0.15` packages raised to `10.0.16` plus a direct `Microsoft.Bcl.Cryptography` `10.0.16`,
  and `krb5-libs` / `sqlite-libs` pinned in its runtime layer.

## 2026-12-17 — #490 semver and vite raised above two new advisories

- `node scripts/check-dependencies.mjs` (OSV) turned `just check` red on every branch from
  2026-12-15 (semver) and 2026-12-16 (vite), found on #399: semver 7.8.5 (GHSA-rfgr-cjwv-66j6,
  ReDoS in range parsing, fixed in 7.8.6) and vite 8.3.4 (GHSA-p4f5-76q4-ffq7, network-exposed
  dev server RCE, fixed in 8.3.7).
- vite: `apps/web` range `^8.3.8`, lock held on the 8.3 patch line (8.3.8); a fresh caret
  resolution would take the 8.4 minor (8.4.4, rolldown 1.5), left to the normal update flow.
  Forced by vite 8.3.8: postcss 8.5.35, rolldown 1.2.19 (with its optional wasm32 binding chain,
  not installed here) and a second source-map-js (1.3.0).
- semver: transitive only (fastify, typescript-estree, make-dir); the lock entry was raised to
  7.8.6 within the existing ranges, no override. `pnpm update -r semver` was not used: it also
  re-resolved Babel to a two-day-old 7.29.20.
- No scanner ignore, no waiver. No script or config passes `--host` to the Vite dev server
  (`vite preview` in the local-CI Playwright config binds `127.0.0.1`).
- Staging images built before this fix still carry semver 7.8.5 in the server's production
  dependencies until their next rebuild.

## 2026-12-13 — #487 Penpot workspace tree and design study map

- Owner decision: apply the full workspace tree of skill `design-study` § 1 in the Penpot team
  PopCornTV — `00_readme`, `01_foundations`, `10_components`, `20_surfaces`, `50_work`,
  `90_archive` (ids in `CLAUDE.md` § Penpot). `00_readme` holds a workspace map board.
- `04_wireframes` (#398, validated) promoted from `50_work` to `20_surfaces`.
- Direction D (spatial gallery, three.js renders) imported into `90_archive/02_art-direction`,
  page `D · Spatial gallery`: five raster boards, locked, with a note that ADR-0042 chose C.
- Repository order: MCDA A 480 / 500 (study map `docs/design/README.md`, no file moved) against
  relay files 405 and moving every deliverable under `docs/design/` 330 (broken links).
- Three empty projects outside the tree (`mobile-app`, `remote-control`, `website`) left to the
  owner.

## 2026-12-13 — #398 low-fidelity wireframes (PR #480, `8c89348`)

- Phase 4 of epic #401: grey wireframes of every inventoried screen (S01–S19, R1–R3, states X2,
  X3, X6) in Penpot, recorded in `docs/design/wireframes/2026-12-12-layout-options.md`.
- Owner chose layout B for S06 (Shelves first 420), S09 (Poster column 405) and S10 (Centred
  controls + bottom sheet 430); each lot validated by the owner.
- Merged after #482 cleared the Trivy finding that turned the gate red. High-fidelity pass split
  to #481; follow-ups #478, #479.

## 2026-12-13 — #482 Gluetun manifests: klauspost/compress raised

- Trivy 0.76.0 refused `github.com/klauspost/compress` v1.18.7 in
  `deploy/local-retrieval/gluetun/go.mod` (CVE-2026-116591, zstd decoder denial of service,
  fixed in v1.20.2); `make scan-source-security` turned `just gate` red on every PR (found on
  #480). Owner chose a fix PR (MCDA 400 / 500 against a separate waiver 385 and a waiver in #480 330).
- Resolved with the pinned Go 1.27.4 image against the pinned Gluetun v3.41.3 source:
  `go get` v1.20.2 then `go mod tidy` (stale sums only removed).
- The image no longer rebuilt: Alpine dropped `openvpn=2.7.7-r0`; pin raised to `2.7.10-r0`.
- Version `v3.41.3-popcorntv.3`; AMD64 image rebuilt (Go tests pass), Trivy image and source
  scans clean, Compose pin moved to `sha256:22695624…`. The ARM64 pin still names the `.2`
  candidate: native rebuild is owner-run (#483).

## 2026-12-09 — #397 art direction: four style tiles, direction C chosen (ADR-0042)

- Phase 3 of epic #401, branch `docs/397-art-direction-style-tiles`, PR #452. Spec
  `specs/redesign-art-direction.md`: directions A velvet house, B projection booth, C evening living
  room drawn in Penpot (*02 · Art direction*, 15 boards), D spatial gallery added by the owner and
  rendered from a three.js r187 scene (`docs/design/style-tiles/d-spatial-gallery/`, 5 boards,
  94–130 draw calls on WebGL 2; frame rate not measured, software GPU); D then accentuated at
  the owner's request (spot light pool, emissive floor grid, aurora, bloom).
- **Deviation from the plan of 2026-11-22**: the household preference test at the card-sort
  session is dropped (owner, 2026-12-09); the MCDA alone decides.
- **Decision** (owner, 2026-12-09): six criteria, performance on TV hardware and build cost added
  with D; balanced weights 25 / 20 / 15 / 15 / 10 / 15 validated; C 425, B 420, A 405, D 385.
  ADR-0042 adopts C and supersedes ADR-0004's look. Close call: two weight points moved from
  performance to identity make B win.

## 2026-12-09 — #472 picomatch classification retired, vulnerable dependencies bumped

- The classification of GHSA-fc5q-39xc-vjpf on the patched `picomatch@4.0.7` expired on
  2026-12-01; every `just check` and `just gate` failed at `scripts/check-dependencies.mjs:44`.
- The advisory was withdrawn on 2026-11-18. The owner first chose a renewal; the adversarial
  review found the withdrawal and 8 new advisories published 2026-12-01 to 2026-12-04: on
  `cross-spawn` (dev only, eslint) and on `glob` / `minimatch` (production, via
  `@fastify/static` in the server image; staging images built before this fix carry them).
- **Decision** (owner, 2026-12-09, MCDA 455 / 500 against removing the patch 400 and renewing
  345): retire the classification and the expiry, keep the patch and its proof as hardening;
  the check now refuses every OSV finding.
- Lockfile: `cross-spawn` 7.0.6 → 7.1.2, `glob` 14.0.3 → 14.0.8, `minimatch` 11.0.4 → 11.0.10
  (override under `@typescript-eslint/typescript-estree` raised), `@isaacs/nonrecursive-glob-match`
  1.0.3 → 1.1.0 with glob. Changing the override re-resolved `@babel/code-frame` 7.29.7 →
  7.29.17 (plus its `@babel/runtime` and `@babel/helper-validator-identifier`) under
  `@testing-library/dom`, test-only. OSV exit 0 on both lockfiles.
- The test change touches `DISCOVERY_PATHS`, so the gate rebuilt Radarr: its Trivy scan refused
  seven HIGH Alpine findings (busybox CVE-2026-140044; OpenSSL CVE-2026-107494, CVE-2026-124709).
  Owner chose to fix them here (MCDA 460 / 500 against a separate PR 420 and a waiver 215): the
  three discovery images (Radarr, Prowlarr, ingress) pin `busybox` / `busybox-binsh` / `ssl_client` 1.37.0-r32 and `libcrypto3` /
  `libssl3` 3.5.10-r0, no waiver.

## 2026-12-07 — Cache quota guard

- The unguarded quota qualification failed on the operator fixture
  (`qualification_probe_identity_qualification_child_project_escape`): a child could change
  its project ID. See [ADR-0048](docs/architecture/decisions/0048-enforce-cache-allocation-with-project-quota.md)
  § Qualification outcome.
- Owner accepted construction of guard option A, a process-local seccomp filter (390/500
  against deferred activation C 360, namespace mapping B 335, payload pool D 265), without
  deployment or a new privileged experiment. The margin over C is sensitive to the
  maintenance weight.

## 2026-12-04 — Cache physical allocation direction

- Owner validated [ADR-0048](docs/architecture/decisions/0048-enforce-cache-allocation-with-project-quota.md)
  option A and weights: kernel-enforced project quota, 410/500 versus deferred activation
  360 and a preallocated payload pool 265. This approves code/prototype construction,
  not a live mount, quota change, deployment or data migration. Current Pi quota support
  remains unqualified. Existing root checkout and historical worktrees remain preserved.
- #311's local construction and remaining acceptance limits are recorded in the
  [cache checkpoint](docs/architecture/review-local/2026-12-04-feat-311-cache-ceiling.md).

## 2026-11-29 — #312 configurable start buffer target (PR #469)

- Branch `feat/312-start-buffer-target`: pure `startBufferTarget` derives the startup need
  from average bitrate and sustained speed, bounds it by the remaining media and configurable
  caps, and returns full state, verified-contiguous fill ratio and a pause-risk warning.
  Defaults are 30 seconds, margin 1.25 and min(1 GiB, 10% of the file); unknown speed uses the
  floor. The superseded full-file latch is not ported.
- Owner-approved focused addition from current main, 480/500 against adapting the old branch
  (220) or deferring (270). Old worktrees and root recovery notes remain preserved. Independent
  review and verification have no remaining findings. A threshold regression failed before the
  numerical correction and passed afterward; strict test typing and the displayed formula were
  corrected as well.
- Qualified source `25cd7d1`: complete L1 passed 2,304 tests, production build and SonarQube
  passed; shared policy coverage is 100% in all metrics. Documentation presence is 789/827
  (95.41%). The intact publication hook repeated L1 on `5df66ba`. The final published head
  retains its complete signed gate and signature-verification requirement before merge.
  Evidence and limits: [review record](docs/architecture/review-local/2026-11-29-feat-312-start-buffer-target.md).
- Post-publication review found a second integral-target rounding case. Need and cap estimates
  now normalize near-integral roundoff consistently; four additional tests bring the shared
  suite to 162 with 100% coverage. Final publication and signed qualification must cover this
  correction; the earlier 2,304-test result is historical.
- No deployment, real retrieval or VPN use. Cache, scheduling, progressive reads and #440 UI
  integration remain separate. #311 is next in the accepted backend sequence. A staging candidate
  still needs comparison to the running revision, a qualified immutable ARM64 image and explicit
  replacement approval.

## 2026-11-29 — #437 version conformity and source admission (PR #468)

- Branch `feat/437-version-verdict`: pure per-video conformity verdict, fastest-conforming
  selection by measured speed then peers, and degraded alternatives requiring explicit choice.
  A local admission boundary matches the complete transport inventory to the whole snapshot,
  rejects unsafe or unsupported files and probes every accepted video/SRT/WebVTT file with
  confined ffprobe. It does not start retrieval or authorize playback.
- Independent review corrections: ambiguous UTF-8 names, unknown original-language evidence,
  directory depth and distinct-file/audio-isolation assertions. Regression tests failed before
  fixes and passed afterward. The final source is `0eba70d`; verification found no remaining
  correctness, security or test-quality findings. Two Sonar sequential-await findings were
  corrected without changing the validation contract or weakening a rule.
- Local qualification: complete L1 passed 2,242 tests, production build passed and SonarQube
  passed with zero open issues. New policy coverage is 100%; admission has 100% lines/functions
  and 97% branches. Documentation presence is 784/822 (95.38%); methods and limits are in the
  [review record](docs/architecture/review-local/2026-11-29-feat-437-version-verdict.md).
  The publication hook repeated L1 successfully. The final published head retains its complete
  signed gate and signature-verification requirement before merge.
- No deployment, real retrieval or VPN use. #310 search remains provisional; cache, scheduling,
  progressive playback and the explicit-choice UI remain separate bricks of #306. #312 is next
  in the accepted backend sequence. A staging replacement needs its own revision/image review
  and explicit owner approval.

## 2026-11-28 — #310 on-demand movie source search (PR #467)

- Branch `feat/310-sheet-source-search` adds authenticated source searches when a missing
  film's sheet opens. Searches are shared across profiles, serial and bounded, with persisted
  indexer backoff and fenced SQLite leases. The browser receives provisional status only;
  no wishlist entry is required and no retrieval starts.
- Reused the existing implementation `64033ac`. Independent review found a conflicting hash
  could reappear after a malformed source reference and a deadline; the regression failed
  before the fix and passed afterward. Strengthened indexer filtering and two-connection lease tests. The
  final runtime source is `9ee5dea`; implementation review has no remaining findings.
- Complete gate on published `e9a5754`: all 31 steps passed, including 2,149 L1 tests, fresh
  discovery containers and the production adapter contract, eight Chromium cases, SonarQube,
  scans, production image and software bill of materials (SBOM). Its exact-SHA attestation
  was verified. Documentation presence is 772/807 (95.66%) with the reconstructed method in the
  [review record](docs/architecture/review-local/2026-11-28-feat-310-sheet-source-search.md).
  This evidence/log follow-up retains its own published-head gate requirement before merge.
- No deployment or real retrieval. Reviewed discovery/VPN wiring and owner-run qualification
  remain required before real-source use. #437 owns version admission and selection next;
  cache, scheduling and progressive playback remain separate bricks of #306.

## 2026-11-27 — #459 retrieval protocol failure cleanup (PR #463)

- Branch `fix/459-stop-retrieval-protocol-error`: translates HTTP protocol exceptions
  from the host egress baseline into `verification_unavailable`, activating the existing
  client-before-gateway shutdown while preserving private state.
- Three regression cases failed before the fix and pass afterward: generic protocol
  failure, invalid status line and incomplete response body. Independent review and
  verification found no remaining implementation finding.
- The first full gate was blocked by discovery-image findings, resolved separately in
  PR #465 (`7a95c5d`). After rebasing, `64858db` passed the complete gate and verified
  signed attestation: 2,028 L1 tests, real discovery containers, 7 API-stubbed Chromium
  smoke cases, SonarQube and all scans. Documentation presence is 94.37%. The final
  evidence-only head retains its exact-head gate requirement. Detailed evidence is in
  `docs/architecture/review-local/2026-11-27-fix-459-stop-retrieval-protocol-error.md`.
- No deployment or real retrieval. A disposable local development instance separately
  passed sign-in, library scan and synthetic direct playback in Chrome.

## 2026-11-27 — #464 discovery libxml2 correction (PR #465, `7a95c5d`)

- Branch `fix/464-discovery-libxml2`: fixes six HIGH native-package findings that blocked
  PR #463 before discovery startup. Prowlarr gets a narrow derived image; rebuilt Radarr
  gets the same `libxml2=2.13.9-r5` correction. Application revisions and base pins stay
  unchanged; no new scanner waiver. All three local images are validated, scanned and
  started by immutable ID, including rollback, with no automatic registry pull.
- Owner decision: separate prerequisite (465/500), over extending #459 (390) or waiting
  upstream (260). The next official Prowlarr nightly and stable candidates still carried
  the six findings. Actual corrected images scanned with zero HIGH/CRITICAL findings.
- Qualification on `ac9f688`: complete gate and verified signed attestation, 2,025 L1 tests,
  fresh real-container bootstrap/restart/isolation, 7 API-stubbed Chromium smoke cases,
  SonarQube PASSED and application/discovery scans passed. Documentation presence is
  94.37%; discovery code coverage is 94.34%. Cached ImageSharp regression layers are not
  presented as a fresh execution. Evidence: `docs/architecture/qa/2026-11-27-issue-464-discovery-libxml2.md`.
- Final published head `2fdb224` passed the complete gate and exact-SHA attestation
  verification before merge. No deployment or real retrieval. #459 remains separate.

## 2026-11-26 — #328 VPN-only retrieval infrastructure

- Branch `feat/328-isolate-retrieval-behind-vpn`; closes #328. First brick of slice 1 of epic #306.
- Merged: PR #458 `c27c631`, 347 tests.
- **Decision** (owner, 2026-11-26): targeted port of the unpublished November branches, 380 / 500
  against a rewrite and a full merge; plan P2 (port plus the F01 / F02 fault executors), 430 / 500.
  The three old local branches are left untouched.
- Delivered: `deploy/local-retrieval/` (Gluetun rebuilt from source, pinned qBittorrent in its
  namespace, no host port), controller `scripts/local_retrieval.py`, `retrieval_config.py`,
  `create_retrieval_storage.py`, fault executors `retrieval_fault.py` / `retrieval_f02.py`, `just
  retrieval-*` recipes, `retrieval-check` in `just check`; spec `nordvpn-retrieval`, ADR-0035, two
  diagrams, QA cases and record, glossary and traceability rows.
- Changed against the November code: storage ceiling 20 → 100 GiB with `--size-gib` (ADR-0044);
  a mount sharing a tree with `MEDIA_ROOT` is refused, and so is an undeclared or mistyped
  `MEDIA_ROOT` (`none` = host without a library); ARM64 image pins selected by architecture.
  Dropped: `migrate`, saved-transfer state, the F04 trial observation.
- Evidence: 328 component tests, coverage above 90 %; the November runtime runs (connected start,
  F01, F02, F03) are historical and were not repeated on this head
  (`docs/architecture/qa/2026-11-26-issue-328-local-retrieval.md`).
- Owner-run, pending: connected start of this head, tunnel-only failure, staging replay of E328-02/03,
  ARM64 runtime. No agent uses the real VPN file or tunnel; no Pi action.

## 2026-11-26 — #434 epic #306 redefined as on-demand progressive retrieval (#436)

- Conception only, branch `docs/434-on-demand-retrieval-conception`; closes #434 and #350. No
  implementation code; branches #310–#315 and #328 untouched.
- Delivered: requirements `docs/requirements/08-on-demand-retrieval.md`, spec
  `docs/architecture/specs/on-demand-retrieval.md`, seven diagrams in
  `diagrams/on-demand-retrieval/`, ADR-0043 to ADR-0047, glossary and traceability rows.
- **Decisions** (owner, 2026-11-23 to 2026-11-26): prefetch when a sheet opens and progressive
  playback (ADR-0043); start buffer option C and cache ceiling option C,
  `min(owner value, cache usage + free space − 15 % of the volume)` (ADR-0044); playback under a
  full cache uses a sliding window, 420 / 500 against 360 and 320: the played title frees its own
  segments behind a 30 s back buffer, never a favourite third, and pauses with a message when
  nothing can be freed (ADR-0044 decision 3); deletion 48 h after the last playback, favourites
  keep the first third, a never-played third is deleted when the last favourite mark goes
  (ADR-0045); fastest conforming source (ADR-0046); bell, push and e-mail notifications
  (ADR-0047).
- Gate rules: automated tests use synthetic or local fixtures only; real-source retrieval on
  staging is owner-run.
- Review: three hosted review comments (ceiling counted the cache twice, ceiling bypass during
  playback, no deletion time for a never-played favourite) fixed in `418921e` and `e92408f`,
  answered inline.

## 2026-11-26 — #444 image scan cleared (#448, `a1c5cfa`)

- The gate's Trivy image scan blocked every merge on two Debian findings.
  CVE-2026-124851 (libzstd1) was fixed in Debian but the cached `apt-get upgrade` layer never
  saw it: new build argument `APT_UPGRADE_DATE` renews that layer once per day (gate,
  `make staging-up`, homelab build command, Pi `build-image.sh`).
- **Decision** (owner, 2026-11-26): dedicated PR first, 410 / 500; CVE-2026-107494 (OpenSSL, no
  fixed package) waived in `.trivyignore.yaml`, scoped to `libssl3t64` and
  `openssl-provider-legacy`, expiring 2026-12-22, re-check in #116.
- Adversarial review in two rounds (round 1: 1 Must, 4 Should, fixed in `60e5983`). `just gate`
  green and attested on `60e5983`: SonarQube passed, image scan 0 finding.
- Process slip: merged before the one hosted review comment had its inline reply; answered
  after the merge, fix tracked in #449. Follow-ups: #449, #450.
- Gate gotcha confirmed: a diff in `DISCOVERY_PATHS` needs `SIXLABORS_LICENSE_FILE`, which the
  `ci-runner` hook refuses; that gate runs from the main session in the background.

## 2026-11-23 — #396 redesign UX structure: personas, scope, flows, screen inventory

- Merged: PR #430 `3709f5f`.
- Phase 2 of epic #401, branch `docs/396-ux-personas-flows-inventory`. Personas
  `docs/requirements/06-personas.md` (owner interviewed, child, occasional relative; evidence
  levels; age band only), MoSCoW `07-redesign-moscow.md`, use cases UC35–UC39 and four activity
  diagrams in `diagrams/redesign/`, screen inventory `specs/redesign-screen-inventory.md` (S01–S19,
  phone remote R1–R3, cross-cutting states X1–X8, flows F1–F19), information architecture spec
  with the card sort kit and tree test tasks.
- **Decisions** (owner, 2026-11-23): plan v3; personas provisional until #420; Must share 66 %
  accepted; ADR-0040 trailers, option D local first and remote handed off (400 / 500, closes
  #413); ADR-0041 own paths per view and title (410 / 500), amending ADR-0004 § 4, ADR-0024 and
  ADR-0025; card sort protocol A on paper (460 / 500); card sort and tree test a week apart;
  inventory content validated; PR now, household research split into #429.
- Adversarial review in four rounds (round 1: 4 Must, 12 Should). ADRs renumbered from
  0038 / 0039 because branch #315 holds ADR-0038; ADR-0041 totals corrected (B 425 → 410).
- Follow-ups: #422, #423, #424, #425, #428, #429.

## 2026-11-23 — `main` `0ea7da6` deployed to Pi staging (#427)

- First deploy of a merged revision to the isolated `popcorntv-pi-staging` project; owner-run,
  guided one command at a time. Before: `just gate` green and attested on `0ea7da6`; local
  rehearsal `make staging-up` healthy, `make check-not-found` all ok, public-surface QA pass
  (no Must or Should).
- Build: Git archive SHA-256 `bab6960a…b72f584` verified on the Pi, native ARM64 image
  `sha256:fbc41ec88e72…44651` (`build-image.sh` checks platform, revision, `APP_VERSION`),
  Trivy 0.76.0 with `.trivyignore.yaml`: 0 HIGH or CRITICAL. `start.sh` passed the storage,
  Caddyfile, Tailnet and image-identity guards; app and Caddy healthy.
- It replaced the #315 trial image `a5ebc7e6`. That image was built from local, unpushed branches of epic #306; none of #310–#315 or #328 is merged (owner decision: deploy `main`, resume #306 in its own chat). Data kept.
- Checks: HTTPS through the staging CA (`27:95:AF…8B:A3`), `/api/health` 200, not-found
  matrix 27 / 27. API as `qa-owner`:
  - `/version` is `0ea7da6962b8`.
  - Direct play answers 206.
  - HLS: playlist and a valid MPEG-TS first segment.
  - Audio track switch and WebVTT subtitles work.
  - Discover lists and watch providers (FR) answer.
  - The title link refuses `javascript:`.
  - Notifications, wishlist and owner routes answer, and a call after sign-out gets 401.
  - UI in the owner's browser: track language names (#373), the notification panel closes on Escape and on an outside press (#375), subtitles show, no console error.
  - Narrow widths were not replayed by hand; the gate's Playwright reflow test covers them.
- Finding #426: Discover search took 16–36 s and the first trending call 7.5 s. Every TMDB
  call, posters included, shares one server-wide queue (ADR-0003 § 5), so a search waits
  behind the poster downloads. The Pi reaches TMDB in 0.6–1.4 s. Observation: direct play
  starts about 11 s after Play on the Pi; the cause is not confirmed.
- Pi cleanup: about 28 MB of finished #315 temporary folders and old transfer archives removed.
  The #306 trial artefacts are kept for the #306 chat to sort: retrieval volume (21 GB),
  offline scan (1.9 GB), images `a5ebc7e6`, `9655dcb1` and gluetun.

## 2026-11-23 — Gate unblocked, Penpot spike merged (PR #414, PR #408)

- PR #414 (`a9e27d9`, closes #409): new upstream HIGH findings had turned `just gate` red on
  every pull request. CVE-2026-124709 (OpenSSL QUIC server DoS, no Debian fix) is waived on
  `libssl3t64` and `openssl-provider-legacy` until 2026-12-22 (only apt links the system libssl;
  Node bundles its own OpenSSL); the deadline is tracked on #116. CVE-2026-86144 (libxml2, fixed
  upstream) is cleared by repinning Prowlarr to `nightly-3.1.0.5792-ls31` and the Radarr runtime
  base to `nightly-7.1.0.10947-ls36`; the Radarr 7.0.3 source build is unchanged. Owner decisions
  2026-11-22: dedicated PR with a dated waiver, Prowlarr bump in the same PR, base repin over an
  `apk upgrade`. Adversarial review in three rounds; gate green and attested on `21889f1`,
  including the licensed Radarr rebuild and the real-container discovery journey.
- PR #408 (`fd92e01`, closes #393): the Penpot spike below, gate green and attested on `6b62a2a`.
- Gotchas: the attestation refuses an untracked file in the worktree (`/.claude/` now in
  `.git/info/exclude`); a diff touching `DISCOVERY_PATHS` needs `SIXLABORS_LICENSE_FILE`, which
  the `ci-runner` hook refuses, so that gate runs from the main session.
- Follow-up: #410 (rebuilt Radarr reports the base `packageVersion`).

## 2026-11-22 — #395 redesign framing: brief, benchmark, player audit

- Phase 1 of epic #401. Brief `docs/requirements/04-redesign-brief.md` (goals G1–G9 with
  baselines and targets, devices including a TV browser, input modes, decisions D1–D5),
  benchmark `docs/architecture/specs/redesign-benchmark.md` (Netflix, Apple TV, Plex,
  Jellyfin, Infuse; written findings and links only), player audit
  `docs/architecture/qa/2026-11-22-ui-review-player.md` (21 / 40, one Must: Space closes
  the player because focus opens on Close).
- **Decisions** (owner, 2026-11-22): documents placed by MCDA (A 460 / B 440 / C 230);
  brief validated with D1 TV-ready responsive (420), D2 dark only (460), D3 French and
  English per profile (410). D4 trailers (owner request in the #395 comment) stays
  open for its own ADR: TMDB trailers are YouTube / Vimeo, ADR-0029 keeps third-party
  streams out.
- **2026-11-23, refined plan** (owner-validated, #395 / #401): Double Diamond with the
  ISO 9241-210 loop, written owner validation per phase, NFRs in the brief, JTBD discovery
  interviews, traceability started. Brief back to *proposed* until the interviews are done;
  NFR-11–15 added (WCAG 2.2 AA, Core Web Vitals, 150 kB gzip initial JS against a 90.5 kB
  baseline, no third-party request at run time, TV safe margin and 28 px body).
- **Discovery interview P1** (owner, written, 2026-11-23): job stories J1–J8 in
  `docs/requirements/05-discovery-interviews.md`; phone as remote is the top wish; choosing
  takes 10–20 min; trailers on request only; children's profile with a per-title owner
  override. P2 and P3 pending, run by the owner.
- **Decision D6** (owner, 2026-11-23): thin Android TV app plus a phone remote paired
  through the PopCornTV server, B 420 / D (B + Cast) 380 / C Cast 300 / A TV browser 295;
  reverses the 2026-11-08 brainstorm order in #202. Filed #417 (Android TV shell), #418
  (phone remote), #419 (home-automation scene); J8 added to #316, J2 to #160, D6 to #202.
- Traceability matrix: new *Redesign (epic #401)* section, all rows draft.
- **Phase 1 validation** (owner, 2026-11-23): brief accepted on the P1 interview, closing
  #395 (A 420 / B keep #395 open 390 / C wait for P2–P3 320); interviews P2 and P3 move to
  #420 and may amend the brief.
## 2026-11-21 — Penpot adoption spike (#393)

- Phase 0b of the redesign epic #401. On the local Penpot 2.19.3, the poster card and its five
  states were drawn through the official MCP server, exported (PNG faithful; SVG depends on the
  local font) and backed up (database dump and assets archive, restore tested on the 2026-11-20
  backup). Only the frontend publishes a port, on loopback.
- 26 of the 75 CSS tokens were mirrored in a Penpot set and bound to shapes; Penpot cannot hold
  `rem`, composed gradients, motion tokens or media-query variants.
- **Decisions** ([ADR-0037](docs/architecture/decisions/0037-penpot-design-tool-and-token-direction.md)):
  the owner chose the official MCP server as the drawing method (2026-11-20) and `tokens.css` as
  the token source, Penpot mirroring it (2026-11-21). On 2026-11-21 the owner also accepted: version pinned to 2.19.3,
  a backup at the end of every design brick and before every upgrade, an MCP key regenerated with
  a 90-day expiry (owner action, pending), and ADR-0004 moved to accepted as the baseline.
- Follow-ups: #406 (unused `enable-prepl-server` flag), #407 (token mirror procedure, export
  limits).

## 2026-11-20 — #378 UI audit baseline and redesign backlog

- Baseline UI audit of the whole web player at `e02ee78` (19 screens at 390 / 768 / 1440,
  API mocked): 25 / 40 on eight scored dimensions, no Must, nine Should, five Nice, two
  to confirm on local staging. Report and 12 screenshots:
  `docs/architecture/qa/2026-11-20-ui-review-web.md`. Not run: the player, real artwork,
  Firefox / WebKit, a touch device, a screen reader.
- **Decisions** (owner, 2026-11-20): the front end is redesigned in full; the design is
  drawn and tracked in the self-hosted Penpot, not Figma; two or three art directions are
  explored (one evolves "velvet house") before one is chosen by MCDA. Plan in nine bricks,
  owner validation at the end of each phase.
- **Backlog** on Project #71: epic #401; bricks #378 (this one), #393 Penpot adoption,
  #394 quick wins and visual baselines, #395 framing, #396 UX structure, #397 art
  direction, #398 wireframes, #399 design system and mockups, #400 implementation;
  findings 1–14 as #379–#392. Overlapping #170, #171, #261, #265, #297 go with the quick
  wins; #243 and #303 stay independent.
- An empty Penpot project "PopCornTV" exists on the local instance (2.19.3); its volumes
  have no backup yet (#393).

## 2026-11-18 — Local discovery qualification (PR #351)

- PR #351 on `feat/327-local-discovery` provisions private, initially empty Prowlarr
  and Radarr services behind verified loopback ingress. It verifies authentication,
  installation ownership, effective networks, immutable image scan identities and
  publication withdrawal. Discovery preflight refusals now attempt an owned-service
  stop before returning the original error.
- Responsibility refactors in `2f7e593` and `5e84f37` separate credential validation,
  configuration, provenance/scanning and effective network/binding checks. Independent
  source and architecture reviews found no remaining Must or Should. The complete L1
  on `5e84f37` passed: 45 infrastructure, 125 Python, 11 dependency-controller and 1,447
  application tests, with real FFmpeg, 94.30% Python coverage and no skipped tests.
- Preserved unsuccessful full-gate evidence: `e432866` passed the rebuilt discovery
  images and fresh real-container journey, then failed on 33 Sonar findings. Refactoring
  reduced this to eight individually reviewed findings; later L2 steps were not reached
  in that failed run. The later full gate on `5787bd5` passed all 30 steps: fresh
  real-container acceptance, SonarQube, two API-stubbed browser journeys, production
  image build/scans and SBOM. Its exact-SHA signature verification passed. The xUnit
  build target reused cache and is not a fresh two-test execution in that run.
- **Decisions**: the owner approved the local-scope Sonar dispositions on 2026-11-18:
  seven accepted findings and one return-type false positive. Refinement work remains
  open in #352, alongside #349. The decision changes no scanner rules or test thresholds;
  the complete signed gate remains mandatory. Existing local transport/toolchain trust
  must be reassessed before widening exposure. The separate bounded picomatch correction
  expires exclusively on 2026-12-01; see `SECURITY.md`.
- Incremental commits and tracked handoff records preserve verified work across sessions.
  The owner's requested future FULL staging checklist is linked from the QA ledger;
  it covers all applicable domains and preserves NOT TESTED/blocked cases. Adding it
  and this final evidence moves the head, which requires a new published-head gate.
  No Raspberry Pi deployment is authorized by this qualification. A project checkpoint
  follows #351 before the next functional task.
- The first L1 on checklist commit `0f3042b` failed two server timing checks under
  a heavily loaded host (#353). Preserved the red run and isolated diagnostics. Bounded
  only synthetic FFmpeg codec/filter threads, retaining real B-frame/GOP/audio fixtures
  and every assertion/deadline. The owner confirmed concurrent sessions and changed to
  performance power mode; the unchanged 501-title boundary then passed in isolation.
  These diagnostics do not replace a fresh successful complete qualification.

## 2026-11-14 — Signed local gate adoption (PR #340, `6a3c4ac`)

- Squash-merged `ci/329-signed-local-gate` through `mise x -- just merge 340` after a real
  verified attestation on `e7e555e`. Locked just/mise/Lefthook recipes replace six disabled
  hosted workflows; gate/merge share an OS lock and enforce trusted-main SSH signatures,
  canonical host/repository/SHA and successful exact-head status.
- Final gate: 22 logged checks, zero nonzero exits, 138.04 seconds of check time; 1,447
  application tests with real FFmpeg, 37 infrastructure tests and two API-stubbed Chromium
  smokes passed without skips. SonarQube, SAST, OSV, secrets, image/config/source scans,
  production image build and SPDX SBOM passed. Sonar unresolved inventory remains zero.
- The clean-shell pre-push passed in 93.56 seconds. Independent code and test-pertinence
  reviews plus correction verification found Must 0 / Should 0. The optional automatic
  review was quota-limited; no actual code finding or inline thread was left unanswered.
- Kept the failed `d748f1d` gate as evidence. #339 removes an existing test fixture's request
  ordering deadlock and adds forced reversed admission; isolated mutations prove both that
  regression and the admission-limit assertion. No production extraction change, raised
  timeout, retry or failing-check waiver. #335 resolves two dependency findings and #338
  excludes local agent worktrees from container scope. All four issues closed with #340.
- No deployment or release. The squash commit has no gate attestation yet; a later authorized
  deployment requires its own main-head gate. Reported progress before any next functional
  brick remains approximately 60% overall and three of ten initial bricks (30%). #327 is next;
  #336/#337 have an exit before #315 A. Reusable lessons are tracked in agents-skills #485.

## 2026-11-14 — Publish signed gate closeout

- The accompanying documentation-only follow-up on `docs/329-merge-log` publishes #340's
  actual merge identity, verified QA results and implemented traceability. It changes no
  runtime or deployment behavior and remains subject to the same signed merge gate.

## 2026-11-14 — Signed gate trust bootstrap (PR #334, `feb0621`)

- Squash-merged `ci/329-local-gate-bootstrap` after owner acceptance of option A and its
  weights: reuse the existing primary SSH public identity for local gate signing. Main now
  holds the allowed signer; private key material was neither copied nor committed.
- Accepted the protocol, sequence, traceability and 15 designed cases. Independent design
  and fresh pre-push reviews corrected local merge/rerun locking, pending-publication failure
  semantics and accepted-status wording; final verification found Must 0 / Should 0.
- Checked head `7b9f58a`: 1,446 tests passed with real FFmpeg and maxWorkers=4, zero skipped;
  types/lint/format/build, two API-stubbed Chromium smokes, Gitleaks, Semgrep and local
  SonarQube passed. The optional automatic review reported its usage limit; it supplied no
  code findings and was not treated as a required local gate.
- Used the existing owner-authorized absent-attestation bootstrap exception; no failed check
  was waived. No runtime verifier, deployment or acquisition feature is delivered by #334.
  #329 stays open for the executable gate, tests and signed verification.
- Reported progress before implementation: approximately 60% overall and three of ten initial
  functional bricks (30%). This merge also publishes the previous #333 journal entry.

## 2026-11-13 — Parser suffix complexity (PR #333, `74a7807`)

- Characterized the actual legacy parser against fixed commit `5bfeffb` on controlled
  matching/nonmatching suffix inputs. Current callers are filesystem-derived scanner paths;
  no arbitrary-text HTTP parser endpoint or demonstrated remote exploit was identified.
- Replaced repeated suffix retries with one backward scan after unchanged normalization.
  Added literal Unicode/boundary/metadata cases and a frozen-parser equivalence/benchmark
  harness with source fingerprints, observable results and no flaky timing thresholds.
- Independent test pertinence review resolved two Should items and removed a redundant
  sweep; final test review found Must 0 / Should 0. Final measurements and gate results are
  recorded separately in `docs/architecture/review-local.md` after source freeze.
- The change also publishes the prepared #332 merge log. No deployment or service write.
- Squash-merged PR #333 from `perf/330-parser-separator-scan` after independent test,
  code, artifact and report reviews found Must 0 / Should 0. Source/evidence `9ea9164`,
  final report-only publication `6e888b0`. The optional configured automatic review completed
  without findings. Merge used the existing owner-authorized missing-attestation exception
  tracked in #329; no failing local check was waived.
- Final bounded gate: 1,446 application tests with real FFmpeg and zero skips, 22,236 separate
  deterministic parser comparisons, two Chromium smoke journeys, SonarQube/Semgrep/secrets
  scans and typecheck/lint/format/build passed. Sonar unresolved-issue inventory is now zero.
  The first default-worker FFmpeg timeout remains failed evidence; maxWorkers=4 passed the
  full unchanged suite without skips, raised timeouts or retry flags. #329 owns formal runner
  resource stability and signed attestation before #315 A.
- Reported progress before the next brick remains approximately 60% overall and three of ten
  initial functional bricks (30%); this is maintenance, not a delivered acquisition feature.
  #330 is closed; #329 is next. Reusable testing lessons are tracked in agents-skills #466.

## 2026-11-13 — Legacy server maintainability (PR #332, `5bfeffb`)

- Replaced five final-element array accesses with `at`, used code-point lookup in the
  ASCII-only part-letter branch, and removed the unnecessary promise wrapper from library
  listing. The synchronous Fastify return contract was verified against the installed runtime.
- Added meaningful empty-path and part-letter boundary cases; the existing parser/listing
  regression suites remain authoritative. Independent review found Must 0 / Should 0.
  Final checked-head measurements are recorded in `docs/architecture/review-local.md`.
- Squash-merged PR #332 from `refactor/331-legacy-sonar-findings` after the owner-authorized
  green local gate: 1,408 tests passed with zero skips, two Chromium smoke journeys,
  typecheck/lint/format/build, SonarQube, Semgrep and secrets scan all passed. Checked source
  `05ba727`; report-only publication `37746ef`. The configured optional automatic review
  completed without findings. Missing signed attestation remains bounded by #329; no failing
  local check was waived and no deployment occurred.
- Sonar's unresolved issue inventory now contains only S8786 (#330); all seven #331 findings
  are resolved. #331 is closed and #330 is next. Reported progress before the next brick stays
  approximately 60% overall and three of ten initial functional bricks (30%); maintenance
  completion is not counted as a new product feature.
- Kept the separate parser-complexity investigation #330 out of this maintenance change.
  This PR also publishes the prepared #326 merge log, preserving the per-merge audit trail.

## 2026-11-13 — Durable wishlist requests (PR #326, `84ad5b9`)

- The owner accepted the concrete request contract before coding. Added transactional shared
  demand/private interests, migration backfill and guarded uncertain-attempt persistence.
  Provider IO remains #310; no acquisition or deployment was performed.
- Adversarial review corrected stale local evidence after retirement; both retirement and
  resolution invalidation now commit together. Design and runtime fix verification ended
  with Must 0 / Should 0. Squash-merged PR #326 from `feat/309-automatic-preparation`
  under the owner's authorization after green local CI; #309 is complete.
- Final checked source `5794112`, report-only publication `3c7b27b`: 1,401 application
  tests passed with real FFmpeg enabled and zero skips; the request repository has 100%
  line/function/branch coverage. Typecheck, lint/log audit, formatting, production build,
  two Chromium smoke journeys, SonarQube, Semgrep and redacted secrets scans passed.
  Browser API responses were stubbed; actual provider proofs remain #310/#311.
- First local Semgrep baseline: seven pre-existing audit matches, all verified false positives
  (six Fastify JSON replies, one digest-basename artwork route). Added only exact-rule inline
  annotations with reasons. Engine is digest-pinned; named registry rules are fetched at run
  time. Triage and decision are in `docs/architecture/qa/2026-11-13-issue-309-implementation.md`.
- Authorized local/Pi inventory found no matching acquisition containers or systemd units;
  no service was installed/restarted and no credential-bearing configuration was read.
  First real trial is a film. #327/#328 track local discovery and VPN-isolated retrieval
  provisioning. The live local/Pi versions remain older because no deployment occurred.
- Missing signed-gate/hosted statuses used the existing owner-approved local-green merge
  exception; no failing local check was waived. #329 must remove that workflow debt before
  #315 A. Historical parser complexity #330 has the same exit milestone; minor server debt
  #331 is next. Lessons are tracked in agents-skills #450/#451, not left only in chat.
- Reported progress before the next brick: approximately 60% overall (uncertain estimate),
  three of ten initial wishlist bricks complete (30% by count, not weighted effort).
  Newly discovered infrastructure prerequisites and bounded debt are tracked additionally.

## 2026-11-13 — Progressive recovery feasibility (PR #324, `2b60b1c`)

- Squash-merged PR #324 from `test/308-adaptive-wishlist-feasibility`; #308 is complete.
  Accepted ADR-0034 option A for bounded qBittorrent/hash-reader construction, preserving
  multiple-indexer requirements (#310) and a later secondary backend (#325).
- Validated isolated synthetic recovery, verified piece reads, slow full-file gating,
  controlled restart, immutable file rename and browser playback with French tracks.
  These are feasibility experiments; automatic product preparation, real arr import and
  Pi capacity validation remain future work.
- Final local checks on `2b6d99e`: 1,363 application tests, 61 experimental tests and two
  Chromium smoke journeys passed without skips; typecheck, lint, formatting, build,
  SonarQube and secrets scans passed. Report-only publication: `8a50461`.
- Independent adversarial review and correction verification found no remaining Must/Should
  findings. A PR review exposed a late completion-observer false success; the fix has a
  failing-before/passing-after regression and an inline response.
- The owner explicitly authorized merge after green local CI. `MERGE_GATE_WAIVER` references
  #308 for the absent signed gate/hosted statuses; no failing local check was waived.
  No deployment occurred. Epic #306 now records two of ten initial bricks complete;
  child-account policy #316 is the next prerequisite.

- Subsequent owner decision: prioritize a real complete-file trial before progressive playback.
  #306 now orders #309/#310/#311, complete-file #314 and first #315, then #312/#313,
  progressive #314, deferred child policy #316 and final #315. Proposed #309 persistence
  contract and 21 planned cases await owner conception validation; no runtime code changed.

## 2026-11-12 — Adaptive wishlist design baseline (PR #317, `82f3fee`)

- Squash-merged PR #317 from `docs/307-adaptive-wishlist-lifecycle` after the owner's explicit
  authorization. Added the #307 lifecycle dossier and recorded per-episode notices, original
  and French audio with French subtitles, automatic user requests and child invitation scope
  (#316). Backend feasibility and parental defaults remain explicit future work.
- Local checks passed: typing, lint/log coverage, formatting, production builds, 1,356 tests
  (7 skipped), coverage thresholds, redacted full-history Gitleaks and SonarQube. The two
  Chromium smoke cases also passed against the production build before merge, supplementing
  the development-server run recorded in the original report.
- Independent review found two documentation Should items (MCDA arithmetic/table continuity),
  fixed in `54950da` and verified with push gate open. Targeted worktree-ignore and UTC-offset
  fixes unblocked local checks. No hosted review/CI was requested and no deployment occurred.
- Merge mechanism: repository has no signed attestation script; the explicit owner-approved
  local-CI merge used `MERGE_GATE_WAIVER` referencing #307, not an admin override or red-check bypass.
- Started #308 on `test/308-adaptive-wishlist-feasibility`: primary-source capability study and
  proposed isolated experiment only; no backend adoption, installation or real acquisition.

## 2026-11-12 — TMDB QA pass on local staging (`8c1ea1f`), #300 closed

- #300: the shared TMDB Read Access Token (the one in the Pi's `popcorntv.env`) is now in the
  gitignored `.env.staging`; local staging reaches TMDB. QA runs on local staging only — the
  2026-11-08 plan to QA Discover on the Pi is withdrawn (the Pi keeps its post-deploy smoke).
- Level pass replaying the cases blocked on 2026-11-11, report
  `docs/architecture/qa/2026-11-12-tmdb-pass-staging.md`, 15 cases: Pass 8, Fail 3, Not tested 4 (outbound-link checks of #184 and #278, no-key half of #277 case 6, #277 case 8);
  Must 0, Should 1 (#302 dotted show folders parsed as "Season 01"), Nice 2 (#303 title-link
  focus and field attributes, #304 "could not be reached" shown when TMDB is not configured).
- Verified: #166 live search, #257 warm lists, #184 where to watch, #277 cases 1–4 and 7,
  #278 UI 1 and 2, #172 cast line, #179 TMDB unreachable. Root cause of #258 (TMDB year 2024
  against 2021 in the file name) and a reproduction of #259 added to those issues.
- Not tested: #277 case 8 (no pre-0009 database), screen reader; provider changes simulated in
  the database. Generated test clips kept in `./media` (gitignored) for later passes.

## 2026-11-11 — Full QA pass on local staging (`1088e1a`)

- Level full on `make staging-up` (production image of `1088e1a`), report
  `docs/architecture/qa/2026-11-11-full-pass-staging.md`, 54 checks: Pass 40, Fail 7, Mixed 2,
  Not tested 5; Must 0, Should 3 (#293, #294, #296), Nice 6 (#295, #297, #298, #299, #170, #171
  still reproducing). Each defect issue embeds its screenshot.
- Verified: replays #164–#176, #118 all four containers played (seek, resume), #277 case 5,
  #278 API, SEC-01…SEC-11, both rate-limit buckets burst and recovered, Lighthouse sign-in
  100/100/100/90, responsive, Firefox, WebKit, dark, keyboard.
- Blocked: every TMDB-dependent case (placeholder staging key, #300) — #184, #257, #277,
  #278 UI, #166; screen reader and password manager not tested.
- Verdict: no blocker for a Pi deploy of `1088e1a` (Caddyfile copy for #177, then smoke the
  TMDB features on the Pi).

## 2026-11-11 — #253 closed as not planned, carry-over scope pinned (PR #291 merged, `999557a`)

- Decision (owner, MCDA A 450 / namespace the key anyway 350 / close only 380): #253 is not a
  bug. Carry-over compares rows of one library only, the TMDB lookup kind comes from the
  immutable `library.kind`, so movie and TV ids never meet. A scanner test pins the invariant
  (fails when targets come from every library); `identity.ts` documents it.
- Adversarial round 1: Must 0, Should 2 (mutation proof, unguarded fixture) fixed; round 2 open.
  Gate: server 814, web 484, shared 57, coverage server 97 % / web 99 % / shared 100 %, gitleaks
  clean, e2e 2/2, SonarQube PASSED. Codex hit its quota (no findings).
- Follow-up #290: extras of one show share the folder's TMDB key and can swap progress.

## 2026-11-10 — #278 personal title link (PR #286 merged, `ff17cc3`)

- Decision ADR-0031: D1 A (445/500) a `title_links` table keyed by `(kind, tmdb_id)`, shared
  by library and Discover (C, every title, wins only if coverage weighs > 52); D2 A (460/500)
  owner-only writes, shown to every signed-in viewer (per-profile B wins if personal fit > 41).
- `GET /title-links/:kind/:tmdbId` → `{ url, editable }`, `PUT | DELETE` owner; shared
  `normaliseTitleLink` (http(s), host, no credentials, ≤ 2048), re-checked by the web; web
  `TitleLink` opens it with `noopener noreferrer`; never fetched nor logged by the server.
- Adversarial round 1: Must 0, Should 3 (error kinds, tests reaching real fetch, mount untested),
  Nice 10, all fixed but the ambient `whatwg-url.d.ts` (kept, agreed); round 2 open. SonarQube
  first failed on a deprecated `FormEvent`, fixed, PASSED. Gate: server 813, web 484, shared 57,
  coverage server 97 % / web 99 %, gitleaks clean, e2e 2/2, staging smoke OK. Codex review hit
  its quota (no findings). Owner waiver: doc coverage counter absent; signed-in QA deferred.

## 2026-11-10 — #277 wishlist availability notifications (PR #283 merged, `ee9681d`)

- Decision ADR-0030 (option A, 420/500): in-app notifications only (table + header bell, polled
  every 5 min); Web Push (315) wins only if "reach with the app closed" weighs ≥ 40.
- Per-profile "my providers" (`profile_providers`, "Mine" toggle in Where to watch, flatrate /
  free / ads only); `WISHLIST_CHECK_INTERVAL_MIN` (default 60, `0` off) runs a serial check
  through the shared providers `StaleCache.getFresh` (≤ 1 TMDB call per title a day, newest
  500 titles); first look is a baseline, `seen` saved before notifying, migration 0009
  baselines existing rows; notifications purged after 90 days. Shared `startSerialTimer`.
- Adversarial round 1: Must 1 (no Play from a notification sheet), Should 5, Nice 6, all
  fixed; round 2 open, 2 of 3 Nice fixed. Gate: server 794, web 468, shared 45, coverage server
  97 % / web 98.6 %, SonarQube PASSED (S3776 fixed), gitleaks clean, e2e 2/2, staging smoke OK.
  Owner waiver: doc coverage counter absent; signed-in QA deferred.

## 2026-11-10 — #184 where to watch in France (PR #281 merged, `7d17bff`)

- Decision ADR-0029 (option A, 450/500): every French legal offer (TMDB watch providers,
  JustWatch data, credited) opens the TMDB watch page in a new tab, `noopener noreferrer`;
  TMDB has no per-provider deep link. Link pinned to `https://www.themoviedb.org`, no safe
  link → no offer. No third-party stream is ever fetched, proxied or played.
- `GET /discover/:kind/:tmdbId/providers` (FR only, 24 h fresh then stale-while-refresh, 500
  titles LRU through a new `StaleCache`, now shared with the Discover lists), `GET
  /discover/logo/:file` at w92 for issued paths only; web `WhereToWatch` in `TitleSheet` and
  `DetailDialog`. Offers carry `providerId` for #277.
- Adversarial round 1: Must 3 (logging catalog, component diagram, CLAUDE.md stale), Should 5,
  Nice 6, all fixed; round 2 open. Gate: server 748, web 449, coverage server 97.08 % / web
  98.41 %, SonarQube PASSED (one optional-chain issue fixed), gitleaks clean, e2e 2/2, build
  and staging smoke OK. Not run, owner waiver: doc coverage counter absent, `FFMPEG_IT` n/a,
  signed-in QA with real TMDB deferred (QA matrix cases). Codex out of quota. Follow-ups #279,
  #280.

## 2026-11-10 — #118 FFmpeg and ffprobe input confined to local container files (PR #275 merged, `6366074`)

- Decision ADR-0028 (option B, 430/500; the chat grid had totals off by 10, corrected in
  review, ranking unchanged): `localInputArgs()` puts `-protocol_whitelist file` and
  `-format_whitelist matroska,mov,avi,mpegts` before the `-i` of the four calls (scan probe,
  HLS transcode, keyframe probe, subtitle extraction). Closes a crafted `.mkv` concat list
  reading sibling files and the demuxer CVE surface of #110; HLS / DASH network fetches were
  already refused by FFmpeg 8 / 9 defaults.
- Adversarial round 1: Must 1 (crafted-file tests passed without the fix) → sibling concat
  with a protocol-only control, assertions on "Format not on whitelist"; round 2 open, two
  Should fixed. Gate: server 733 with `FFMPEG_IT=1`, web 440, e2e 2/2 (run just after the
  merge), coverage server 96.96 %, SonarQube PASSED, gitleaks clean, staging smoke OK; doc
  coverage counter absent, merged on the owner's explicit waiver. Codex out of quota.

## 2026-11-10 — #257 fresh-load timing, Discover lists warm and stale (PR #269 merged, `4ae86cf`)

- Measured: local staging cold start answers `/health` in 1.4 s (scheduled scan never runs
  at start); the Pi log since the container start (12:46Z) holds no slow home call, only
  four `GET /discover` at 4.3–6.2 s (TMDB, memo expired). Disk-sleep hypothesis (SQLite
  session slide on the HDD) refuted by those logs. The home delay seen earlier stays
  unexplained (old container log gone); QA deploy step 2 records the slowest `/api` call.
- Decision ADR-0027 (option C, 430/500 after the owner kept a rescored grid; a first
  scoring had a totals error, corrected in chat): stale list served while one shared call
  refreshes it, four lists warmed on `onReady`, no maximum age; ADR-0020 amended.
- Adversarial round 1: Must 4 (stale 15-minute copies in CLAUDE.md, spec R9 / 1a, ADR-0020,
  an unrunnable QA step) → verify round open. Gate: server 712, e2e 2/2, build, gitleaks,
  SonarQube new coverage 94.9 %; `pnpm coverage` red on a pre-existing web flake under the
  parallel run (#273), merged on the owner's explicit yes. Codex out of quota. Follow-ups
  #270 (ADR index), #271 (visibility rule), #273.

## 2026-11-10 — #264 spilled popcorn on the 404 page (PR #266 merged, `0b9fdc8`)

- Owner request: a fun popcorn illustration on the static 404. Inline `aria-hidden` SVG
  (striped box on the floor, scattered kernels, four hopping), CSS-only motion, no script.
- Adversarial round 1 Must: infinite loops break WCAG 2.2.2 on a page that cannot offer a
  pause; every animation is now finite and stops by 4.8 s, off under reduced motion. New
  tokens `--color-popcorn`, `--color-popcorn-butter`, `--duration-hop`, `--hop`;
  `not-found.test.ts` guards no script / inline style, `aria-hidden`, finite motion
  (`vite.config.ts` keeps `not-found.css` readable in Vitest).
- Gate: tests, coverage (web 98.9 %), build, e2e 2/2, gitleaks, SonarQube passed after two
  pre-existing #176 smells in `collapseCopies` were cleared (S6606, S6959, no behaviour
  change). Gotcha: `sonar-scanner` needs `-Dsonar.host.url=http://localhost:9000`, else it
  hits SonarCloud and answers 403. Codex out of credit. Follow-ups #265 (hero Ken Burns
  loop, WCAG 2.2.2), #267 (`titleKey` fallback test).

## 2026-11-10 — #262 QA pass on the Pi (image `11b2edd`)

- Owner decision: the Pi is the test target (tailnet-only, owner-only); no staging split.
- Report `docs/architecture/qa/2026-11-10-full-pass-pi.md`: #165–#169 and #172–#176 verified on the Pi (#170, #171 still open);
  SEC-01…06, 08–10 pass. Findings: #256 bb-homelab Caddyfile not synced (#177 not live,
  19 / 26 not-found lines fail), #257 15–20 s fresh-load "Loading…" not reproduced warm
  (catalog ~1.1 s; Discover cold lists 4.4–6.5 s), #258 Sprite Fright unmatched, #259 no
  French synopsis fallback, #260 subtitle labels as ISO codes, #261 pink avatar ≈ red.
- `qa-matrix.md` gains the Pi replay table and deploy parity / data checks.

## 2026-11-09 — #176 duplicate titles collapsed (PR #251 merged, `8459e28`)

- QA FON-11: a film in two libraries showed two identical posters. ADR-0026, MCDA option
  A (owner, 410/500 over label B 335 and server dedup C 310): pure `titleKey` /
  `collapseCopies` in the web catalog, spec `duplicate-titles.md`.
- Key: TMDB id in the library's movie / TV namespace + part, else kind + folded title +
  year + part; series never collapsed. The card is the first copy in library order (stable
  focus); the most recently saved copy drives progress, mark, Continue watching and the
  dialog's first copy. `loadCatalog` returns `{ libraries, media }`; Copy select in
  `DetailDialog` (path added when copies share a library, audio reset on switch).
- Full local gate green (web coverage 98.9 %, e2e 2/2, gitleaks); adversarial round 1:
  4 Must fixed, round 2 open. Codex out of credit. Pre-existing follow-ups noted: server
  `identityKeys` lacks the movie / TV namespace; wishlist `mediaId` pick unordered.

## 2026-11-09 — #248 history-layer test flake (PR #249 merged, `35390bb`)

- Cause: the `back()` helper waited a fixed 20 ms. jsdom fires `popstate` after two
  `setImmediate` tasks, and the test-setup `close` event follows in a timer, so a ≥ 20 ms
  event-loop stall under coverage asserted too early. A 30 ms stall reproduced it.
- `travel(move)` waits for `popstate`, then one timer, and returns whether it fired. The R4
  test holds the hook's own `history.back()` with a spy, because that assertion exposed a
  3/20 race. Test-only, the hook is unchanged.
- Full local CI green (typecheck, lint, format, coverage, build, e2e, gitleaks, Hadolint,
  Trivy config), 20/20 green under CPU load, adversarial review round 2 open.

## 2026-11-09 — #175 Administration panel polish (PR #246 merged, `72dd19e`)

- UI-06 / USA-06: admin dates read ISO 8601 in the viewer's zone with its offset
  (`2026-11-09 00:34 +01:00`, `Z`), "1 device" / "n devices", `.admin .input` border-box
  (content-box inputs vs border-box selects pushed the Folder / Kind labels down), form
  rows packed left.
- Revoke reset link: MCDA option A (owner, 405/500 over client-only B 395): new
  `Account.resetPending` from `TokenRepository.pendingResetUsers` on `GET /users`; button
  disabled without a link, success notice in an always-mounted live region that takes the
  focus, stale 404 explained, a network failure keeps the shown-once link. Spec auth UC17,
  no ADR.
- Gate green (shared 45, server 706, web 415, e2e, gitleaks), SonarQube passed,
  adversarial review round 2 open (5 Should + 7 Nice fixed). `history-layer.test.tsx`
  flaked once (passed on two reruns). Staging replay pending in
  `docs/architecture/qa/2026-11-09-issue-175-admin-panel-polish.md`.

## 2026-11-09 — #174 readable device name (PR #244 merged, `a86b248`)

- USA-06: the admin device list shows "Chrome on Linux" via the pure web `deviceLabel`,
  the raw User-Agent as a tooltip and as the fallback for an unknown agent; "Unknown
  device" when blank. MCDA option A (owner, 450/500): own regex matcher over bowser (360)
  and ua-parser-js (355, AGPL v2); recorded in the auth spec, no ADR.
- Chromium forks (Edge, Opera incl. iOS `OPT`, Samsung) matched before Chrome; Tizen TVs
  named; linear Safari pattern after Sonar S8786. `04-class` `userAgent: string?`.
- Gate green (web 399 tests, e2e, gitleaks), SonarQube passed, adversarial review round 2
  open (3 Should + 3 Nice fixed; touch devices cannot open the tooltip, accepted).
  Staging replay pending in `docs/architecture/qa/2026-11-09-issue-174-device-label.md`.

## 2026-11-09 — #173 profile picker names: false positive, guarded (PR #241 merged, `9ed16f7`)

- A11Y-02 "MMe" was a reading artefact (most likely `textContent`): the avatar initial has
  been `aria-hidden` since #36 and the computed name is "Me" (existing e2e + unit tests,
  headless Chromium tree). MCDA option A (owner, 475/500): no product change; new
  `ProfilePicker.test.tsx` (happy / sad / edge, mutation-checked), switcher test anchored,
  QA matrix section + ledger cell, report `2026-11-09-issue-173-profile-picker-name.md`.
- Gate green, SonarQube passed, adversarial review: round 1 Must 0, verify found a wrong
  "exact" switcher name (Chromium reads "Me , switch profile"), fixed, gate open.
- Staging replay pending with the UI lot batch. Follow-up spotted: `Avatar` `charAt(0)`
  splits a leading emoji (visual only).

## 2026-11-09 — #172 title dialog actions harmonised (PR #239 merged, `eb3d131`)

- MCDA option A (owner, 450/500): the watched toggle joins `.detail__actions`; the row's
  buttons are `--radius-pill` pills at least `--touch-target` (44 px) high; the close button
  is 44×44 px with the title kept clear of it; one ✕ glyph; the Discover sheet says
  "Cast:" like the library dialog. The alternatives scored 375 (square chips) and 315
  (move only). No ADR.
- Staging replay pending: `docs/architecture/qa/2026-11-09-issue-172-title-dialog-actions.md`.
- Gate: typecheck, lint, format, coverage, build, e2e, gitleaks and SonarQube are all
  green. Adversarial review: 0 Must; 3 Should and 1 Nice fixed and verified. One Nice was
  left open (a ternary in place of two conditions that mean the same thing).

## 2026-11-09 — #168 identity autofill stopped on name and search fields (PR #237 merged, `3d527c2`)

- MCDA option A (owner, 430/500): `autocomplete="off"` and a `name` on the catalog and
  Discover searches, the profile name and the library name, path, rename and
  delete-confirmation fields (PRI-07). The alternatives scored 365 (vendor `data-*`
  opt-outs as well) and 255 (a bogus token). No ADR.
- Credential fields keep `username` / `current-password` / `new-password`, pinned by
  `auth/autocomplete.test.tsx` and `AccountMenu.test.tsx`.
- Closing the issue covers the markup only. Vendor opt-outs are added only if the
  pending staging replay fails (`docs/architecture/qa/2026-11-09-issue-168-identity-autofill.md`).
- Gate: typecheck, lint, format, coverage, build, e2e, gitleaks and SonarQube are all
  green. Adversarial review: 0 Must; 1 Should and 2 Nice fixed and verified. Out of scope:
  one flaky server test (1 failure in 4 runs) and the change-password form, which has no
  username field.

## 2026-11-09 — #167 placeholder contrast raised to 4.5:1 (PR #235 merged, `6fa47e9`)

- MCDA option A (owner, 500/500): one global `::placeholder` rule using
  `--color-text-muted` at `opacity: 1`. The alternatives scored 420 (a dedicated token)
  and 390 (per-class rules, which miss the unclassed inputs). No ADR.
- Ratios (WCAG 2.x): 5.94:1 on `--color-surface-raised` and 6.52:1 on `--color-surface`.
  The user-agent grey was 3.56:1 and 3.91:1 (A11Y-04 in the 2026-11-08 full pass).
- `tokens.test.ts` computes the ratios from `tokens.css`. Vitest keeps that file
  unblanked (`test.css.include`).
- Gate: typecheck, lint, format, coverage, build, e2e, gitleaks and SonarQube are all
  green. Adversarial review: 0 Must; 2 Should fixed and verified. Staging replay pending
  (`docs/architecture/qa/2026-11-09-issue-167-placeholder-contrast.md`).

## 2026-11-09 — #166 Discover search made live (PR #233 merged, `38ff494`)

- MCDA option A (owner, 410/500 vs a Search button 385, debounce plus button 385). The
  Discover search now behaves like the library search.
  - The trimmed query is sent 400 ms after the last keystroke (`SEARCH_DEBOUNCE_MS`), and
    Enter sends it immediately.
  - An unchanged query is not sent again unless its last attempt failed; Enter or the
    next pause then retries it.
  - A blank query is never sent, and nothing is sent while an input method composes.
  - A late answer for an older query is dropped, and Escape clears the field.
  - The #165 `LiveStatus` region is unchanged; each search is announced as it starts and
    as it ends.
  - Spec discover-wishlist R2 is updated. No ADR and no change to the component diagram.
- Tests: 13 new jsdom cases using fake timers and `fireEvent`, because user-event hangs
  under fake timers.
- Gate:
  - The Opus adversarial round 1 raised a Must: Enter did not retry a failed query. It was
    fixed with `sent = null` on failure.
  - It also raised three Shoulds: a false e2e claim in the QA record, the IME debounce,
    and per-search announcements (documented as intentional). The verify round passed.
  - The local gate passed: web 353 tests, `pnpm e2e`, gitleaks and SonarQube.
- QA matrix § #166 has 10 checks. The staging replay is pending
  (`docs/architecture/qa/2026-11-08-issue-166-discover-live-search.md`).

## 2026-11-08 — #165 search results and empty states announced (PR #229 merged, `2f18382`)

- MCDA option B (owner, 435/500 vs immediate per-keystroke 335, live visible heading 260):
  shared `a11y/LiveStatus` polite region (`role="status"`, explicit `aria-live` /
  `aria-atomic`, always mounted) + `useSettledMessage` (500 ms pause, empty clears at
  once). Library: *N results for "…"* / *No match for "…"*; Discover (submit-based, no
  delay): in flight, count, no match, TMDB failure. Loading and empty catalog states keep
  one leading region whose text changes; the welcome keeps its landmark. Specs search
  R3/R4 and discover-wishlist R2, component diagram 03 updated; no ADR.
- Tests: 15 new jsdom cases (fake-timer debounce, singular / plural, blank, cleared,
  failure, region identity); gate green (Sonar PASSED after S6819 ×3 fixed, e2e 2/2,
  gitleaks). `history-layer.test.tsx` flaked once under full-suite load (untouched file).
- Review: Opus adversarial 2 rounds — owner welcome mounted with its text (fixed), missing
  diagram and QA record (added).
- QA: `docs/testing/qa-matrix.md` § Search announcement checks; report
  `docs/architecture/qa/2026-11-08-issue-165-search-announcements.md`, Orca replay pending.
  Follow-up seen: `<output>` messages in AccountMenu / LibrarySection / AdminPanel /
  PlayerDialog mount with their text.

## 2026-11-08 — #164 account menu closes on Escape and outside click (PR #227 merged, `e28c34a`)

- MCDA option A (owner, 480/500 vs `useDismiss` hook 420, `popover` API 205): `AccountMenu`
  adds document `keydown` / `pointerdown` listeners while open. Escape closes it, focus back
  on the summary only when it was inside (search box / poster keep focus), skipped while a
  `dialog[open]` is above (ADR-0024) or during IME composition; pointer-down outside closes
  without swallowing the click; Administration closes it; failed sign-out keeps it open.
  No spec or ADR change.
- Tests: 12 new jsdom cases; gate green (Sonar PASSED, e2e 2/2, gitleaks).
- Review: Opus adversarial 2 rounds — Escape stole focus from the search box (fixed), two QA
  steps described impossible flows (rewritten).
- QA: `docs/testing/qa-matrix.md` § Account menu checks; report
  `docs/architecture/qa/2026-11-08-account-menu-164.md`, staging replay pending (no owner
  credentials).

## 2026-11-08 — #163 library root checked on create (PR #223 merged, `a49457d`)

- MCDA option B (owner, 410/500 vs 400 `invalid_request` 365): `POST /libraries` runs the
  scanner's `realRoot` (existing directory, real path under `MEDIA_ROOT`) → `409
  root_unreadable`, nothing stored; pure `hasControlChar` (C0, DEL, C1) refuses control
  characters in `rootPath` and `name`, create and rename, with 400. `realpath` failures now
  map to `RootUnreadableError` (409, not 500). Spec library-management R2 / 3a / 3c,
  library-scan, add sequence, component notes, ADR-0014 consequence; no new ADR.
- Tests: missing folder, file, link out, dangling link, NUL / newline / tab / DEL / C1,
  trailing slash, NFC / NFD, link inside; gate green (Sonar PASSED, e2e 2/2, gitleaks).
- Review: Opus adversarial 2 rounds — stale 400 rule in library-scan and the add sequence,
  an uncatalogued log event, unmapped `realpath` errors; all fixed.
- QA: staging owner calls not replayed (no test credentials on the staging DB); report
  `docs/architecture/qa/2026-11-08-issue-163-library-root.md`, replay pending in the matrix.
- Follow-ups: bidi / zero-width characters in names; R3 overlap not rechecked after a link
  is retargeted.

## 2026-11-08 — #177 real 404 for unknown paths (PR #221 merged, `714eaa6`)

- MCDA option A (owner, 455/500 vs Fastify serving the web 335, client view 285): both
  Caddyfiles drop `try_files {path} /index.html`; `@missing not file {path} {path}index.html`
  → `error 404`; `handle_errors 404` serves the static `404.html` (second Vite entry, token
  styles); `(popcorntv_headers)` snippet so error routes keep the security headers;
  `@rawApi` on `{http.request.orig_uri.path}` answers `404 {"error":"not_found"}`, `@assets`
  excludes raw `/api` paths. ADR-0025, spec deploy-homelab R3a.
- Tests: `scripts/not-found-check.sh` (`make check-not-found`), 27 lines, green on local
  staging; report `docs/architecture/qa/2026-11-08-issue-177-not-found.md`.
- Review: Opus adversarial 2 rounds — 404 page without headers, `/api/..%2fassets/` reaching
  the assets route, README install step missing the snippet; all fixed.
- Pi: owner copies the snippet + site block into bb-homelab on the next deploy.
- Follow-up: `pnpm lint` can exhaust the default V8 heap on this machine (reviewer note).

## 2026-11-08 — #169 Back closes the open dialog (PR #219 merged, `9592291`)

- MCDA option A (owner, 455/500 vs hash route / react-router 255): `useHistoryLayer` pushes
  a `{ pctvLayer }` entry per open `<dialog>` (detail, player, title sheet); one module
  `popstate` listener closes the layers above the landing entry top first; a button / Escape
  close goes back (pending Backs counted); "Play in my library" reuses the sheet's entry; a
  reload on a layer entry lands on the catalog. Spec `history-back`, ADR-0024, component
  diagram + state diagram 07. Known limit: a 401 with a layer open leaves its entries.
- Tests: pure helpers (TDD), hook edge cases (double Back, close then Back, reopen before
  the Back lands, Forward, hand-off), real `PlayerDialog` (save + HLS stop on Back),
  `DiscoverPage`, `App` hand-off, e2e Back / reload. Dialog `close` now async in jsdom.
  QA matrix § Back navigation checks (#169); staging replay deferred to Full QA (report
  `docs/architecture/qa/2026-11-08-issue-169-history-back.md`).
- Gate: all local checks + e2e green, SonarQube passed, adversarial review 1 Must (double
  Back lost the player's last save) + 6 Should fixed, round 2 open.

## 2026-11-08 — #179 unreachable TMDB answers 502, not 500 (PR #217 merged, `7c7af83`)

- The issue premise was stale: the body shape was already zod-guarded. The real 500s came
  from `fetch` rejecting (network, timeout, abort) and from a non-JSON body. MCDA option A
  (owner): a `reach()` helper in the TMDB client, used for API and image calls, turns them
  into `TmdbRequestError` (status `0` when unreachable, `200` for a body that is not JSON,
  original kept as `cause`). Spec R9 / 5a, ADR-0003 (Consequences amended), sequence 02.
- Tests: client (non-JSON, empty, network / timeout / abort, retry, body cut short, image,
  no stray cause), routes with the real client over a broken `fetch` (four routes 502, key
  absent from the log). QA on the local prod build with TMDB behind a closed proxy: OK
  (report `docs/architecture/qa/2026-11-08-issue-179-tmdb-unavailable.md`).
- Gate: all local checks + e2e green, SonarQube passed, adversarial review 1 Must (stale
  ADR-0003) + 3 Should fixed, round 2 open.

## 2026-11-08 — #140 continue watching waits for the last save (PR #215 merged, `6332ab9`)

- `DetailDialog` hands the player's last progress save to `onClose`; `CatalogPage` reloads
  the row once it landed (spec continue-watching R7, extension 5a known limit, sequence 06).
- Tests: delayed-save page test (red on the old code), settled save without play, stale
  answer guard. QA matrix § Continue watching checks (#140); browser replay deferred to the
  next Full QA pass (report `docs/architecture/qa/2026-11-08-issue-140-continue-watching-reload.md`).
- Gate: all local checks green, SonarQube passed, adversarial review 1 Must (stale
  diagram) fixed, round 2 open.

## 2026-11-08 — #55 copied resume reports the real HLS start (PR #211 merged, `6226e0f`)

- **Decision** — ADR-0023 (MCDA: probe before FFmpeg 465/500 vs first-segment PTS 345 vs
  re-encode 335, owner approval). A one-packet FFmpeg run with the session's own `-ss` and
  maps (`-copyts -start_at_zero … -frames:v 1 -f framecrc`) gives the earliest pts of the
  output, answered as `offsetSec`; failed probe → `startSec` + `playback.keyframe.failed`.
  `offsetSec` may be fractional (subtitle route accepts it, web floors the saved position).
- **Review** — Opus adversarial, 3 rounds: an ffprobe `-read_intervals` probe and then a
  first-video-packet probe were both one GOP off (FFmpeg's 3/23 s B-frame seek back-off,
  container start origin, audio leading the keyframe); final error 0.000 s on MKV, MP4,
  late-video MKV and MPEG-TS, −0.08 s with re-encoded audio. Gate open.
- **Gate** — 965 tests (+13 opt-in `FFMPEG_IT=1`), server 97.0 % / web 98.4 % stmts,
  SonarQube passed, gitleaks clean; Playwright smoke 1/1 run after the merge (missed
  before it). QA on the local prod build (staging holds the owner's account):
  `docs/architecture/qa/2026-11-08-issue-55-resume-offset.md`; resume checks added to
  `docs/testing/qa-matrix.md` for the later Full pass (new owner rule: every brick adds its
  QA subtleties to the ledger).
- **Follow-up** — HLS copy of AVI H.264 with B-frames fails (`first pts and dts value must
  be set`, pre-existing); `docs/architecture/README.md` ADR index stale.

## 2026-11-08 — #162 + #92 running version in the app (PR #209 merged, `283e875`)

- **Decision** — ADR-0022 (MCDA: signed-in `GET /version` 480/500 vs session field 425 vs Vite
  constant 335, owner approval). `APP_VERSION` build argument (`git describe --tags
  --always`) → `ENV`, validated by `loadConfig` (`dev` by default); `/health` answers
  `{ status }` only (#92); account menu shows `PopCornTV <version>` (UC27). `make
  staging-up` and the homelab build line pass the argument: the next Pi build must use it.
- **Gate** — 948 tests, server 97.2 % / web 98.4 % stmts, Playwright smoke 1/1, Hadolint,
  Trivy config, gitleaks, SonarQube passed; Opus adversarial 0 Must / 2 Should fixed, verify
  round open. Staging QA: `/api/version` 401 anonymous, `505b464` signed in, menu shown.
- **Follow-up** — `docs/architecture/README.md` index tables are stale (decisions, features).

## 2026-11-08 — #204 local staging instance (PR #207 merged, `6ee2daf`)

- **Decision** — owner rule 2026-11-08: no Pi redeploy per brick; QA passes run on a local
  staging instance, the owner alone decides Pi deploys. Staging on the dev machine is a
  derogation to the global "staging on the prod platform" rule (Pi build ~15 min), recorded in
  `docs/architecture/diagrams/deploy/08-deployment-staging.md`. MCDA: Caddy mirroring the Pi
  450/500 vs app + Vite dev 300 vs API only 200, owner approval.
- **Infra** — `make staging-up | staging-logs | staging-down | staging-reset`; image built from
  `git archive HEAD` (`popcorntv:staging-<sha>`), `deploy/staging/compose.yml` copies the Pi
  service behind Caddy `tls internal` on `https://localhost:8443`, network `10.203.204.0/24`
  (Docker's 172.x pools are all taken on the dev machine), `.env.staging` gitignored. The image
  now creates `/app/cache` (uid 1000) for fresh named volumes; Caddy needs `NET_BIND_SERVICE`
  back under `cap_drop: ALL`. Spec deploy-homelab §2: QA on staging first, smoke on the Pi.
- **Gate** — staging healthy from a clean HEAD, Hadolint, Trivy config, Prettier, lint,
  gitleaks, SonarQube passed; Opus adversarial (2 Must + 4 Should fixed), verify round open
  (1 Should fixed). Codex review: out of credit.

## 2026-11-08 — #182 logging audit (PR #205 merged, `eae975a`)

- **Audit** — 18 log calls in 9 server files, `LOG_LEVEL` ignored, audit events in the
  database only, swallowed TMDB / unreadable-root branches.
- **Conception** — spec `docs/architecture/specs/logging.md` (R1–R8, event catalog, sink),
  ADR-0021 (MCDA: `auth_events` mirrored into the log by `EventRepository.record`, 490/500,
  owner approval), "Log events" sections in four feature specs, log sink on the deployment
  diagram.
- **Code** — `LOG_LEVEL` validated, pino redact, one `http.request` line per answer through a
  `OneLinePerRequest` log controller (keeps Fastify's error lines), `event` on every domain
  line (scan, TMDB, playback decision, session lifecycle with close reason, CSRF, auth),
  `scripts/log-coverage.mjs` in `pnpm lint`.
- **Gate** — typecheck, lint + log coverage, format, 622 server tests, coverage 97.2 %, build,
  gitleaks, SonarQube passed; Opus adversarial (1 Must + 9 Should fixed), verify round open
  (2 Should fixed). Merge with main resolved a conflict with #180 in `viaTmdb`; the #178 guard
  test now expects the `discover.tmdb.failed` line. Codex review: out of credit.

## 2026-11-08 — Pi deploy of `0698684`, FULL QA pass, #178 fix (PR #180 merged, `9d21ab0`)

- **Deploy** — Pi rebuilt from `0698684` (was `bbde01d`), backup taken first, healthy; Discover
  works with the real TMDB key.
- **QA full** — report `docs/architecture/qa/2026-11-08-full-pass-pi.md`, first coverage ledger
  `docs/testing/qa-matrix.md` (25 flows). No Must; issues #163–#177 (5 Should, 10 Nice), #55
  re-observed. Not covered: SEC rows, 320/390 px, offline, viewer role, multi-audio, series.
- **Server logs** — three TypeErrors on Discover TMDB error paths → #178 fixed in PR #180
  (`viaTmdb` returns a `SENT` sentinel, a thenable reply resolved to `undefined`); Opus
  adversarial + verify, gate open, SonarQube passed. #179 filed (malformed TMDB body → 500).
- **Backlog** — #160 end-of-film / ratings / favourites / recommendations, #161 brainstorming,
  #162 show the running version.

## 2026-11-08 — end-of-run review of #127 and #136 (PR #158 merged, `77a1f0a`)

- **Review** — Opus adversarial over #127 and #136 (17 findings, table in
  `docs/architecture/review-local.md`). Fixed: Discover posters served only for paths the server
  handed out (allowlist, max 2000), TMDB 404 → `404 title_not_found`, private immutable poster
  cache, audio choice kept at track 0 (direct play) until the viewer picks one, Discover →
  "Play in my library" resets the tab, `maxLength` on the search, UML and doc deltas.
  Disagreed: keep the poster route in the `MEDIA_ROUTE` bucket.
- **Checks** — full local CI green: typecheck, lint, format, tests (shared 45, server 599,
  web 268), coverage (shared 100 % — was 75 % since #136 —, server 98.48 %, web 98.56 %),
  build, gitleaks, E2E smoke, SonarQube gate passed (S7721, S2004, S1874 fixed).
- **Follow-ups** — #156 Discover caches and limits, #157 audio and identity polish.
- **Decision** — `tmdb-key`: one TMDB key shared by staging and prod (owner, 2026-11-08); the
  serial client and memoised lists stay far below TMDB's ~50 req/s per IP.

## 2026-11-08 — #127 discover TMDB titles and wishlist (PR #154 merged, `50c704b`)

- **Conception** — spec `discover-wishlist.md` (UC26, catalog use case + component deltas),
  ADR-0020 (MCDA A 450 / B 400 / C 200): Discover goes through the server's TMDB client, posters
  lazily cached at `w342`, wishlist in its own table, availability joined on `media.tmdb_id`.
  Merge of #127 Discover and the #128 idea (owner brainstorm 2026-11-07); no Seerr / Radarr /
  Sonarr call, no download, no playback of titles not on disk; #128 stays open.
- **Change** — TMDB client `list` / `searchTitles`; `src/discover/` routes (lists memoised
  15 min, search, title sheet, poster route) and `wishlist` table (migration `0008_wishlist`,
  FK cascade); web Library / Discover tabs, My list + four TMDB rows, search, title sheet
  with wishlist toggle and "Play in my library".
- **Checks** — typecheck, lint, format, tests green (shared 39, server 592, web 265). Full
  local CI, E2E, SonarQube and the Opus verify round deferred to the end-of-run pass.

## 2026-11-07 — #136 choose the audio track (PR #152 merged, `adfd4c0`)

- **Conception** — spec `audio-track.md` (UC25), ADR-0019: index 0 plays directly, any other
  track goes through HLS with `-map 0:a:N`; an index past the last track falls back to 0.
- **Change** — pure `audioTracks` / `effectiveAudioIndex` / `matchAudioTrack` in
  `packages/shared`, `audioIndex` 0–99 on `POST /playback/sessions`, Audio select in
  `DetailDialog`, matched by language on each played episode (Next episode included).
- **Stack review** — Opus adversarial over #134–#136 (Must 2, Should 7): fixed the stale
  FFmpeg docblock, ADR-0018 identity wording and its sensitivity tie (400/400), UML deltas
  (`identity`, `SearchBox`, `audioIndex` in the resume sequence), a persistent search live
  region, `CLAUDE.md` state. Verify round, full local CI, E2E and SonarQube deferred to the end
  of the feature run at the owner's request (2026-11-07).

## 2026-11-07 — #135 search titles and people (PR #150 merged, `9be4696`)

- **Conception** — spec `search.md` (UC24, catalog use cases): client-side search over the
  loaded catalog like the rows (ADR-0015); case and accents folded; a title matches on its
  name or a cast name (TMDB stores no crew); title matches first, then person matches, A–Z.
- **Change** — pure `searchItems` in `catalog.ts`, `SearchBox` (`<search>`, Escape clears),
  results grid replaces hero, controls and rows; result count announced to screen readers.
- **Gate** — coverage server 97.5 % / web 99 %, SonarQube PASSED (after removing a duplicate
  `.visually-hidden` selector), gitleaks clean, E2E smoke green; Sonnet combined review
  (Must 0, 3 Should fixed, 2 answered). Opus adversarial review deferred to the end of the
  #134–#136 stack. Report `docs/architecture/review-local.md`.

## 2026-11-07 — #134 progress carry-over at scan (PR #148 merged, `9849002`)

- **Conception** — spec `progress-carry-over.md` (UC1 extension, UC6), ADR-0018: before missing
  rows are pruned, their `watch_progress` moves to the one present file of the same title
  (episode by series / season / episode, else title + year + part or TMDB id + part); an
  ambiguous match carries nothing; newer position wins, a watched mark is kept.
- **Change** — pure `library/identity` (`identityKeys`, `carryOverTargets`), carry-over in the
  repository's prune transaction, skipped when nothing is missing; no migration.
- **Gate** — coverage server 97.5 % / web 99 %, SonarQube PASSED, gitleaks clean, E2E smoke
  green; Sonnet combined review (Must 0, 6 Should fixed or recorded in R3 / R4). Opus
  adversarial review deferred to the end of the #134–#136 stack. Report
  `docs/architecture/review-local.md`.

## 2026-11-07 — #133 watched marks (PR #146 merged, `17f5d97`)

- **Conception** — spec `watched-marks.md` (UC23), ADR-0017: nullable `watch_progress.watched_at`
  (MCDA A 465 vs 330 / 345); `finished` = mark or ≥ 90 %; a rewatch keeps the mark; unwatched
  forgets the row; a series mark applies to each episode.
- **Change** — `PUT | DELETE /profiles/:profileId/media/:id/watched` in one transaction,
  migration 0007, detail-dialog toggle, poster ✓ via `WatchedContext`, per-episode label.
- **Gate** — server 567 / web 246 tests, SonarQube PASSED, gitleaks clean, E2E smoke green;
  Sonnet combined review (5 Should fixed) and Opus adversarial 2 rounds (1 Must: finished rule
  stated two ways, 6 Should fixed), gate open on `b20f75b`. Report
  `docs/architecture/review-local.md`.
- **Decision** — owner 2026-11-07: for the rest of the stack (#134–#136) the adversarial
  review runs once at the end.

## 2026-11-07 — #132 scheduled library scan (PR #143 merged, `5f43064`)

- **Conception** — spec `scheduled-scan.md`, ADR-0016: `SCAN_INTERVAL_MIN` (default 60, `0`
  off), an in-process unref-ed timer runs the route's `scanLibrary` on each library in turn,
  a busy library is skipped, runs never overlap, the timer is stopped and awaited in
  `preClose`.
- **Follow-ups** — #144 (pin the FFmpeg kill before the scheduled-scan wait on close).

## 2026-11-07 — #131 continue-watching row (PR #141 merged, `3a61d0f`)

- **Conception** — spec `continue-watching.md` (UC22), sequence `catalog/06`, ADR-0015: the
  row is joined in the browser from `GET /profiles/:profileId/progress` and the loaded catalog
  (MCDA A 485 vs new route 290, enriched `/progress` 345). No server change.
- **Change** — pure `continueWatchingRow`: resumable titles, one card per series decided by
  its latest episode, next episode after a finished one, a barely started episode defers to
  an older one, newest first, max 20; first row of the home view; reloaded when the detail
  dialog closes; native `<progress>` (no inline style) and "N% watched" in the card name.
- **Gate** — web 235 tests 99 % stmts, SonarQube PASSED after splitting the function
  (cognitive complexity), gitleaks clean, adversarial review 3 rounds (3 Must fixed: UC9 id
  collision, inline style, stale catalog-grid step). No E2E run. Merged with
  `MERGE_GATE_WAIVER` (Actions disabled), owner yes in chat.
- **Follow-ups** — #140 (reload after the player's last save).

## 2026-11-07 — #62 Plex / Jellyfin parity matrix

- **Change** — `docs/requirements/03-plex-jellyfin-parity.md`: 18 features, 16 gaps scored by MCDA
  (value 40, effort 25, cut-over need 25, risk 10).
- **Decision** — owner chose option A, file items 1–8 (440), over B, items 1–6 without
  backup and history import (420), and C, items 1–4 only (380): #131–#138 on Project #71.
- **Correction** — the adversarial review found items 7 and 8 already settled (backup by
  ADR-0013 §4, no Jellyfin history per #125) and D1–D4 void for bb-homelab: #137 and #138
  filed in error, `.srt` sidecars re-scored as a gap (250).

## 2026-11-07 — #123 library management from the web app, with #122 (PR #129 merged, `91b4c4f`)

- **Conception** — brainstorm against Plex, Jellyfin and Netflix; spec
  `library-management.md` (UC21), ADR-0014 (four MCDA choices: sub-folders of `MEDIA_ROOT`
  plus a typed path, synchronous scan, delete in scope, empty-catalog welcome), UML under
  `diagrams/library/`.
- **Change** — owner routes `GET /libraries/folders`, `PATCH|DELETE /libraries/:id`; roots
  overlapping on real paths refused `409 root_in_use`; delete under the library lock (DB
  cascade, files untouched); web `LibrarySection` in Administration and "Add a library" on the
  empty catalog. #122: an empty JSON body is no body on every route; deploy guide step 6.
- **Correction** — ADR-0014 §1 totals were miscomputed when first shown (B led at 410); the
  owner re-decided on true totals with effort re-scored once C was written (C 415).
- **Gate** — 800 tests, server 97.4 % / web 98 % stmts, SonarQube PASSED (new coverage
  95 %), gitleaks clean, Playwright smoke 1/1, adversarial review 4 rounds (3 Must fixed),
  Codex quota refused. Merged with `MERGE_GATE_WAIVER` (Actions disabled, no doc-coverage
  counter) on the owner's yes.
- **Gotcha** — `sonar-scanner` defaults to SonarCloud here: pass
  `-Dsonar.host.url=http://localhost:9000` and run it from the repo root after
  `pnpm coverage`.
- **Follow-ups** — #127 Discover TMDB titles, #128 request through Seerr (owner configures
  everything behind Seerr; no content source in PopCornTV); scheduled scan and background
  scan progress to file when needed.

## 2026-11-07 — #60 deployed and verified on bb-homelab

- **Deploy** — image `popcorntv:8d3546d` built on the Pi; app and Caddy healthy; TMDB read
  token set by the owner (never seen by the agent); owner account created from the one-time
  setup link; libraries `Films` and `Séries` created under `/app/media` and scanned.
- **QA on the Pi** (Chrome over the tailnet) — TMDB match in French, catalog rows, direct
  play MP4, HLS of a HEVC/AC-3 test MKV (made on the Pi), embedded French subtitles, resume
  from 0:39 with subtitles shifted (`offsetSec=39`), CSP/HSTS/XFO headers. Test clip removed.
- **Ops** — Uptime Kuma HTTP monitor `PopCornTV` on `/api/health` (up); Push monitor
  `backup-popcorntv` (new token) and cron 03:25; first backup ran, 8 KB archive, heartbeat
  received.
- **Correction** — the homelab inventory of #26 was a colleague's stack; the owner's
  dashboard lists n8n, Jellyfin, Vaultwarden, Uptime Kuma; Jellyfin is the only media service.
  Owner decision: no Maintainerr (not installed 500, later 455, now 45); spec
  `deploy-homelab` §2 step 3 and `02-homelab-ecosystem.md` amended, D1–D4 void for bb-homelab.
- **Found** — `POST /libraries/:id/scan` answers 400 `FST_ERR_CTP_EMPTY_JSON_BODY` when sent
  `Content-Type: application/json` with an empty body (Fastify default; send `{}`); no
  library UI yet; no video fit/fill control. Jellyfin removal due 2026-11-21. Issues #122
  (scan body), #123 (library UI), #124 (fit/fill), #125 (watch history import); bb-homelab
  #245 (Jellyfin removal), #246 (dashboard tile).

## 2026-11-07 — #60 homelab deployment replacing Jellyfin, with #46 headers (PR #120 merged, `8d3546d`)

- **Change** — the image also builds and ships `apps/web` (`/app/web`). `deploy/homelab/`
  holds the reference compose (external `bb-homelab-proxy-popcorntv` 10.203.60.0/29,
  `TRUST_PROXY` 10.203.60.2, read-only, `cap_drop: ALL`, binds with `create_host_path:
  false`, caches in `/app/cache` out of the backup, one-shot `web-sync` copying the web build
  into the `popcorntv-web` volume), the Caddy block (`tailnet_only`, CSP, HSTS, XFO, COOP,
  Permissions-Policy, immutable `/assets`, no SPA fallback there) and the deploy guide.
  ADR-0013, `diagrams/deploy/08-deployment-prod.md`, spec `deploy-homelab.md`. The live
  config is bb-homelab #240 (PR #242 `a8ec3a7`, log #244).
- **Decisions** (owner MCDA) — exposure through the bb-homelab Caddy 410 vs Tailscale
  Serve 390 vs own Caddy 240; live config in bb-homelab 440 vs all in popcorntv 290; web
  build in the image + volume 450 vs rsync 395 vs Fastify static 305; backup by
  `appdata-backup.sh` 500; media moved to `/mnt/appdata/media` 410 (interim until
  `/mnt/media`, bb-homelab #47); Jellyfin removed two weeks after cut-over 420. Jellyfin was
  home-only and already stopped. Maintainerr audit placed before the household switch.
- **Reviews** — adversarial (Opus) 3 rounds: 7 Must fixed (tailnet guard, external
  network and volume, XFO + COOP, backup path, Kuma alias, tailnet-only wording,
  Maintainerr order), then 0 Must. bb-homelab session caught a GNU `find -exec` order bug in
  `web-sync` (fixed `7564a28`). Codex: usage limit, no review.
- **Gate** — typecheck, lint, format, coverage, build, smoke 1/1, SonarQube PASSED,
  Hadolint, Trivy config + image, gitleaks clean; local stack behind caddy:2.11.8 passed a
  Playwright run (setup, scan, direct play MP4, HLS HEVC/AC-3) with zero CSP violations.
  **Waiver**: GitHub Actions is disabled on the repo, so no CI ran; owner approved the merge
  on the local gate. Pi deployment and QA on the Pi follow the merge.

## 2026-11-07 — #110 runtime image off the unfixed Debian 12 FFmpeg stack (PR #117 merged, `af69563`)

- **Change** — both Dockerfile stages on `node:22.23.4-trixie-slim` (tag + digest); `ffmpeg`
  / `ffprobe` copied from the static upstream build `mwader/static-ffmpeg:9.0.2-1` (tag +
  digest) with a build-time version check. `make scan-docker-image` drops
  `--ignore-unfixed` (audit SA-03): the 13 remaining unfixed HIGH CVEs (util-linux, systemd,
  ncurses, sqlite, zlib, perl, libacl) are waived in `.trivyignore.yaml` by `purls`
  (OS packages have no path), expiry 2027-02-07, re-check #116. `SECURITY.md` documents the
  static FFmpeg blind spot (its ~50 bundled libraries are invisible to Trivy).
- **Decision** — MCDA measured with Trivy 0.76.0 on throwaway images (HIGH/CRITICAL,
  distinct CVEs, npm excluded): Debian 12 + its FFmpeg 7 C / 68 H (18 FFmpeg); A Debian 13
  + its FFmpeg 1 C / 53 H (17 FFmpeg, unfixed by Debian); **B Debian 13 + static FFmpeg**
  0 C / 13 H, 489 MB; C distroless + static 0 C / 2 H. Scores B 360, A 350, C 300 (sensitive
  to the Trivy-visibility weight). Dropping `--ignore-unfixed`: option A 445 vs a separate
  report-only scan 335 vs status quo 300.
- **Reviews** — adversarial (Opus) 2 rounds: 1 Must fixed (waivers inert while the scan
  kept `--ignore-unfixed`), 3 Should fixed or tracked in #116 (static library blind spot,
  Dependabot and the 4-part `9.0.2-1` tag, decision record). docker-auditor: one Must, a
  follow-up issue per waiver (#116). Codex: no finding. Follow-up #118
  (`-protocol_whitelist` on FFmpeg / ffprobe calls).
- **Gate** — 38 shared + 521 server + 199 web tests, server coverage 97.5 %, SonarQube
  PASSED, smoke 1/1, Hadolint, `docker build --check`, Trivy config and image clean,
  gitleaks clean, CI green. In the container: healthy, UID 1000, CapEff 0, HLS transcode
  (libx264 + aac, `-ss`) and WebVTT extraction checked with the app's own argument builders.

## 2026-11-06 — #109 security audit before the homelab exposure (PR #113 merged, `11a5b4a`)

- **Change** — report `docs/security/reports/2026-11-06-security-audit.md` (audited commit
  `30a3b86`): white-box review (OWASP Top 10:2025, ASVS 5.0) of server, web, container and
  CI, plus pentest-kit cards SECRETS, CONTAINER and WEB-APP on a local production image;
  loopback-only `docs/security/scope.yaml`, gitignored.
- **Decision** — method B (review + cards on a local prod build) 445 vs review only 370 vs
  full campaign with the homelab 250 (MCDA); exposure and machine cards run after #60.
- **Findings** — no Critical or High in the code. SA-03 #110 (High, Must before #60:
  Debian 12 FFmpeg 5.1 stack with unfixed Critical/High CVEs hidden by `--ignore-unfixed`),
  SA-01 #111 (Should, local `make sast`), SA-02 #112 (Nice, compose hardening), SA-04 #114
  (Nice, path swap window between the check and the reopening). #46 goes into #60; #86,
  #87, #89 Should; the other open security issues Nice.
- **Reviews** — adversarial (Opus) 3 rounds: 3 Must fixed (branch predated #74, Semgrep
  claim, SA-01 rule misstated). Codex: 1 P2 fixed (O_NOFOLLOW claim, became SA-04).
- **Gate** — 38 shared + 521 server + 199 web tests, server coverage 97.5 %, SonarQube
  PASSED, smoke 1/1, Hadolint and Trivy config clean, gitleaks clean, CI green.

## 2026-11-06 — #74 transcode slot take-over (PR #107 merged, `37832ec`)

- **Change** — at `TRANSCODE_MAX_SESSIONS` a Play takes over the caller's own oldest HLS
  session, else for an owner the oldest viewer one, else `503 transcode_busy`; never
  another owner's. A title without video answers 422 before any take-over; a session taken
  over while starting answers 502. Take-overs logged at `info`. Spec hls-transcode R5b,
  ADR-0012 (amends ADR-0006 §6), playback UML 02/05.
- **Decision** — own + owner-first 440 vs owner-first 425 vs per-account limit 400 vs own
  slot 375 (MCDA; totals first given wrong in chat, corrected in review).
- **Reviews** — adversarial (Opus) 4 rounds: 5 Must (docs drift, MCDA arithmetic) and the
  no-video take-over fixed. Codex: 1 P2 fixed (playlist check racing a take-over).
- **Gate** — 38 shared + 521 server + 199 web tests, server coverage 97.5 %, SonarQube
  PASSED, smoke 1/1, gitleaks clean, CI green.

## 2026-11-06 — #72 global HTTP rate limit (PR #104 merged, `da5fe1f`)

- **Change** — `@fastify/rate-limit` 10.3 as the first root `onRequest` hook (before the
  auth hook), keyed `api:` / `media:` + `clientKey(request.ip)` (IPv6 by /64): 300 / min
  per client on the API, 3000 / min on `MEDIA_ROUTE` routes (segments, ranges, subtitles,
  artwork, heartbeat, health). `429 too_many_requests` + `Retry-After`, no `x-ratelimit-*`
  on ordinary answers, web message added. `buildApp` is async. Spec auth R13, ADR-0011,
  auth UML 02/03.
- **Decision** — plugin 410 vs own limiter 290 vs Caddy only 250 (MCDA). Review turned the
  approved media exemption into a separate bucket: the exemption let forged-cookie floods
  through uncounted.
- **Reviews** — adversarial (Opus) 2 rounds: 2 Must fixed (no IPv6 /64 grouping although
  documented, unauthenticated media flood). Codex: no finding. CodeQL: no open alert.
- **Gate** — 38 shared + 513 server + 199 web tests, server coverage 97.6 %, SonarQube
  PASSED, smoke 1/1, gitleaks clean, CI green.
- **Follow-ups** — #105 shared `buildApp` test fixture.

## 2026-11-06 — #47 dev proxy target from `API_URL` (PR #101 merged, `5d6cf09`)

- **Change** — `apps/web/vite.config.ts` proxies `/api` to `process.env['API_URL'] ||
  'http://localhost:3000'` (`||` so an empty value falls back); documented in `CLAUDE.md`,
  `README.md`, `.env.example` (keep its port in step with `PORT`). No test (KISS).
- **Decision** — read from the shell like every server setting, not `loadEnv` (MCDA 500/500
  vs 300/500): nothing in the project loads `.env.local`. Codex raised the same point on
  #101; answered Disagree, filed as #102.
- **Reviews** — adversarial (Opus) 2 rounds: 3 Should fixed (empty value 502, remote-host
  example, `PORT` drift). Codex: 1 P2, Disagree.
- **Gate** — 38 shared + 497 server + 198 web tests, SonarQube PASSED, smoke 1/1, CI green.
- **Follow-ups** — #102 `.env.local` loading, empty `PORT`, untyped Vite config.

## 2026-11-06 — #45 prod advisories and #96 node base (PRs #97 `3f012ab`, #99 `bb3d4bc`)

- **Decision** — homelab roadmap, option D (MCDA 415/500 against A all-first 380, corrected
  C 345, B LAN-now 335): exactly the #60 prerequisites in order, #45 → #47 → #72 → #74 →
  full security audit (issue to file), then #60 with #46 (CSP, HSTS) as its first step in
  the Caddy config; the #18 R12 Nice findings (#86–#93) after the cut-over, Jellyfin kept
  as fallback until it is validated. Open question for #60: is Jellyfin used remotely?
- **Changes** — #45: `@fastify/static` `^10.1.9` resolves `glob` 14.0.3 and `minimatch`
  11.0.4; `pnpm audit --prod` clean (was GHSA-3g3m-2fjr-6pw4, GHSA-g3hv-75wg-m249). #96:
  both stages on `node:22.23.4-bookworm-slim` (apt 2.6.2, CVE-2026-109518); the
  `apt-get upgrade` stays, its comment now says keep and re-check on each base bump.
- **Lesson** — #96 was filed on a stale cached image: CI was green because cold runners
  re-run `apt-get upgrade`. The adversarial review caught it; the #38 rule stands, rebuild
  `--no-cache` before any local image scan.
- **Reviews** — adversarial (Opus): #45 1 round, open; #96 2 rounds, 2 Should fixed. Codex
  on both: no finding.
- **Gate** — 38 shared + 497 server + 198 web tests, SonarQube PASSED, smoke 1/1, Trivy
  image clean, CI green on both heads (#97 re-gated after its rebase on #99).
- **Follow-ups** — #98 dev-only advisories (`typescript-eslint` minimatch, `drizzle-kit`
  esbuild); Dependabot ignore for Node majors (#50) and a `--no-cache` image build target
  not filed yet.

## 2026-11-06 — #18 R12 closing gate: QA pass and security review (PR #94 merged, `258bfcb`)

- **Changes** — QA pass `docs/architecture/qa/2026-11-06-auth.md` on a production-like
  stack (prod image behind Caddy `tls internal`, spec §5): SEC-02…12 and SEC-15 pass,
  SEC-01 fails on headers. Security review `docs/architecture/qa/2026-11-06-auth-security-review.md` (Opus):
  1 Must, 3 Should, 5 Nice. Fixes: demoting or deleting an owner revokes every pending
  link (a deleted owner could take another owner's account back), a password change
  revokes the pending reset, `TRUST_PROXY` is now the proxy's address list (`1` / `true`
  refuse to start; supersedes the "trusts one hop" of lot 1), `username_tried` only names
  an existing account, API answers default to `Cache-Control: no-store`.
- **Decisions** — QA target: prod image + Caddy container (MCDA 440/500 against plain HTTP
  295); revoke all pending links on owner loss, no `issued_by` column (440 against 420);
  `TRUST_PROXY` as addresses (430 against 330 / 275). Re-check: trusting the whole Docker
  network CIDR lets a sibling container forge `X-Forwarded-For`; docs say Caddy's fixed
  address.
- **Reviews** — 2 adversarial rounds (round 1: 1 Must, stale diagram note; round 2 gate
  open); Codex review started, no finding before merge.
- **Gate** on `d34c8b1` — 38 shared + 497 server + 198 web tests, coverage server 98.6 % /
  web 99.4 % lines, SonarQube PASSED, gitleaks clean, smoke 1/1, CI green. #18 closed.
- **Follow-ups** — #86–#93 (rotate on revoked session, token in URL, eager dummy hash, IP
  log retention, `reset_revoked` events, 404/431 body, `/health` version, artwork
  `private`); web-build headers on #46, limiter map growth on #72.

## 2026-11-06 — #73 accounts lot 2: invitations, resets, administration (PR #77 merged, `c1a62fd`)

- **Changes** — `token-repository`: single-use invitation (72 h) and reset (24 h) links,
  SHA-256 stored, redeemed by `POST /auth/redeem` (a reset ends every session and lifts the
  lockout); owner `user-routes`: accounts with live device counts, role change, deletion,
  per-device and global sign-out, reset and invitation links, `GET /auth/events`; last
  owner protected (`409 last_owner`); a token that is not pending is counted without
  hashing; the hook tries up to four session cookies; web `RedeemForm` and `AdminPanel`.
- **Decisions** — one PR for the whole lot (MCDA 430/500); `Refs #18`, not `Closes`
  (450/500): spec R12 needs the QA pass and the security review before #18 closes.
- **Reviews** — 5 adversarial rounds (Opus): round 1 2 Must (owner self-delete answered
  500, stale layout), then gate open with Should fixes each round; Codex: 2 P2 (stale admin
  state after a role change or a self-demotion) fixed; SonarQube: 7 issues fixed.
- **Gate** on `bd98e84` — 38 shared + 470 server + 198 web tests, coverage server 97.5 % /
  web ~98.9 % lines, SonarQube PASSED, gitleaks clean, Playwright smoke 1/1, CI green.
- **Follow-ups** — ESLint ignore for `.claude/**`; links ignoring a `PUBLIC_URL` path
  prefix; per-token attempt cap; `hashchange` handling; "this device" flag; self-demotion
  confirmation; actor column in the event list.

## 2026-11-05 — #26 homelab ecosystem triage (PR #69 merged, `5fb5eb9`)

- **Changes** — `docs/requirements/02-homelab-ecosystem.md`: inventory of the media
  services, the media chain, a per-tool triage and four MCDA matrices.
- **Decisions** — the 2026-10-23 coexistence rule stands: PopCornTV replaces Jellyfin only,
  Plex stays as backend of Seerr, Maintainerr and Tunarr (D2 460), a child viewer's
  wishlist stays in Seerr with a link from the UI (D1 440 against 280 for calling the
  Radarr / Sonarr API), Bazarr sidecars get muxed by a Tdarr flow (D3 440), Tdarr remuxes
  to MP4 so most files direct-play (D4 445). No integration brick.
- **Reviews** — a first plan that called Radarr / Sonarr was rejected by an adversarial
  review (6 Must, among them: it reversed the recorded decision, assumed Plex was going,
  needed an unscoped admin key and a second HTTP egress). A second round on the document
  caught wrong MCDA totals, a false direct-play claim (only `mp4` / `m4v` / `webm`
  direct-play) and the manual-only scan every decision depends on.
- **Follow-ups posted** — #62: resume progress survives a file replaced on
  another path; #60: Uptime Kuma probe, Tdarr and Bazarr flows, Maintainerr rule audit,
  Jellyfin history import. To file after #18: the Seerr link and a scheduled library scan.

## 2026-11-05 — #18 accounts and sessions, lot 1 (PR #70 merged, `b82913d`)

- **Changes** — migration 0006 (`users`, `sessions`, `auth_tokens`, `auth_events`,
  `profiles.user_id`, `ADD COLUMN` so `watch_progress` survives); opaque session cookie
  stored as SHA-256 (idle 14 d, absolute 90 d, cap 20, rotation); argon2id behind a 4-slot
  semaphore; in-memory limiter (attempt counted before hashing, busy refunded, IPv6 by /64);
  one-time setup link; access hook with `config.access` and the `Origin` /
  `Sec-Fetch-Site` CSRF check; profiles, progress and playback sessions per user; web
  setup, sign-in and account menu. `PUBLIC_URL` required, `TRUST_PROXY=1` trusts one hop.
- **Decisions** — owner chose lot 1 = core (MCDA 475/500); CodeQL
  `js/missing-rate-limiting` alerts 16–18 dismissed as false positives (410/500), global
  limit tracked in #72; Copilot and Codex reviews dropped for lack of credit, the local
  gate is the reference.
- **Reviews** — 3 adversarial rounds (Opus): round 1 2 Must + 3 Should, round 2 1 Must +
  1 Should, round 3 gate open; Codex: 3 findings fixed; SonarQube: 17 smells fixed.
- **Gate** on `644cfef` — 38 shared + 435 server + 157 web tests, coverage server 98 % /
  web 99 %, smoke 1/1 on the prod build, SonarQube PASSED, gitleaks clean, CI green.
  Squash-merged with owner approval.
- **Follow-ups filed** — #72 global rate limit, #73 lot 2 (invitations, resets,
  administration, events, carried-over review nits), #74 per-account transcode slot.

## 2026-11-05 — #18 accounts and remote access, design (PR #64 merged, `9f0fcf2`)

- **Changes** — design only: spec `docs/architecture/specs/auth.md` (UC11–UC20, R1–R12),
  ADR-0010, 7 diagrams under `docs/architecture/diagrams/auth/`; ADR-0008 §4 superseded and
  the profiles spec and sequence scoped per user. #18 stays open for the implementation.
- **Decisions** — ADR-0010: invitation links (440/500), server-side sessions with an opaque
  SHA-256-stored token (475), CSRF by `SameSite=Lax` plus an `Origin` / `Sec-Fetch-Site`
  check (460), first owner by a one-time setup token (420), profiles owned by users (430).
  Email/SMTP and TOTP split out of #18.
- **Reviews** — 5 adversarial rounds (last with 0 finding) and an architecture review, all
  applied; Codex found no issue.
- **Gate** on `c50aa0f` (main merged in) — 31 shared + 334 server + 129 web tests, smoke 1/1,
  SonarQube PASSED, gitleaks clean, CI green. Squash-merged with owner approval.
- **Follow-ups filed** — #58 email, #59 TOTP, #60 homelab deploy, #61 README index, #62
  Jellyfin parity, #63 conception coherence.

## 2026-11-05 — #65 smoke mocks the profiles API (PR #66 merged, `e3ea142`)

- **Changes** — the Playwright catalog smoke had been red since #10, because `/api/profiles`
  was not mocked; the pre-merge gate of #64 caught it. The smoke now mocks the profile
  picker and its progress load. A catch-all `route.abort()` fails any unmocked API call
  fast, the fixtures are typed with `satisfies` through type-only shared imports (a runtime
  import resolves to the gitignored `dist`), and the profile button is matched with
  `exact: true`.
- **Decisions** — owner chose a dedicated PR before the #18 design merge (MCDA 440/500).
- **Reviews** — 3 adversarial rounds (the round-2 Must, a runtime shared import, was
  fixed); Codex found no issue.
- **Gate** on `d58a315` — 31 shared + 334 server + 129 web tests, smoke 1/1, coverage server
  98.4 % / web 100 % lines, SonarQube PASSED, gitleaks clean, CI green. Squash-merged with
  owner approval.
- **Follow-up filed** — #67 run the Playwright smoke in CI.

## 2026-11-03 — #24 subtitles as WebVTT tracks (PR #56 merged, `ac687d7`)

- **Changes** — `GET /media/:id/subtitles/:index?offsetSec=` serves an embedded text subtitle
  stream as `text/vtt`; pure `subtitleTracks` (shared) numbers tracks by subtitle ordinal
  (`-map 0:s:N`); `SubtitleExtractor` caches the unshifted WebVTT under
  `TRANSCODE_DIR/subtitles/<media>-<index>-<mtime>.vtt`; pure `shiftWebVtt` aligns cues with a
  resumed HLS timeline; the player adds one `<track>` per offered track (S4084 cleared).
- **Decisions** — ADR-0009: embedded text tracks only (MCDA 460 vs 340 both, 285 sidecars),
  on-demand extraction + cache (425 vs 350 no cache, 300 at scan), server-side cue shift
  (470 vs 375 web shift).
- **Reviews** — local review Must 0, 7 Should fixed in `770ffcd` (two runs at most, runs
  killed in `preClose` per #28, timeout settles on exit, stale mtimes removed, `ENOENT`-only
  cache miss, `subtitleUrl`, docs aligned, tests). Codex review unavailable (quota).
- **Gate** on `770ffcd` — 31 shared + 334 server + 129 web tests, coverage server 98.4 % /
  web 100 % lines, SonarQube PASSED, gitleaks clean, CI 6/6, QA with real FFmpeg in direct
  play and resumed HLS (`docs/architecture/qa/2026-11-03-subtitles.md`). Squash-merged with
  owner approval.
- **Follow-up filed** — #55 resumed H.264-copy sessions start one GOP early (cues and saved
  position may run early).

## 2026-11-03 — #28 reap FFmpeg on a crash (PR #53 merged, `b0ec9d4`)

- **Changes** — `installShutdownHandlers` closes the app on SIGINT/SIGTERM (exit 0) and on
  `uncaughtException` / `unhandledRejection` (logged, exit 1); first event wins, exit forced
  after 10 s. Sessions close in `preClose`, before Fastify drains open responses.
- **Decision** — `tini` as the image `ENTRYPOINT` rather than compose `init: true`, so every
  launcher gets a reaping PID 1 (MCDA A 420 vs 345). Free-disk check dropped (HLS sessions
  live in memory); attached pictures were already skipped since #8.
- **Reviews** — local review Must: `close()` waited for open direct-play streams, delaying the
  FFmpeg kill for a whole film; fixed with `preClose` + deadline. Known limit: `kill -9` on
  Node outside a container still orphans FFmpeg.
- **Gate** on `5fa1ae9` — 451 tests, server coverage 98.1 %, SonarQube PASSED, gitleaks clean,
  Hadolint + Trivy green, image PID 1 `tini`, CI 9/9. Codex review unavailable (quota).
  Squash-merged with owner approval.

## 2026-11-02 — #38 Docker conformance (PR #49 merged, `27dee37`)

- **Changes** — both `node:22.21.1-bookworm-slim` stages pinned by tag + digest; Dockerfile
  frontend pinned to `1.28` with `# check=error=true`; DL3005 `apt-get upgrade` gets a
  re-check note per base bump; Dependabot docker updates grouped (`patterns: ['*']`) so
  digest-only refreshes arrive.
- **Decision** — no BuildKit cache mounts / buildx `gha` cache: the CI image job takes
  ~2 min (MCDA option A 450/500 vs 335 cache mounts, 270 cache + gha).
- **Gotcha** — with a digest-pinned base, a local rebuild reuses the cached `apt-get upgrade`
  layer and misses new Debian fixes (Trivy flagged 2 fixed CVEs); rebuild `--no-cache`
  before a local image scan. CI runners start cold.
- **Gate** on `58c1232` — 444 tests, SonarQube PASSED, gitleaks clean, Hadolint + Trivy
  config/image green, `/health` 200 as uid 1000, CI 9/9. Codex review unavailable (quota).
  Squash-merged with owner approval.

## 2026-11-02 — #31 security headers (PR #44 merged, `1121fb1`)

- **Goal restated** — PopCornTV is to replace the Jellyfin of the owner's homelab; next
  bricks are ranked by what closes that gap (#31, #38, #28, #24, #18, homelab deployment).
- **Implementation** — an `onSend` hook adds `nosniff`, `Referrer-Policy: no-referrer` and
  `Cross-Origin-Resource-Policy: same-origin` to every reply (errors, 206 media, HLS,
  artwork). The catalog row stagger moved from an inline style to `.view > .row:nth-child`
  rules (strict `style-src` ready). CORP same-origin means the web build and the API must
  share one origin (one reverse proxy in production).
- **Reviews** — local review Must 0, four Should fixed in `00ac7e6`; QA pass green
  (`docs/architecture/qa/2026-11-02-security-headers.md`). Codex review failed on usage
  limits; owner approved merging without it (MCDA 460 vs 350).
- **Gate** on `830dea1` — 19 shared + 300 server + 125 web tests, coverage server 98.1 % /
  web 99.8 %, SonarQube PASSED, gitleaks clean, CI 6/6. Squash-merged with owner approval.
- **Follow-ups filed** — #45 `@fastify/static` advisories, #46 strict CSP on the web host,
  #47 dev proxy target from an env var.

## 2026-10-24 — #10 profiles (PR #36 merged, `da3b6e1`)

- **Conception** — spec `docs/architecture/specs/profiles.md` (UC8 pick, UC9 manage),
  sequence + state diagrams under `diagrams/profiles/`, ADR-0008 with owner-validated MCDA
  matrices: profile in the path (`/profiles/:profileId/...`), migration 0005 seeds
  `default` / `Me` keeping existing progress, "Who's watching?" remembered in
  `localStorage`, management open to the network until #18.
- **Implementation** — `profiles` table (unique lower-cased name, 8-colour palette, max
  12, last one undeletable), `watch_progress.profile_id` FK cascade, CRUD routes, progress
  routes moved under the profile. Web: picker, manage screen, header switch, focus
  management, responsive cards (320 → 1440 px).
- **Reviews** — local review Must/Should fixed; QA fixed focus loss and an uncancellable
  delete; owner-reported responsive issues fixed; Codex 2 P2 fixed (Done awaits a fresh
  list, focus after a pick).
- **Gate** on `1b07f11` — 19 shared + 296 server + 124 web tests, coverage server 98.2 % /
  web 100 % lines, SonarQube PASSED, gitleaks clean, CI 6/6. Squash-merged with owner
  approval.

## 2026-10-24 — #27 rename to PopCornTV (PR #34 merged, `858b402`)

- **Why** — popcorno .com is for sale and the npm / GitHub names are taken by torrent
  projects.
- **Decisions** (owner-validated MCDA) — display `PopCornTV`, slug `popcorntv` everywhere
  (npm `@popcorntv/*`, Docker image / service / volume, default SQLite file); SonarQube key
  renamed `popcorno` → `popcorntv` in the UI, history kept; GitHub repo rename and local
  folder + Claude memory move after merge. Historical log entries and QA reports keep the
  old name. No data migration: no production deployment yet.
- **Gate** on `6d0e53e` — 19 shared + 270 server + 100 web tests, coverage ≥ 98 %
  statements, SonarQube PASSED, gitleaks clean, CI 9/9, Codex clean. Squash-merged with
  owner approval.

## 2026-10-24 — #9 resume playback (PR #32 merged, `2abd850`)

- **Conception** — spec `docs/architecture/specs/resume-playback.md` (UC6 resume, UC7 next
  episode), sequence `02-sequence-resume-a-title`, ADR-0007 with four owner-validated MCDA
  matrices: `watch_progress` keyed by `profile_id` `'default'` until #10, FFmpeg `-ss`
  before `-i` with `offsetSec` in the session answer, web `PUT` every 10 s / on pause / on
  close, a Next episode button without autoplay.
- **Implementation** — migration 0004, `progress/` repository + routes (`PUT
  /media/:id/progress`, `GET /progress`), `startSec` on `POST /playback/sessions` (capped,
  start over at or past the end). Web: Resume from m:ss + Start over, per-episode resume,
  serialized saves, nothing saved before metadata + seek, Next episode at ≥ 90 % or `ended`.
- **Reviews** — local review: 0 Must, 14 Should fixed. Codex: 2 P2 fixed (effective start,
  save ordering), re-review clean. QA Chromium + Firefox: pass, 3 Nice fixed (episode names,
  Next announced, spec 2a) (`qa/2026-10-24-resume-playback/`).
- **Gate** on `874697d` — 19 shared + 270 server + 98 web tests, coverage server 98.3 % /
  web 100 % lines, SonarQube PASSED, gitleaks clean, CI 6/6. Squash-merged with owner
  approval. A transient GitHub HTTP 408/502 blocked the last push for a while.

## 2026-10-24 — #8 HLS transcode (PR #29 merged, `76df1fd`)

- **Conception** — spec `docs/architecture/specs/hls-transcode.md`, sequence 02 and state
  05 refined, ADR-0006 with six owner-validated MCDA matrices: every Play posts
  `/playback/sessions`, the server confirms direct play with `directPlayMime` or opens an
  in-memory HLS session; H.264/AAC copied, the rest re-encoded; MPEG-TS EVENT playlist.
- **Implementation** — pure `ffmpeg-args`, `transcoder` (only child-process egress), a
  `SessionManager` (limit reserved before any await, 60 s idle watchdog, crash and close
  cleanup, start-up removal of FFmpeg-owned `session-*` dirs only), session routes with a
  name whitelist. Web: Play for every file with video, hls.js 1.7.3 loaded on demand and
  preferred over native HLS (Chromium claims HLS it cannot demux), one session per player
  (StrictMode-safe), 20 s heartbeat.
- **Reviews** — local review: 4 Must fixed (session-limit race, `rm -rf` of a configurable
  dir, S6819, stale docs). Codex: 9 findings over 5 rounds, 8 fixed (cover art in ffprobe +
  re-probe migration 0003, integer session limit, even scaled height, owned-dir cleanup,
  tool text leaked into four docs, native HLS errors), 1 deferred to #28. CodeQL
  `js/missing-rate-limiting` on the `onReady` hook dismissed as a false positive (owner,
  A 480).
- **Gate** on `c67eef6` — 16 shared + 245 server + 67 web tests, coverage server 98.3 % /
  web 100 % lines, SonarQube PASSED, gitleaks clean, CI 9/9. QA: real HEVC + AC-3 MKV via
  HLS in Chromium and Firefox, close and idle cleanup verified
  (`qa/2026-10-23-issue-8-hls-transcode/`). Squash-merged with owner approval.
- **Filed** — #26 (*arr tools explanation session), #27 (rename to PopCornTV: .com for
  sale, npm and GitHub names used by torrent projects), #28 (FFmpeg reaping on crash,
  input check/open race).

## 2026-10-23 — #7 direct play (PR #22 merged, `aadad38`)

- **Conception** — the spec `docs/architecture/specs/direct-play.md` and the sequence
  `02-sequence-direct-play.md` are in place, and the component diagram is updated.
  ADR-0005 is owner-validated: a pure `decidePlayback` in shared fed by `canPlayType`
  (A 485 vs session 375), and an own single-range route (A 475 vs `@fastify/send` 355).
- **Implementation** — `GET /media/:id/file` answers 200, 206, 416 or 404
  `media_not_found`. The path guard re-runs on every request, then the file is opened
  once with `O_NOFOLLOW` and streamed from that handle. A malformed or multi-range header
  gets 200 (RFC 9110). `isAtOrUnderRoot` is now shared. The web gets a Play button in
  `DetailDialog`, one per episode for a series, and a native `<video>` player in a nested
  `<dialog>`. React propagates `close`, so the detail dialog guards it.
- **Gate** — 16 shared + 191 server + 42 web tests, coverage ≥ 98 %, gitleaks clean,
  CI 9/9. QA: play and seek checked in Chromium and Firefox
  (`qa/2026-10-23-issue-7-direct-play/`). Codex hit its quota, so the owner asked for a
  local `/code-review` (high) instead. It found no bug and 2 cleanups, both applied.
- **Owner decisions** — the empty `<track>` was dropped and S4084 accepted in SonarQube
  (B 380), and SonarQube then PASSED. The per-request guard cost is kept (A 450).
  Squash-merged with owner approval.
- **Filed** — #23 (direct-play follow-ups: ETag/If-Range, HEAD, bit depth, autoplay hint)
  and #24 (WebVTT subtitles).

## 2026-10-23 — #5 catalog grid (PR #20 merged, `b3a3afa`)

- **Conception** — the spec `docs/architecture/specs/catalog-grid.md` covers a benchmark of
  Plex, Jellyfin, Netflix, Disney+ and Prime, plus UC3 / UC4. The catalog diagrams (use case,
  sequence, component, controls state) are in place. ADR-0004 holds the design tokens:
  palette A 480, Inter 450, reducer 440. Its v2 adds discreet gold, navy and violet accents
  plus motion tokens. The vision now records coexistence with the *arr tools (450 / 380 / 170).
- **Implementation** — the React catalog has a hero, rows by type, genre and top rated, and
  progressive-disclosure controls. It also has a native `<dialog>` detail view whose
  openings are versioned by a `seq` against the queued close event. No new server endpoint
  was added (YAGNI).
- **Gate** — 33 web tests at 100 % lines. The Playwright smoke passed 8/8 repeats. SonarQube
  PASSED after 7 fixes (S6819, S6847, S4624). CI was 12/12 green. The Codex P2 findings were
  fixed and answered inline. QA rounds 1–3 are in `qa/2026-10-23-issue-5-catalog-grid/`.
  Squash-merged with owner approval.
- **Filed** — #18 (users, email verification, remote access) and #19 (cast to LAN devices).

## 2026-10-23 — #4 TMDB metadata (PR #16 merged, `dfaaa61`)

- **PR review** — CodeQL raised 2 alerts and Codex 15 findings over five rounds. All were
  fixed and answered inline; the sixth Codex round was clean. Owner MCDA decisions:
  `@fastify/static` for the artwork route (B 430), read access token only (B 450),
  `parsed_title` grouping key with migration 0002 (B 445), one `LibraryLock` shared by scan
  and enrich (A 445). Other fixes: revisits keep the stored match, a single TMDB request
  queue per server, an image cap enforced while streaming, poster / backdrop / stills
  downloaded sequentially.
- **Final gate (2219a4c)** — 157 tests, 98.05 % stmts, SonarQube PASSED, gitleaks clean,
  CI 9/9. QA replayed with the TMDB double (`qa/2026-10-23-issue-4-pr-review/`). The 429
  retry and the lock were exercised. One start-up warn was fixed by creating `ARTWORK_DIR`
  at boot. Squash-merged with owner approval; issue #4 is Done.

- **Conception gate** — Cockburn spec UC2 (`docs/architecture/specs/tmdb-metadata.md`),
  sequence diagram `02-sequence-enrich-metadata.md`, class / component / data-flow updates,
  ADR-0003 with five MCDA matrices (TMDB v3 verified through Context7): plain `fetch`
  client (A 450/500), id-first then title + year with a ±1 retry (A 460), scalar columns +
  JSON `genres` / `cast` on `media` with documentary derived from genre 99 (A 470), poster
  `w500` + backdrop `w1280` cached by digest under `ARTWORK_DIR` and served by
  `GET /artwork/:file` (A 455), scan chains the enrichment + `POST /libraries/:id/enrich
  { refresh }` with sequential requests and one 429 retry (A 480). Owner validated the five
  A options as proposed (`0a83afb`).
- **Implementation** (`fabd3bc`) — `src/metadata/`: zod-validated TMDB client (single HTTP
  egress, injected `fetch`), pure matcher / mapper, artwork cache (write-then-rename,
  digest names), repository, service, routes; migration `0001_tmdb-metadata` (nullable
  columns only); `ScanReport.metadata`; shared contracts; README / `.env.example` /
  CHANGELOG / CLAUDE.md. 135 tests.
- **Local review (`review-local` on fabd3bc)** — five dimensions reconciled in
  `docs/architecture/review-local.md`: 7 Must (2 SonarQube smells, 5 stale doc claims),
  20 Should, 11 Nice. All Must + Should applied: image downloads capped at 10 MB, base URL
  pinned to `https://image.tmdb.org` with no redirect, bounded provider strings, a
  rescanned changed file is looked up again, a series with a newly added episode is
  pending again, absent episodes keep their fields (`markLookedUp`), failures logged
  through an injected logger, deterministic concurrency tests, `sequentially()` helper
  (SonarQube S9382 forbids `await` in a loop, the global TS rule forbids `.then()`
  chains). Tests 135 → 146, coverage 98.3 % stmts / 93.5 % branches, doc coverage 100 %,
  SonarQube PASSED, gitleaks clean. QA with a **mocked TMDB** (no key available):
  `docs/architecture/qa/2026-10-23-issue-4-tmdb-metadata/`. Nice items filed as issue #15.

## 2026-10-22 → 2026-10-23 — #3 Library scan (PR #14 merged)

- **Merged** — PR #14 squash-merged into `main` on 2026-10-23 as `1763c9c`, closing #3.
  The Nice-to-have findings of the local review are tracked in issue #13.

- **Conception gate** — textual Cockburn spec UC1 (`docs/architecture/specs/library-scan.md`),
  sequence diagram `02-sequence-scan-library.md`, ADR-0002 file-naming parser: own regex
  parser (A, 445/500) vs `@ctrl/video-filename-parser` (B, 315) vs `parse-torrent-title`
  (C, 315); owner asked for a deeper analysis, both libraries were run on nine Plex-style
  names (neither reads folder context or provider-id tags), then validated A. Owner
  direction: follow the Plex and Jellyfin naming conventions (ids, editions, parts,
  episode ranges, specials, extras folders) — recorded in the spec.
- **Implementation** — Drizzle + better-sqlite3 schema (`libraries`, `media`, `streams`),
  migration `0000_library-scan`, pure name parser and path guard, `ffprobe` runner as the
  single process egress, scanner (idempotent on size + mtime, deletes missing files,
  reports skipped files with a reason), routes with zod validation. 37 unit tests,
  coverage 95.7 % lines / 90.9 % branches (threshold 80 % in `vitest.config.ts`).
- **QA** — real server + `ffprobe 8.0.1` on a generated fixture (corrupt file, extras folder,
  symlink to `/etc`): `docs/architecture/qa/2026-10-22-issue-3-library-scan/`.
- **Local review (2026-10-23, `review-local` on 57d355c)** — five dimensions reconciled in
  `docs/architecture/review-local.md`: 6 Must, 14 Should, 12 Nice. Gate RED on doc
  coverage (78 %) and the Must list. All Must + Should applied: a present file is never
  pruned (seen before probing; no pruning while a directory is unreadable or the root is
  empty), the guard's real path is what gets probed and stored, pruning diff in JS with
  chunked deletes (SQLite bind limit), **owner decision Must 4 (MCDA A 440/500)**: library
  roots confined under `MEDIA_ROOT`, `HOST` defaults to `127.0.0.1` (Docker sets
  `0.0.0.0`), API exposes `relativePath` instead of the absolute path, generic 500
  handler, series keyed by title + year, parser regex fixes (part separator, plausible
  year, anchored edition suffix, resolution labels, extras only below the title folder,
  show folder wins), `as const` kind lists shared by zod and Drizzle, JSON column mode,
  docs re-aligned (ADR-0002 arithmetic 445 → 455, diagrams 02/03/04, spec). The schema
  change was folded into the single initial migration `0000_library-scan` (nothing
  deployed yet; owner decision, MCDA A 440/500 vs keeping a `0001` ALTER). SonarQube then failed on 7 new code smells
  (regex backtracking, cognitive complexity, `await` in a loop) — cleared in `f5788f3`
  (gate PASSED, 0 issue). Tests 37 → 82, coverage 98.0 % stmts / 95.0 % branches, doc
  coverage 100 %. Second QA pass `qa/2026-10-23-issue-3-library-scan-r2/`. Nice items
  filed as a follow-up issue. Gotcha: pass the SonarQube token through an exported
  variable, not `VAR=… cmd -D…="$VAR"` (zsh expands the argument first → 401).
- **PR #14 review + CI (2026-10-23)** — Codex findings fixed in `477b1f0`: an unreadable
  file disables pruning (P1), the library root's real path is checked against the real
  `MEDIA_ROOT` at scan time (P2), the relative path joins the unchanged fingerprint and a
  second link to a seen file is reported `duplicate` (P2). CI then exposed that the Docker
  image never started: `pnpm deploy` v10 refuses non-injected workspaces (`--legacy`) and
  Node refuses to strip types under `node_modules`, so `@popcorno/shared` now builds to
  `dist/` (types from `src/`, Vitest aliases `src/`) — `f2c8e12`. Trivy image then blocked
  on 17 fixed Debian CVEs (perl, pcre2, gnutls, libcap) the node base image lags behind:
  `apt-get upgrade` in the runtime layer, DL3005 waived inline with the reason. Lesson: a
  local image build is verified by running the container (`/health`, `/proc/1/status`),
  not by its exit code.

## 2026-10-22 — Project bootstrap

- **Project created** — name chosen among plaidou / popcorno / zapette (owner pick:
  popcorno; one homonym on GitHub, unrelated). Folder `~/Documents/02_personal/popcorno`,
  repository initialised on `main`.
- **Decisions**:
  - `stack` — all-TypeScript pnpm monorepo (Fastify + React/Vite + SQLite/Drizzle, FFmpeg
    as an external process). MCDA 460/500 vs Go + React 335 and Rust + React 245; see
    ADR-0001. Fallback: Go server (B), a design change, not a drop-in.
  - `scope` — the product serves the owner's own files only; no content source integrated.
- **GitHub** — public repository `benoit-bremaud/popcorno` created, initial commit
  `d86ad31` pushed to `main` (the only direct commit on `main`: bootstrap). GitHub Project
  #71 "popcorno" linked (Status: Todo / In Progress / Done). Milestone `v0.1.0 — MVP`
  with the seven MVP issues #3, #4, #5, #7, #8, #9, #10 (scan, TMDB, catalog, direct
  play, HLS, resume, profiles), all on the board in Todo. Dependabot opened its first
  action bumps the same minute (#1, #2, #6).
- **Scaffold** — repo skeleton (README, LICENSE MIT, CLAUDE.md, this log, CHANGELOG,
  SECURITY), pnpm workspace (`apps/server`, `apps/web`, `packages/shared`), ESLint +
  Prettier + Vitest, CI (`ci`, `gitleaks`, `codeql`, `dependency-review`, `scorecard`,
  `docker-security`), Dependabot, hardened Dockerfile + compose, SonarQube properties,
  vision document, first UML study of the `playback` feature, ADR-0001.
