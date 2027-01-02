# syntax=docker/dockerfile:1.28
# check=error=true
FROM mcr.microsoft.com/dotnet/sdk:11.0.101-alpine3.24@sha256:92a0af16d2c12d44bcbac29e985153764654e7242a42f3627cb5e03aa0a71a73 AS source
WORKDIR /src
ADD --checksum=sha256:e64fd88a9cc31c7737b049b606bf412f6e7d9042d1c0c50e17f3862f9506a4fc https://api.github.com/repos/Radarr/Radarr/tarball/af772b051ac27a0615c7f8b7f78622b6dc183be0 /tmp/radarr.tar.gz
RUN tar -xzf /tmp/radarr.tar.gz --strip-components=1 -C /src

FROM source AS backend
# Rebuild the entire dependency graph, including its accurate dependency manifests.
RUN test "$(grep -c 'Include="SixLabors.ImageSharp" Version="3.1.12"' src/NzbDrone.Core/Radarr.Core.csproj)" = 1 \
    && sed -i 's/Include="SixLabors.ImageSharp" Version="3.1.12"/Include="SixLabors.ImageSharp" Version="3.2.0"/' src/NzbDrone.Core/Radarr.Core.csproj
# Raise the .NET 10.0.15 train (runtime packs, framework packages, Microsoft.Bcl.Cryptography
# pulled transitively at 10.0.2) to the 10.0.16 security release (#503).
RUN test "$(grep -c '"version": "10.0.404"' global.json)" = 1 \
    && sed -i 's/"version": "10.0.404"/"version": "10.0.405"/' global.json \
    && find src -name '*.csproj' -exec grep -l 'Version="10.0.15"' {} + > /tmp/train \
    && test "$(wc -l < /tmp/train)" = 5 \
    && find src -name '*.csproj' -exec sed -i 's/Version="10.0.15"/Version="10.0.16"/' {} + \
    && sed -i 's|<PackageReference Include="System.Security.Cryptography.Pkcs" Version="10.0.16" />|&\n    <PackageReference Include="Microsoft.Bcl.Cryptography" Version="10.0.16" />|' src/NzbDrone.Core/Radarr.Core.csproj \
    && test "$(grep -c 'Include="Microsoft.Bcl.Cryptography" Version="10.0.16"' src/NzbDrone.Core/Radarr.Core.csproj)" = 1
RUN --mount=type=secret,id=sixlabors,required=true \
    dotnet publish src/NzbDrone.Console/Radarr.Console.csproj \
    -c Release -f net10.0 -r linux-musl-x64 --self-contained true \
    -p:RuntimeIdentifiers=linux-musl-x64 -p:Platform=Posix -p:SolutionDir=/src/src/ \
    -p:AssemblyVersion=7.0.3.10912 -p:AssemblyConfiguration=popcorntv-local \
    -p:Deterministic=true -p:SixLaborsLicenseFile=/run/secrets/sixlabors -o /out \
    && dotnet publish src/NzbDrone.Mono/Radarr.Mono.csproj \
    -c Release -f net10.0 -r linux-musl-x64 --self-contained true \
    -p:RuntimeIdentifiers=linux-musl-x64 -p:Platform=Posix -p:SolutionDir=/src/src/ \
    -p:AssemblyVersion=7.0.3.10912 -p:AssemblyConfiguration=popcorntv-local \
    -p:Deterministic=true -p:SixLaborsLicenseFile=/run/secrets/sixlabors -o /out

FROM backend AS regression
RUN --mount=type=secret,id=sixlabors,required=true \
    dotnet test src/NzbDrone.Core.Test/Radarr.Core.Test.csproj \
    -c Release -f net10.0 -r linux-musl-x64 \
    --filter FullyQualifiedName~ImageResizerFixture \
    -p:RuntimeIdentifiers=linux-musl-x64 -p:Platform=Posix -p:SolutionDir=/src/src/ \
    -p:AssemblyVersion=7.0.3.10912 -p:AssemblyConfiguration=popcorntv-local \
    -p:Deterministic=true -p:SixLaborsLicenseFile=/run/secrets/sixlabors \
    --logger 'trx;LogFileName=imagesharp.trx' --results-directory /tmp/regression \
    && grep -q '<Counters total="2" executed="2" passed="2" failed="0"' /tmp/regression/imagesharp.trx

FROM node:26.15.1-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e AS frontend
WORKDIR /src
COPY --from=source /src/ /src/
RUN corepack enable && corepack prepare yarn@1.22.22 --activate \
    && yarn install --frozen-lockfile --non-interactive --network-timeout 120000 \
    && yarn run build --env production

# The base supplies only the init and OS packages; its own .NET app (and the HIGH findings in its
# deps.json) is replaced below. Scan a base repin on the rebuilt image, never on the base alone.
FROM lscr.io/linuxserver/radarr:nightly-7.1.0.10947-ls36@sha256:943aa63178b50eb7489f66a1e850fdb60601c35b644cc2e5b6186a493e046fd0 AS runtime
# Keep the reviewed application/base; correct only the vulnerable native OS packages (#464, #472,
# #503; sqlite-libs: CVE-2026-154739, CVE-2026-154740).
RUN apk add --no-cache libxml2=2.13.9-r5 \
    busybox=1.37.0-r35 busybox-binsh=1.37.0-r35 ssl_client=1.37.0-r35 \
    libcrypto3=3.5.10-r0 libssl3=3.5.10-r0 krb5-libs=1.22.5-r0 sqlite-libs=3.54.1-r2
# Preserve the vendor's init/native OS packages, replace its complete published app.
RUN rm -rf /app/radarr/bin && mkdir -p /app/radarr/bin
COPY --from=backend /out/ /app/radarr/bin/
COPY --from=frontend /src/_output/UI/ /app/radarr/bin/UI/
COPY --from=source /src/LICENSE /app/radarr/bin/LICENSE
LABEL org.opencontainers.image.source="https://github.com/Radarr/Radarr" \
    io.popcorntv.libxml2="2.13.9-r5" \
    org.opencontainers.image.revision="af772b051ac27a0615c7f8b7f78622b6dc183be0" \
    io.popcorntv.radarr.imagesharp="3.2.0" \
    org.opencontainers.image.version="7.0.3.10912-popcorntv-local"
USER 1000:1000
HEALTHCHECK --interval=5s --timeout=3s --start-period=20s --retries=24 \
    CMD ["curl", "--fail", "--silent", "--max-time", "2", "http://127.0.0.1:7878/ping"]
