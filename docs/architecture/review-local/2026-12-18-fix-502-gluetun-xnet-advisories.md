# Local review — popcorntv (branch fix/502-gluetun-xnet-advisories)

The pre-push review of the combined advisory fix: `golang.org/x/net` and the Go builder raised in the
Gluetun image (#502), semver and vite raised in the pnpm lock (#490, cherry-picked from PR #501).

- Date: 2026-12-18
- Commits: 035c547 (round 1), 861cf34 (round 2), d428cba (round 3)
- Scope: branch diff `origin/main...HEAD` — `deploy/local-retrieval/` (`gluetun/go.mod`,
  `gluetun/go.sum`, `gluetun.Dockerfile`, `docker-bake.hcl`, `compose.json`, `README.md`),
  `apps/web/package.json`, `pnpm-lock.yaml`, `PROJECT_LOG.md`, the #328 QA record
- Checks run: adversarial (fresh reviewer, two rounds) · CI mirror (`just check`) · Trivy image and
  source scans · `go mod tidy -diff` and `go mod verify` · secrets · diff read
- Verdict: ship · Must 0 · Should 2 (fixed) · Nice 3 (fixed or handled at PR time)

## Adversarial review (#236)

- Round 1 on `035c547` (#502 commit only): Must 0 · Should 2 · Nice 2 · Push gate: open for that SHA.
- Round 2 on `861cf34` (`verify`): every round 1 finding fixed; the cherry-picked #490 commits are
  identical to 980d99c / 43486d9 / 9ba903b except for the log position (already two rounds on PR
  #501: Must 0, Should 0; Nice filed as #499) · Must 0 · Should 0 · Nice 1 · Push gate: open.
- Round 3 on `d428cba` (`verify`): the two Debian entries checked in a throwaway container
  (libsqlite3 linked only by liblastlog2, no sqlite3 shell; no dpkg-source or libdpkg-perl) · Must 0
  · Should 1 (pinned Gluetun image missing from the local daemon: rebuilt, same ID `sha256:9b2075c3…`,
  scan clean) · Nice 3 (header cites #502, statements state what was verified, this report) ·
  Push gate: open.
- Round 4 on `1f04562` (#503 absorbed, owner decisions: discovery images could not rebuild,
  `busybox=1.37.0-r32` gone; then Prowlarr / Radarr HIGH findings): Must 1 (README paragraph
  contradicted the spec) · Should 3 (spec tag sentence, Caddy MVS fallout unlisted, log record
  of the override) · Nice 2 · all fixed except the pin-consistency test (filed as #506) · real-container
  discovery journey passed with the new images.
- Optional second review (owner's own account): not run (never a gate step).

## Pre-merge gate (head SHA 861cf34)

| Step | Result |
|---|---|
| 0 CI mirror | n/a — no GitHub Actions (owner rule 2026-11-07) |
| 1 Tests | ✅ `just check` green on `5f7160d` (ci-runner) and on `861cf34` (reviewer): shared 162, server 1062, web 513, local-ci 350, retrieval-check 136 · Gluetun Go tests in the image build (firewall, settings, wireguard) |
| 2 Coverage | shared 100 % · server 97.48 % stmts / 93.97 % branches · web 98.61 % / 94.05 % (floor 80) · docs ⏸ deferred to `just gate` |
| 3 SonarQube | ⏸ deferred to `just gate` |
| 4 Secrets | ✅ gitleaks clean · diff read: module sums, image IDs, versions and lock entries only |
| 5 E2E/smoke | ⏸ deferred to `just gate` |

- Trivy 0.76.0: `make scan-source-security` clean; `make scan-docker-image
  IMAGE=popcorntv-gluetun:v3.41.3-pctv.4` clean (image `sha256:9b2075c3…`).
- `check-dependencies.mjs` (OSV): findings 0 on `pnpm-lock.yaml` (419 packages) and `uv.lock`.

- `just gate` on `dab739d`: every step green (SonarQube gate passed) except `make scan-docker-image`
  on the app image: two new unfixed HIGH Debian 13 CVEs, `libsqlite3-0` CVE-2026-119586 and `dpkg`
  CVE-2026-91094 (blocking main too). Owner decision (MCDA 485 / 500): two purl-scoped
  `.trivyignore.yaml` entries, expiry 2027-02-07, re-check #116, as for #110, #409 and #444. Image
  scan clean with them.

## 🔴 Must Have

_None._

## 🟡 Should Have

- `[adversarial]` · Round 1 `just check` overlapped the cherry-picks, so its result belonged to no
  SHA · fixed: re-run on `5f7160d` with the tree untouched, and again on `861cf34`.
- #483 `[adversarial]` · The ARM64 follow-up still targeted `.3` · fixed: issue body targets `.4`
  and lists what the `.2` candidate still carries.

## 🔵 Nice to Have

- `PROJECT_LOG.md` `[adversarial]` · The #502 entry did not name #503 · fixed: bullet added.
- `docs/architecture/qa/2026-11-26-issue-328-local-retrieval.md:46` `[adversarial]` · The `.3`
  row was not marked superseded · fixed.
- PR #501 `[adversarial]` · Still open though superseded · the combined PR closes #502 and #490;
  #501 is closed unmerged after the merge.

## ⚪ Disagree / Intentional

- `scripts/local_retrieval.py:63` `[adversarial]` · ARM64 pin unchanged · native ARM64 build is
  owner-run (#483); the startup scan refuses the vulnerable `.2` image, so the gap fails closed.
- `deploy/local-retrieval/gluetun/go.mod` `[adversarial]` · `golang.org/x/crypto/openpgp
  v0.1.0-deprecated // indirect` · written by `go mod tidy` for a ProtonMail test package; not
  linked into the binary (absent from the image's Trivy package list).

## Out of scope

- `deploy/local-discovery/ingress.Dockerfile` · Go 1.27.4 stdlib, `x/net` v0.62.0 in Caddy,
  busybox pins at `-r32` · filed as #503.

## Per-dimension summary

- Containers: conformant; pins, HEALTHCHECK and the root waiver unchanged; builder Go 1.27.5.
- Security: closes CVE-2026-97044 / 97047 (module and stdlib) and 97048 / 97049 / 97050 / 97053
  (stdlib) on AMD64, GHSA-rfgr-cjwv-66j6 (semver) and GHSA-p4f5-76q4-ffq7 (vite); ARM64 still on
  `.2` (#483).
- Docs: README, QA record and log updated.
