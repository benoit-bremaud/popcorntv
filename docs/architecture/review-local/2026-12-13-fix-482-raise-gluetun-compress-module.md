# Local review — popcorntv (branch fix/482-raise-gluetun-compress-module)

The pre-push review of the Gluetun manifest fix: `klauspost/compress` raised, OpenVPN pin raised,
AMD64 image rebuilt and re-pinned.

- Date: 2026-12-13
- Commit: 07bae47
- Scope: branch diff `origin/main...HEAD` — `deploy/local-retrieval/` (`gluetun/go.mod`,
  `gluetun/go.sum`, `gluetun.Dockerfile`, `docker-bake.hcl`, `compose.json`, `README.md`),
  `PROJECT_LOG.md`
- Checks run: adversarial (fresh reviewer) · containers (`docker-auditor`) · CI mirror (`just check`) ·
  Trivy image and source scans · secrets · diff read
- Verdict: ship after the Should fixes (applied) · Must 0 · Should 3 · Nice 2

## Adversarial review (#236)

- Round 1 on `07bae47`: Must 0 · Should 2 · Nice 0 · unverified 1 · Push gate: open
- Round 2: not needed for the gate (round 1 open); the Should fixes are docs only.

- Optional second review (owner's own account): not run (never a gate step).

## Pre-merge gate (head SHA 07bae47)

| Step | Result |
|---|---|
| 0 CI mirror | n/a — no GitHub Actions (owner rule 2026-11-07) |
| 1 Tests | ✅ `just check` green: shared 162, server 1062, web 513, local-ci 74, retrieval-check · Gluetun Go tests in the image build (firewall, settings, wireguard) |
| 2 Coverage | shared 100 % · server 97.48 % stmts / 93.97 % branches · web 98.61 % / 94.22 % (floor 80) · docs ⏸ deferred to the pre-merge run (`--push`) |
| 3 SonarQube | ⏸ deferred to the pre-merge run (`--push`) |
| 4 Secrets | ✅ gitleaks clean · no tracked env file · diff read: module sums, image IDs and package pins only |
| 5 E2E/smoke | ⏸ deferred to the pre-merge run (`--push`) |

- Trivy 0.76.0: `make scan-source-security` clean; `make scan-docker-image
  IMAGE=popcorntv-gluetun:v3.41.3-pctv.3` clean (image `sha256:22695624…`).
- Gate: `--push`: **pre-push green** — `just check` passed, SonarQube, doc coverage and E2E deferred.

## 🔴 Must Have

_None._

## 🟡 Should Have

- `deploy/local-retrieval/README.md:164` `[adversarial][docker]` · The ARM64 paragraph did not say
  that its Gluetun pin still names the `.2` candidate (compress v1.18.7, OpenVPN 2.7.7) · fixed:
  caveat sentence with #483.
- `deploy/local-retrieval/README.md:21` and `docs/architecture/qa/2026-11-26-issue-328-local-retrieval.md`
  `[adversarial]` · The `.3` image was called "tested" though never started with a tunnel · fixed:
  wording narrowed to build tests, scans and contract; Pending row added for the owner-run connected
  start on `.3`.
- `deploy/local-retrieval/README.md:25` `[docker]` · "The build includes pinned `wg`" lost its
  version qualifier · kept: the statement holds for every build since `.2`.

## 🔵 Nice to Have

- `deploy/local-retrieval/gluetun.Dockerfile:27` `[adversarial][docker]` · Exact `apk` pins on a
  rolling Alpine branch break rebuilds when a revision is dropped · pre-existing, filed as #484.
- `scripts/local-ci.py` (Semgrep step) `[adversarial]` · Not git-aware inside a worktree ·
  pre-existing, filed as #485.

## ⚪ Disagree / Intentional

- `scripts/local_retrieval.py:63` `[adversarial]` · ARM64 pin unchanged · native ARM64 build is
  owner-run (README § ARM64 artifact preparation); the startup scan refuses the vulnerable image,
  so the gap fails closed; #483.

## Per-dimension summary

- Containers: conformant; pins, HEALTHCHECK and the root waiver unchanged.
- Security: closes CVE-2026-116591 on AMD64; ARM64 still on the `.2` candidate (#483).
- Docs: README and log updated; ARM64 lag documented.
