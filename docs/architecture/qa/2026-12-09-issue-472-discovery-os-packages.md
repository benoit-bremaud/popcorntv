# Discovery native-package correction — #472

The three rebuilt discovery images clear seven HIGH Alpine findings with no waiver.

- Scope: local AMD64, empty discovery services, no source configured, no retrieval or Pi
  deployment.
- Branch: `chore/472-retire-picomatch-classification`, PR #473.
- Decision: fix in #473 rather than in a separate PR, owner accepted on 2026-12-09 (460/500;
  separate PR 420/500, waiver 215/500).

## Problem and correction

The gate on PR #473 rebuilt the discovery images because the PR touches `scripts/tests/`. Its
image scans refused startup on Radarr, then on the ingress: Alpine 3.24.4 shipped `busybox`,
`busybox-binsh` and `ssl_client` 1.37.0-r31 (CVE-2026-140044) and `libcrypto3` / `libssl3`
3.5.9 (CVE-2026-107494, CVE-2026-124709). Prowlarr has the same base packages.

Each runtime stage now installs `busybox`, `busybox-binsh`, `ssl_client` `1.37.0-r32` and
`libcrypto3`, `libssl3` `3.5.10-r0`, next to the existing `libxml2=2.13.9-r5` on Prowlarr and
Radarr. `apk add` runs without `--upgrade`: no unpinned dependency moves (`xz-libs` stays
5.8.4-r0). Application revisions and base digests are unchanged.

## Rebuilt image identities

Built with `just discovery-build`, scanned with `make scan-docker-image IMAGE=… TRIVY_EXIT=1`
(HIGH/CRITICAL), packages read with `apk info -v`.

| Image | Docker image ID | Scan | Packages |
|---|---|---|---|
| `popcorntv-prowlarr:3.1.0.5792-libxml2r5` | `52a980fadae7` | exit 0 | busybox, busybox-binsh, ssl_client 1.37.0-r32; libcrypto3, libssl3 3.5.10-r0; libxml2 2.13.9-r5 |
| `popcorntv-radarr:af772b0-imagesharp3.2.0-libxml2r5` | `466d42abc945` | exit 0 | same as Prowlarr |
| `popcorntv-discovery-ingress:7ce9f08` | `322e3c4e7ba6` | exit 0 | busybox, busybox-binsh, ssl_client 1.37.0-r32; libcrypto3, libssl3 3.5.10-r0 |

Tags and the `io.popcorntv.libxml2` label are unchanged, so an older unpatched image still
passes the label check; the image scan before every start refuses it.
