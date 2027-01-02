# syntax=docker/dockerfile:1.28
# check=error=true
FROM lscr.io/linuxserver/prowlarr:nightly-3.3.0.5894-ls41@sha256:89ea83327f0f7a6cee7097f0d479c3ce56fc9fa087862e179b5e6618d4acb608
# Upstream application on a digest-pinned base (repinned #503, #600); correct only the vulnerable
# native OS packages (#464, #472, #503; sqlite-libs: CVE-2026-154739, CVE-2026-154740).
RUN apk add --no-cache libxml2=2.13.9-r5 \
    busybox=1.37.0-r35 busybox-binsh=1.37.0-r35 ssl_client=1.37.0-r35 \
    libcrypto3=3.5.10-r0 libssl3=3.5.10-r0 sqlite-libs=3.54.1-r2
LABEL org.opencontainers.image.base.digest="sha256:89ea83327f0f7a6cee7097f0d479c3ce56fc9fa087862e179b5e6618d4acb608" \
    io.popcorntv.libxml2="2.13.9-r5"
USER 1000:1000
HEALTHCHECK --interval=5s --timeout=3s --start-period=20s --retries=24 \
    CMD ["curl", "--fail", "--silent", "--max-time", "2", "http://127.0.0.1:9696/ping"]
