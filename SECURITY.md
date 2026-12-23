# Security

Security reporting, local verification and runtime protections for PopcornTV.

## Reporting

Open a private security advisory on GitHub (Security → Advisories → Report a
vulnerability). Do not open a public issue for a vulnerability.

## Local security checks

| Tool              | Scope                                           | Blocking |
| ----------------- | ----------------------------------------------- | -------- |
| Gitleaks          | Secrets, full history, every push + weekly      | yes      |
| Semgrep CE        | Application and infrastructure source           | yes      |
| OSV               | Both pnpm and uv dependency lockfiles            | yes      |
| Hadolint          | Dockerfile lint (`make lint-docker`)            | yes      |
| Trivy config      | Dockerfile misconfigurations                    | yes      |
| Trivy image       | HIGH/CRITICAL CVEs, fixed or not, in the image  | yes      |
| SonarQube         | Quality gate + coverage (local, pre-merge)      | yes      |

Accepted Trivy findings live in `.trivyignore.yaml`, each scoped (`paths`), time-boxed
(`expired_at`) and justified (`statement`); OS packages are scoped by `purls`, as they have no
file path. The current entries are unfixed HIGH CVEs in Debian 13 base packages outside the
media path, except glibc, which Node loads (see the header of `.trivyignore.yaml`).
The only other ignore file is `deploy/local-discovery/.trivyignore.yaml`: CVE-2026-142212 in six
manifests of the local discovery Prowlarr image, until 2027-01-21 (#551). It never applies to the
application, Pi staging or acquisition images.
The image scan runs without `--ignore-unfixed` (audit SA-03), so a new
unfixed CVE fails it until fixed or accepted here; the entries expire for a re-check (#116).

FFmpeg and ffprobe are a static upstream build (`mwader/static-ffmpeg`, pinned by tag and
digest in the `Dockerfile`, bumped by Dependabot), not Debian packages: Debian's FFmpeg
carried unfixed decoder CVEs on both Debian 12 and 13 (#110). Trivy cannot see a static
binary nor the ~50 libraries it links statically (dav1d, libvpx, libass, libxml2, openssl…),
so they are tracked by hand (#116): on each bump, check the FFmpeg security page and the
upstream `wader/static-ffmpeg` commit log for library updates. The build fails if the binary
drifts from the pinned version. Accepted risk: a library fix reaches the image only when a
new versioned tag is cut and pinned here.

Not scanned: third-party images referenced from `docker-compose.yml` (reviewed by hand on
Dependabot bumps).

## Runtime posture

- The container runs as a numeric non-root user with a `HEALTHCHECK` on `GET /health`.
- Secrets (TMDB key) come from environment variables only; `.env*` files are gitignored.
- Media paths are resolved under `MEDIA_ROOT` and validated against path traversal before
  any file is served or handed to FFmpeg.
- Every FFmpeg and ffprobe input is confined to the `file` protocol and the
  `matroska,mov,avi,mpegts` demuxers, so a crafted file cannot open URLs, sibling files or
  a rarely used parser (ADR-0028).

## Dependency hardening

`picomatch` 4.0.7 carries a local patch that refuses every repeated extglob, added on
2026-11-17 against GHSA-fc5q-39xc-vjpf. That advisory was withdrawn on 2026-11-18; on
2026-12-09 the owner retired its classification and expiry and kept the patch as hardening
(#472). No advisory is classified or ignored: any OSV finding fails the gate.

`node scripts/check-dependencies.mjs` verifies the exact patch and installed parser
fingerprints, package identity, installation paths and matcher behavior, then refuses every
scanner finding. The signed gate executes this check after a frozen installation. See the
operational contract in `docs/architecture/specs/local-gate-operation.md`.

## Local discovery review boundaries

On 2026-11-18 the owner approved individual Sonar dispositions for the local
discovery topology in PR #351. Seven findings are accepted in this scope:
private/loopback HTTP (two), operator toolchain PATH trust (two), the bounded
RFC1918 allocation pool, termination control flow and categorical logging
without sensitive tracebacks. One return-type finding on `dataclasses.replace`
is a reviewed false positive; strict typing remains enforced.

HTTP destinations remain confined to validated private Docker addresses or
loopback publication, with proxies disabled, redirects refused, authentication
enforced and effective network/container ownership inspected. Tool execution
trusts the operator's pinned mise environment. These boundaries do not protect
against a compromised host administrator or operator account and do not extend
to remote exposure.

The follow-up work remains open in [#352](https://github.com/benoit-bremaud/popcorntv/issues/352)
for project refinement, including transport and executable provenance hardening,
deployment network bounds, termination guarantees and safe diagnostics. Reassess
the dispositions whenever the deployment trust boundary or corresponding code
changes. They change no test threshold, scanner rule or exact-head gate requirement.
