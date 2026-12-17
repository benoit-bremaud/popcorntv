# syntax=docker/dockerfile:1.28
# check=error=true
FROM golang:1.27.5-alpine3.24@sha256:73ccbb50bd7aee45389a12248d61e76f144a841429551fd6208201b535b09868 AS build
WORKDIR /src
ADD --checksum=sha256:8349498e14b9b5ae7cba3bd2547d1d45bb15f3195713778272b71542aebf5f3d https://api.github.com/repos/qdm12/gluetun/tarball/v3.41.3 /tmp/gluetun.tar.gz
RUN tar -xzf /tmp/gluetun.tar.gz --strip-components=1 -C /src
# Checked-in manifests replace upstream's to raise vulnerable modules; -mod=readonly pins them.
COPY deploy/local-retrieval/gluetun/go.mod deploy/local-retrieval/gluetun/go.sum ./
ENV CGO_ENABLED=0 GOMAXPROCS=2 GOTOOLCHAIN=local
RUN --mount=type=cache,target=/go/pkg/mod \
    --mount=type=cache,target=/root/.cache/go-build \
    go test -mod=readonly ./internal/firewall/... ./internal/configuration/settings/... ./internal/wireguard/...
RUN --mount=type=cache,target=/go/pkg/mod \
    --mount=type=cache,target=/root/.cache/go-build \
    go build -mod=readonly -trimpath -buildvcs=false \
    -ldflags="-s -w -X main.version=v3.41.3-popcorntv.3 -X main.commit=3d1e20c5551e9cae1f9d938dc7b7214a6987f27e" \
    -o /out/gluetun-entrypoint ./cmd/gluetun

FROM alpine:3.25.0@sha256:69447917796609cfd4bc55d0e4989e311549510ca3c5ee4eb768e25dce5f78bc
LABEL org.opencontainers.image.source="https://github.com/qdm12/gluetun" \
    org.opencontainers.image.revision="3d1e20c5551e9cae1f9d938dc7b7214a6987f27e" \
    org.opencontainers.image.version="v3.41.3-popcorntv.3"
# Root and NET_ADMIN are confined to the VPN appliance. The separate client is non-root.
# Only kernel WireGuard is supported. Stable Gluetun unconditionally probes OpenVPN's
# version; the compatibility alias reports its actual version without changing the tunnel.
# The pinned base predates fixed musl/zlib packages; upgrade before runtime qualification.
RUN apk upgrade --no-cache && \
    apk add --no-cache ca-certificates=20261020-r0 iptables=1.8.13-r0 \
    iptables-legacy=1.8.13-r0 tzdata=2026f-r0 openvpn=2.7.10-r0 \
    wireguard-tools-wg=1.0.20260223-r0 && \
    ln -s /usr/sbin/openvpn /usr/sbin/openvpn2.6 && mkdir /gluetun
COPY --from=build /out/gluetun-entrypoint /gluetun-entrypoint
# Root is required for the tunnel interface and firewall (ADR-0035, waiver re-check #456).
# hadolint ignore=DL3002
USER 0:0
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=12 CMD ["/gluetun-entrypoint", "healthcheck"]
ENTRYPOINT ["/gluetun-entrypoint"]
