# syntax=docker/dockerfile:1.28
# check=error=true
FROM golang:1.27.5-alpine3.24@sha256:73ccbb50bd7aee45389a12248d61e76f144a841429551fd6208201b535b09868 AS guard-check
WORKDIR /src
ENV CGO_ENABLED=0 GOMAXPROCS=2 GOTOOLCHAIN=local
SHELL ["/bin/ash", "-eo", "pipefail", "-c"]
COPY deploy/local-retrieval/client-guard/go.mod deploy/local-retrieval/client-guard/go.sum ./
# Modules live in this layer, not a cache mount: a pruned cache must never break the offline steps.
RUN go mod download
COPY deploy/local-retrieval/client-guard/ ./
# Pure instruction/startup/mount-policy tests never install a live filter, mount or client.
RUN --network=none --mount=type=cache,target=/root/.cache/go-build \
    test -z "$(gofmt -l .)" && go vet -mod=readonly ./... && \
    go test -mod=readonly -coverprofile=/tmp/coverage.out ./... && \
    go tool cover -func=/tmp/coverage.out | awk '/^total:/ { if ($3+0 < 80) exit 1; found=1 } END { if (!found) exit 1 }'

FROM guard-check AS guard-build
RUN --network=none --mount=type=cache,target=/root/.cache/go-build \
    go build -mod=readonly -trimpath -buildvcs=false -ldflags="-s -w" -o /out/client-quota-guard . && \
    go build -mod=readonly -trimpath -buildvcs=false -ldflags="-s -w -X main.role=client-health" -o /out/client-health-guard . && \
    go build -mod=readonly -trimpath -buildvcs=false -ldflags="-s -w -X main.role=client-http" -o /out/client-http-guard . && \
    go build -mod=readonly -trimpath -buildvcs=false -ldflags="-s -w -X main.role=client-metainfo" -o /out/client-metainfo-guard . && \
    go build -mod=readonly -trimpath -buildvcs=false -ldflags="-s -w -X main.role=client-prowlarr" -o /out/client-prowlarr-guard . && \
    go build -mod=readonly -trimpath -buildvcs=false -ldflags="-s -w -X main.role=client-upload" -o /out/client-upload-guard . && \
    go build -mod=readonly -trimpath -buildvcs=false -ldflags="-s -w" -o /out/client-view-promote ./cmd/client-view-promote && \
    go build -mod=readonly -trimpath -buildvcs=false -ldflags="-s -w -X main.operation=quota-read" -o /out/client-quota-read ./cmd/client-view-promote && \
    go build -mod=readonly -trimpath -buildvcs=false -ldflags="-s -w -X main.operation=quota-readonly" -o /out/client-quota-readonly ./cmd/client-view-promote && \
    go build -mod=readonly -trimpath -buildvcs=false -ldflags="-s -w -X main.operation=film-create" -o /out/client-film-create ./cmd/client-view-promote

FROM lscr.io/linuxserver/qbittorrent:5.3.0_v2.1.2-ls487@sha256:3d4c4545d51a690a0df15a2ff99038823a88a9822df8e794526447b9afbd7384
# The pinned base predates fixed Alpine packages (#600). The bake target passes the day's date,
# so a cached layer never hides a newer fix.
ARG APK_UPGRADE_DATE=unset
RUN echo "apk upgrade layer of ${APK_UPGRADE_DATE}" && apk upgrade --no-cache
COPY --from=guard-build --chmod=0555 /out/client-quota-guard /usr/local/bin/client-quota-guard
COPY --from=guard-build --chmod=0555 /out/client-health-guard /usr/local/bin/client-health-guard
COPY --from=guard-build --chmod=0555 /out/client-http-guard /usr/local/bin/client-http-guard
COPY --from=guard-build --chmod=0555 /out/client-metainfo-guard /usr/local/bin/client-metainfo-guard
COPY --from=guard-build --chmod=0555 /out/client-prowlarr-guard /usr/local/bin/client-prowlarr-guard
COPY --from=guard-build --chmod=0555 /out/client-upload-guard /usr/local/bin/client-upload-guard
COPY --from=guard-build --chmod=0555 /out/client-view-promote /usr/local/bin/client-view-promote
COPY --from=guard-build --chmod=0555 /out/client-quota-read /usr/local/bin/client-quota-read
COPY --from=guard-build --chmod=0555 /out/client-quota-readonly /usr/local/bin/client-quota-readonly
COPY --from=guard-build --chmod=0555 /out/client-film-create /usr/local/bin/client-film-create
COPY --chmod=0444 scripts/retrieval-upload.sh /usr/local/libexec/retrieval-upload.sh
LABEL io.popcorntv.retrieval.quota-guard.version="2" \
    io.popcorntv.retrieval.view-helper.version="1" \
    io.popcorntv.retrieval.quota-reader.version="1" \
    io.popcorntv.retrieval.readonly-quota-reader.version="1" \
    io.popcorntv.retrieval.film-creator.version="1"
# Operator-owned config and tmpfs mounts must already belong to the selected non-root UID.
USER 1000:1000
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=12 CMD ["/usr/local/bin/client-health-guard"]
ENTRYPOINT ["/usr/local/bin/client-quota-guard"]
CMD []
