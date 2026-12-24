group "default" {
  targets = ["gluetun"]
}

target "gluetun" {
  context = "."
  dockerfile = "deploy/local-retrieval/gluetun.Dockerfile"
  tags = ["popcorntv-gluetun:v3.41.3-pctv.4"]
  platforms = ["linux/amd64"]
  output = ["type=docker"]
}

// Local artifact only: requires an explicitly selected ARM64-capable builder.
// Never replaces the reviewed AMD64 image or publishes a registry tag.
target "gluetun-arm64" {
  inherits = ["gluetun"]
  tags = ["popcorntv-gluetun:v3.41.3-pctv.4-arm64"]
  platforms = ["linux/arm64"]
  output = ["type=oci,dest=data/build-artifacts/local-retrieval/gluetun-arm64.tar"]
}

// Separate inactive candidate: reviewed runtime pins and entrypoints stay unchanged.
target "client" {
  context = "."
  dockerfile = "deploy/local-retrieval/client.Dockerfile"
  args = { APK_UPGRADE_DATE = formatdate("YYYY-MM-DD", timestamp()) }
  tags = ["popcorntv-retrieval-client:5.3.0-guard.9"]
  platforms = ["linux/amd64"]
  output = ["type=docker"]
}

target "client-arm64" {
  inherits = ["client"]
  tags = ["popcorntv-retrieval-client:5.3.0-guard.9-arm64"]
  platforms = ["linux/arm64"]
  output = ["type=oci,dest=data/build-artifacts/local-retrieval/client-arm64.tar"]
}

// Inactive application variant; never selected by the default group or staging recipes.
target "application" {
  context = "."
  dockerfile = "Dockerfile"
  target = "retrieval-runtime"
  tags = ["popcorntv:retrieval-guard.2"]
  platforms = ["linux/amd64"]
  output = ["type=docker"]
}

target "application-arm64" {
  inherits = ["application"]
  tags = ["popcorntv:retrieval-guard.2-arm64"]
  platforms = ["linux/arm64"]
  output = ["type=oci,dest=data/build-artifacts/local-retrieval/application-arm64.tar"]
}

// Acquisition Prowlarr (ADR-0053, A3): the corrected discovery image, built separately so the
// empty #327 installation keeps its own tag. Created only by the tracked lifecycle.
target "prowlarr" {
  context = "."
  dockerfile = "deploy/local-discovery/prowlarr.Dockerfile"
  tags = ["popcorntv-retrieval-prowlarr:3.3.0.5894-libxml2r5"]
  platforms = ["linux/amd64"]
  output = ["type=docker"]
}

// ADR-0053, D1: built and scanned natively on the Pi; loaded into the local engine only.
target "prowlarr-arm64" {
  inherits = ["prowlarr"]
  tags = ["popcorntv-retrieval-prowlarr:3.3.0.5894-libxml2r5-arm64"]
  platforms = ["linux/arm64"]
}
