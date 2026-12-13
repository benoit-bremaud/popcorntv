group "default" {
  targets = ["gluetun"]
}

target "gluetun" {
  context = "."
  dockerfile = "deploy/local-retrieval/gluetun.Dockerfile"
  tags = ["popcorntv-gluetun:v3.41.3-pctv.2"]
  platforms = ["linux/amd64"]
  output = ["type=docker"]
}

// Local artifact only: requires an explicitly selected ARM64-capable builder.
// Never replaces the reviewed AMD64 image or publishes a registry tag.
target "gluetun-arm64" {
  inherits = ["gluetun"]
  tags = ["popcorntv-gluetun:v3.41.3-pctv.2-arm64"]
  platforms = ["linux/arm64"]
  output = ["type=oci,dest=data/build-artifacts/local-retrieval/gluetun-arm64.tar"]
}

// Separate inactive candidate: reviewed runtime pins and entrypoints stay unchanged.
target "client" {
  context = "."
  dockerfile = "deploy/local-retrieval/client.Dockerfile"
  tags = ["popcorntv-retrieval-client:5.3.0-guard.5"]
  platforms = ["linux/amd64"]
  output = ["type=docker"]
}

target "client-arm64" {
  inherits = ["client"]
  tags = ["popcorntv-retrieval-client:5.3.0-guard.5-arm64"]
  platforms = ["linux/arm64"]
  output = ["type=oci,dest=data/build-artifacts/local-retrieval/client-arm64.tar"]
}

// Inactive application variant; never selected by the default group or staging recipes.
target "application" {
  context = "."
  dockerfile = "Dockerfile"
  target = "retrieval-runtime"
  tags = ["popcorntv:retrieval-guard.1"]
  platforms = ["linux/amd64"]
  output = ["type=docker"]
}

target "application-arm64" {
  inherits = ["application"]
  tags = ["popcorntv:retrieval-guard.1-arm64"]
  platforms = ["linux/arm64"]
  output = ["type=oci,dest=data/build-artifacts/local-retrieval/application-arm64.tar"]
}
