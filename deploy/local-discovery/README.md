# Empty local discovery services

This separate installation provisions authenticated, locally patched Prowlarr and Radarr images without indexers, download clients, media mounts or external searches.

For the later #313 acquisition configuration, see the
[operator setup research](prowlarr-acquisition-setup.md). It does not convert this empty
installation or authorize external indexers here.

## Build prerequisites

Run commands from the repository root. Install Docker with Buildx/Compose and the
locked tools through `mise x -- just setup`. Obtain your own Six Labors license
from <https://licensing.sixlabors.com/>: the corrected ImageSharp package validates
it during compilation. The owner's Community license was received on 2026-11-14
and expires on 2028-02-12. That credential is not distributed with this project.
Keep the file outside the repository, readable only by your user. Never commit,
print or pass its contents as a build argument or environment variable.

```sh
mise x -- just discovery-build /absolute/path/to/sixlabors.lic
```

Bake pins the official source archive, compiler and runtime bases. The build
replaces Radarr's entire published application, compiles the dynamically loaded Linux
component, omits the disabled updater, and builds the UI from the same source revision. The
license is a required BuildKit secret, absent from build context and final image.
The custom assembly version/configuration identifies this local build; it is not
an upstream stable release. Source and base pins do not promise byte-identical
builds across future package-registry changes; scan the actual image every time.

Both application images pin native OS packages: `libxml2` `2.13.9-r5` for the six HIGH
findings of #464, `libcrypto3` / `libssl3` `3.5.10-r0` for #472, and `busybox` /
`busybox-binsh` / `ssl_client` `1.37.0-r35` for CVE-2026-124747 and CVE-2026-38754 (#503;
`-r32` for #472). Prowlarr keeps the upstream application on a digest-pinned base, repinned
for #600 to nightly `3.3.0.5894-ls41`, which has YamlDotNet 18.1.2. Radarr keeps its source rebuild, now
with SDK 10.0.405, its `10.0.15` packages raised to `10.0.16` and `krb5-libs=1.22.4-r0` /
`sqlite-libs=3.54.1-r1` in its runtime layer (#503). The ingress image gets the same busybox
and OpenSSL packages, Go 1.27.5 and checked-in Caddy manifests with `x/net` 0.64.0 (#503).
These corrections add no scanner waiver. Both images default to user `1000:1000`;
Compose still selects the operator's numeric UID/GID for the installation.

## Lifecycle

```sh
mise x -- just discovery-init
mise x -- just discovery-start
mise x -- just discovery-status
mise x -- just discovery-stop
```

The controller rejects remote Docker contexts. The state directory defaults to
ignored `data/local-discovery/`, with private credentials and installation
identity. Generated credentials expire after 90 days for operator rotation;
this is controller enforcement, not a claim of vendor-native key expiry. Once
they expire, `start` and `status` refuse and stop the owned services, so nothing
keeps listening on expired keys; `stop` remains available. There is no in-place
`rotate` action yet (#347): while the installation is still empty by
design, rotate by moving the stopped state directory aside and running
`discovery-init` then `discovery-start` again. Preserve the state directory when
stopping; do not reset another installation or delete an owner's configuration.

Startup scans all three images with the existing blocking HIGH/CRITICAL policy, with one
exception for Prowlarr (see below). Prowlarr
and Radarr are resolved to local immutable image IDs, checked for expected base/source
and patch metadata, scanned by ID and started by those same IDs, avoiding mutable tag
races. The rebuilt Caddy proxy follows the same immutable-ID rule. No automatic registry
pull is permitted for any custom image. Rebuild through `discovery-build` before startup;
the older unpatched local Radarr tag is not accepted as the corrected build.

Temporary exception (owner decision 2026-12-22, #551): `.trivyignore.yaml` in this folder
accepts CVE-2026-142212 (YamlDotNet 18.1.1) in six manifests of the local discovery Prowlarr
image. From 2027-01-21 the scan fails again, so `start` refuses; an instance already running
is only scanned at its next start. The exception never applies to the application, Pi staging
or acquisition images. To remove it, pin a Prowlarr image with YamlDotNet 18.1.2 or newer,
then delete the file, the `scan-discovery-prowlarr` and `check-discovery-prowlarr` targets, the
Prowlarr branch of `scan_discovery_image`, their tests, and the mentions in `SECURITY.md`, this
README and the topology spec.

Forms authentication is required from the first listen, including private bootstrap.
Bootstrap first runs without published ports, verifies empty configuration and
administrative authentication, and disables Radarr RSS grabbing. Only then does the fixed Caddy ingress publish
Prowlarr <http://127.0.0.1:19696> and Radarr <http://127.0.0.1:17878>.
Credentials remain in the private `*-credentials.json` files; no browser-facing
PopcornTV configuration contains these keys. Repeated startup validates completed
settings without overwriting owner edits.

## Failure diagnosis and acceptance

Diagnostics report categorical failures without API bodies or credential values.
Image scan reports are under ignored `.trivy/`. A failed `status` proof stops the
owned services. A failed startup preserves state
and attempts to withdraw published ports; failed withdrawal falls back to an
owned-service stop and explicitly reports an unconfirmed stop. SIGTERM follows
that cleanup path; SIGKILL and power loss require later operator reconciliation.

The controller's tests substitute the Docker boundary and use real private files
and local HTTP servers. Their success does not prove image startup, runtime
limits, TCP/DNS egress denial or restart persistence. Those require disposable
real-container acceptance as specified in
`docs/architecture/qa/cases/327-local-discovery.md`. This installation must stay
empty; source fixtures use a separate project, state and network. No Pi deployment
or PopcornTV deployment is performed by these recipes.


## Ingress and homelab boundary

The application containers stay on their internal-only network. Caddy alone gains
a second network, with a separately preflight-allocated subnet recorded in private
state. Effective network membership and loopback bindings must match the contract.
A Compose success with missing actual bindings is refused and withdrawn.

The build recipe also rebuilds official Caddy source at the pinned corrected
revision in `ingress.Dockerfile`; stock 2.11.9 failed the dependency scan. This
snapshot is for local acceptance. The Pi's existing central Caddy is configured
in `bb-homelab/services/caddy/`; this recipe does not alter it or the existing
PopcornTV staging Caddy. A Pi deployment needs separate ARM64/runtime validation.

To run the complete disposable acceptance journey after building:

```sh
mise x -- uv run --frozen --group ci python scripts/check_python_tests.py -q scripts/tests/test_discovery_runtime.py
```

It verifies private and published startup, actual limits, TCP/DNS isolation with
positive controls, restart, and two synthetic Torznab sources. One fixture then
returns 503; a fresh search must still reach the healthy source. Their download
URLs always return 410 and serve no media. These sources exist only in temporary
state and never enter the operator installation. Ephemeral loopback ports avoid
conflicts with the operator's fixed administration ports.
The search goes through the engine's relay on a temporary private socket, so the journey
must run as UID and GID 1000, with a short `TMPDIR` that is not a symbolic link.

For a diff that touches a discovery path, the full L2 gate requires
`SIXLABORS_LICENSE_FILE` to name your existing private license file: it rebuilds both
custom images and repeats real acceptance before issuing signed evidence. Any other
diff skips both steps and records `not-applicable` in the run evidence.
`LOCAL_CI_DISCOVERY=1` forces both steps on any head, with the same license file, and
records `run (forced)`. Never put license contents into that variable.

The build recipe includes the `radarr-regression` Bake target: the two pinned
upstream image-resize success/error tests must pass without skips. Final global
CI remains a separate pre-deployment milestone; targeted acceptance does not
certify the complete wishlist-to-watch workflow.
