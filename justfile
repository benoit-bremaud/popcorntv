set shell := ["sh", "-eu", "-c"]

default: check

# Install the locked toolchain and hooks in this clone.
setup:
    mise install --locked
    mise x -- pnpm install --frozen-lockfile
    mise x -- uv sync --locked --group ci
    mise x -- lefthook install

# Staged files only. Does not recursively invoke lefthook.
fast:
    python3 scripts/local-ci.py fast

# Full local pre-push checks, including real FFmpeg fixtures.
check:
    python3 scripts/local-ci.py check

# Exact clean published head, required checks, then trusted signed evidence.
gate base="origin/main":
    python3 scripts/local-ci.py gate {{quote(base)}}

# Signature/status verification and SHA-pinned merge under the gate's lock.
merge pr:
    python3 scripts/local-ci.py merge {{quote(pr)}}

# Build corrected discovery images using a private, external Radarr license file.
discovery-build license:
    test -f {{quote(license)}}
    SIXLABORS_LICENSE_FILE={{quote(license)}} docker buildx bake --allow=fs.read={{quote(license)}} -f deploy/local-discovery/docker-bake.hcl prowlarr radarr ingress radarr-regression

# Initialize private local state; never configures an external source.
discovery-init:
    uv run --frozen --group ci python scripts/local_discovery.py init

# Scan and authenticate privately before publishing loopback administration ports.
discovery-start:
    uv run --frozen --group ci python scripts/local_discovery.py start

# Verify authenticated, empty configuration without rewriting owner edits.
discovery-status:
    uv run --frozen --group ci python scripts/local_discovery.py status

# Stop only the owned local installation; retain state and credentials.
discovery-stop:
    uv run --frozen --group ci python scripts/local_discovery.py stop

# Build the gateway from pinned sources for this host (amd64).
retrieval-build:
    docker buildx bake -f deploy/local-retrieval/docker-bake.hcl gluetun

# Pinned Go checks, pure filter/startup tests only; no live filter or client starts.
retrieval-client-check:
    docker buildx build --target guard-check -f deploy/local-retrieval/client.Dockerfile .

# Separate inactive derivative image; never substitutes a reviewed runtime pin.
retrieval-client-build:
    docker buildx bake -f deploy/local-retrieval/docker-bake.hcl client

# Native build on the Pi, loaded into its Docker engine.
retrieval-client-build-arm64:
    docker buildx bake -f deploy/local-retrieval/docker-bake.hcl client-arm64

# Acquisition Prowlarr image (ADR-0053); the ARM64 target runs on the Pi's native builder.
retrieval-prowlarr-build:
    docker buildx bake -f deploy/local-retrieval/docker-bake.hcl prowlarr

retrieval-prowlarr-build-arm64:
    docker buildx bake -f deploy/local-retrieval/docker-bake.hcl prowlarr-arm64

# Lint, type-check and unit-test the retrieval controller on synthetic fixtures only.
retrieval-check:
    uv run --frozen --group ci ruff check scripts/local_retrieval.py scripts/retrieval_config.py scripts/retrieval_client.py scripts/retrieval_dispatch.py scripts/retrieval_registration.py scripts/retrieval_mounts.py scripts/retrieval_view.py scripts/retrieval_network.py scripts/retrieval_writer.py scripts/retrieval_lifetime.py scripts/retrieval_session_engine.py scripts/retrieval_session_files.py scripts/retrieval_session_film.py scripts/retrieval_session_layout.py scripts/retrieval_session_steps.py scripts/retrieval_session_store.py scripts/retrieval_session.py scripts/retrieval_session_config.py scripts/retrieval_session_containers.py scripts/retrieval_service.py scripts/retrieval_removal.py scripts/retrieval_archive.py scripts/retrieval_retirement.py scripts/retrieval_metainfo.py scripts/retrieval_relocation.py scripts/retrieval_control.py scripts/retrieval_authority.py scripts/retrieval_rate_grant.py scripts/retrieval_promotion.py scripts/retrieval_creation.py scripts/retrieval_native_socket.py scripts/retrieval_search.py scripts/retrieval_native_config.py scripts/retrieval_native_launch.py scripts/retrieval_native_lifetime.py scripts/retrieval_native_service.py scripts/retrieval_enforcement.py scripts/retrieval_native_main.py scripts/retrieval_native_registration.py scripts/retrieval_film.py scripts/retrieval_indexer.py scripts/retrieval_native_preparation.py scripts/retrieval_source_pin.py scripts/retrieval_runtime.py scripts/retrieval_readonly_runtime.py scripts/retrieval_quota_reader.py scripts/tests/source_pin_fixture.py scripts/tests/native_control_fixture.py scripts/tests/native_service_fixture.py scripts/tests/native_registration_fixture.py scripts/tests/native_preparation_fixture.py scripts/create_retrieval_storage.py scripts/limit_retrieval_storage.py scripts/retrieval_fault.py scripts/retrieval_f02.py scripts/install_retrieval_engine.py scripts/replace_retrieval_engine.py scripts/retrieval_tracked.py scripts/tests/test_retrieval_tracked.py scripts/tests/test_install_retrieval_engine.py scripts/tests/test_replace_retrieval_engine.py scripts/tests/test_local_retrieval.py scripts/tests/test_retrieval_config.py scripts/tests/test_retrieval_client.py scripts/tests/test_retrieval_dispatch.py scripts/tests/test_retrieval_registration.py scripts/tests/test_retrieval_view.py scripts/tests/test_retrieval_mounts.py scripts/tests/test_retrieval_network.py scripts/tests/test_retrieval_writer.py scripts/tests/test_retrieval_lifetime.py scripts/tests/test_retrieval_session_engine.py scripts/tests/test_retrieval_session_files.py scripts/tests/test_retrieval_session_film.py scripts/tests/test_retrieval_session_layout.py scripts/tests/test_retrieval_session_start.py scripts/tests/test_retrieval_session_store.py scripts/tests/test_retrieval_session.py scripts/tests/test_retrieval_session_config.py scripts/tests/test_retrieval_session_containers.py scripts/tests/test_retrieval_service.py scripts/tests/test_retrieval_removal.py scripts/tests/test_retrieval_archive.py scripts/tests/test_retrieval_retirement.py scripts/tests/test_retrieval_retirement_packet.py scripts/tests/test_retrieval_metainfo.py scripts/tests/test_retrieval_relocation.py scripts/tests/test_retrieval_control.py scripts/tests/test_retrieval_authority.py scripts/tests/test_retrieval_rate_grant.py scripts/tests/test_retrieval_promotion.py scripts/tests/test_retrieval_creation.py scripts/tests/test_retrieval_native_socket.py scripts/tests/test_retrieval_search.py scripts/tests/test_retrieval_native_config.py scripts/tests/test_retrieval_native_launch.py scripts/tests/test_retrieval_native_lifetime.py scripts/tests/test_retrieval_native_service.py scripts/tests/test_retrieval_enforcement.py scripts/tests/test_retrieval_native_main.py scripts/tests/test_retrieval_native_registration.py scripts/tests/test_retrieval_film.py scripts/tests/test_retrieval_indexer.py scripts/tests/test_retrieval_native_preparation.py scripts/tests/test_retrieval_source_pin.py scripts/tests/test_retrieval_writable_runtime.py scripts/tests/test_retrieval_readonly_runtime.py scripts/tests/test_retrieval_quota_reader.py scripts/tests/test_retrieval_object_retirement.py scripts/tests/test_retrieval_launch.py scripts/tests/test_retrieval_storage.py scripts/tests/test_limit_retrieval_storage.py scripts/tests/test_retrieval_fault.py scripts/tests/test_retrieval_f02.py scripts/tests/test_retrieval_runtime.py scripts/tests/test_retrieval_seccomp_runtime.py scripts/tests/test_retrieval_quota_runtime.py scripts/tests/test_limit_retrieval_storage_runtime.py scripts/tests/conftest.py scripts/tests/test_retrieval_gateway_runtime.py scripts/tests/test_retrieval_gateway_roles_runtime.py scripts/tests/test_retrieval_indexer_runtime.py
    uv run --frozen --group ci ruff format --check scripts/local_retrieval.py scripts/retrieval_config.py scripts/retrieval_client.py scripts/retrieval_dispatch.py scripts/retrieval_registration.py scripts/retrieval_mounts.py scripts/retrieval_view.py scripts/retrieval_network.py scripts/retrieval_writer.py scripts/retrieval_lifetime.py scripts/retrieval_session_engine.py scripts/retrieval_session_files.py scripts/retrieval_session_film.py scripts/retrieval_session_layout.py scripts/retrieval_session_steps.py scripts/retrieval_session_store.py scripts/retrieval_session.py scripts/retrieval_session_config.py scripts/retrieval_session_containers.py scripts/retrieval_service.py scripts/retrieval_removal.py scripts/retrieval_archive.py scripts/retrieval_retirement.py scripts/retrieval_metainfo.py scripts/retrieval_relocation.py scripts/retrieval_control.py scripts/retrieval_authority.py scripts/retrieval_rate_grant.py scripts/retrieval_promotion.py scripts/retrieval_creation.py scripts/retrieval_native_socket.py scripts/retrieval_search.py scripts/retrieval_native_config.py scripts/retrieval_native_launch.py scripts/retrieval_native_lifetime.py scripts/retrieval_native_service.py scripts/retrieval_enforcement.py scripts/retrieval_native_main.py scripts/retrieval_native_registration.py scripts/retrieval_film.py scripts/retrieval_indexer.py scripts/retrieval_native_preparation.py scripts/retrieval_source_pin.py scripts/retrieval_runtime.py scripts/retrieval_readonly_runtime.py scripts/retrieval_quota_reader.py scripts/tests/source_pin_fixture.py scripts/tests/native_control_fixture.py scripts/tests/native_service_fixture.py scripts/tests/native_registration_fixture.py scripts/tests/native_preparation_fixture.py scripts/create_retrieval_storage.py scripts/limit_retrieval_storage.py scripts/retrieval_fault.py scripts/retrieval_f02.py scripts/install_retrieval_engine.py scripts/replace_retrieval_engine.py scripts/retrieval_tracked.py scripts/tests/test_retrieval_tracked.py scripts/tests/test_install_retrieval_engine.py scripts/tests/test_replace_retrieval_engine.py scripts/tests/test_local_retrieval.py scripts/tests/test_retrieval_config.py scripts/tests/test_retrieval_client.py scripts/tests/test_retrieval_dispatch.py scripts/tests/test_retrieval_registration.py scripts/tests/test_retrieval_view.py scripts/tests/test_retrieval_mounts.py scripts/tests/test_retrieval_network.py scripts/tests/test_retrieval_writer.py scripts/tests/test_retrieval_lifetime.py scripts/tests/test_retrieval_session_engine.py scripts/tests/test_retrieval_session_files.py scripts/tests/test_retrieval_session_film.py scripts/tests/test_retrieval_session_layout.py scripts/tests/test_retrieval_session_start.py scripts/tests/test_retrieval_session_store.py scripts/tests/test_retrieval_session.py scripts/tests/test_retrieval_session_config.py scripts/tests/test_retrieval_session_containers.py scripts/tests/test_retrieval_service.py scripts/tests/test_retrieval_removal.py scripts/tests/test_retrieval_archive.py scripts/tests/test_retrieval_retirement.py scripts/tests/test_retrieval_retirement_packet.py scripts/tests/test_retrieval_metainfo.py scripts/tests/test_retrieval_relocation.py scripts/tests/test_retrieval_control.py scripts/tests/test_retrieval_authority.py scripts/tests/test_retrieval_rate_grant.py scripts/tests/test_retrieval_promotion.py scripts/tests/test_retrieval_creation.py scripts/tests/test_retrieval_native_socket.py scripts/tests/test_retrieval_search.py scripts/tests/test_retrieval_native_config.py scripts/tests/test_retrieval_native_launch.py scripts/tests/test_retrieval_native_lifetime.py scripts/tests/test_retrieval_native_service.py scripts/tests/test_retrieval_enforcement.py scripts/tests/test_retrieval_native_main.py scripts/tests/test_retrieval_native_registration.py scripts/tests/test_retrieval_film.py scripts/tests/test_retrieval_indexer.py scripts/tests/test_retrieval_native_preparation.py scripts/tests/test_retrieval_source_pin.py scripts/tests/test_retrieval_writable_runtime.py scripts/tests/test_retrieval_readonly_runtime.py scripts/tests/test_retrieval_quota_reader.py scripts/tests/test_retrieval_object_retirement.py scripts/tests/test_retrieval_launch.py scripts/tests/test_retrieval_storage.py scripts/tests/test_limit_retrieval_storage.py scripts/tests/test_retrieval_fault.py scripts/tests/test_retrieval_f02.py scripts/tests/test_retrieval_runtime.py scripts/tests/test_retrieval_seccomp_runtime.py scripts/tests/test_retrieval_quota_runtime.py scripts/tests/test_limit_retrieval_storage_runtime.py scripts/tests/conftest.py scripts/tests/test_retrieval_gateway_runtime.py scripts/tests/test_retrieval_gateway_roles_runtime.py scripts/tests/test_retrieval_indexer_runtime.py
    uv run --frozen --group ci mypy --strict scripts/local_retrieval.py scripts/retrieval_config.py scripts/retrieval_client.py scripts/retrieval_dispatch.py scripts/retrieval_registration.py scripts/retrieval_mounts.py scripts/retrieval_view.py scripts/retrieval_network.py scripts/retrieval_writer.py scripts/retrieval_lifetime.py scripts/retrieval_session_engine.py scripts/retrieval_session_files.py scripts/retrieval_session_film.py scripts/retrieval_session_layout.py scripts/retrieval_session_steps.py scripts/retrieval_session_store.py scripts/retrieval_session.py scripts/retrieval_session_config.py scripts/retrieval_session_containers.py scripts/retrieval_service.py scripts/retrieval_removal.py scripts/retrieval_archive.py scripts/retrieval_retirement.py scripts/retrieval_metainfo.py scripts/retrieval_relocation.py scripts/retrieval_control.py scripts/retrieval_authority.py scripts/retrieval_rate_grant.py scripts/retrieval_promotion.py scripts/retrieval_creation.py scripts/retrieval_native_socket.py scripts/retrieval_search.py scripts/retrieval_native_config.py scripts/retrieval_native_launch.py scripts/retrieval_native_lifetime.py scripts/retrieval_native_service.py scripts/retrieval_enforcement.py scripts/retrieval_native_main.py scripts/retrieval_native_registration.py scripts/retrieval_film.py scripts/retrieval_indexer.py scripts/retrieval_native_preparation.py scripts/retrieval_source_pin.py scripts/retrieval_runtime.py scripts/retrieval_readonly_runtime.py scripts/retrieval_quota_reader.py scripts/tests/source_pin_fixture.py scripts/tests/native_control_fixture.py scripts/tests/native_service_fixture.py scripts/tests/native_registration_fixture.py scripts/tests/native_preparation_fixture.py scripts/create_retrieval_storage.py scripts/limit_retrieval_storage.py scripts/retrieval_fault.py scripts/retrieval_f02.py scripts/install_retrieval_engine.py scripts/replace_retrieval_engine.py scripts/retrieval_tracked.py scripts/tests/test_retrieval_gateway_runtime.py scripts/tests/test_retrieval_gateway_roles_runtime.py scripts/tests/test_retrieval_indexer_runtime.py
    uv run --frozen --group ci python scripts/check_python_tests.py -q --cov=retrieval_config --cov=retrieval_client --cov=retrieval_dispatch --cov=retrieval_registration --cov=retrieval_mounts --cov=retrieval_view --cov=retrieval_network --cov=retrieval_writer --cov=retrieval_lifetime --cov=retrieval_service --cov=retrieval_removal --cov=retrieval_archive --cov=retrieval_retirement --cov=retrieval_metainfo --cov=retrieval_relocation --cov=retrieval_control --cov=retrieval_authority --cov=retrieval_rate_grant --cov=retrieval_promotion --cov=retrieval_creation --cov=retrieval_native_socket --cov=retrieval_search --cov=retrieval_native_config --cov=retrieval_session_engine --cov=retrieval_session_files --cov=retrieval_session_film --cov=retrieval_session_layout --cov=retrieval_session_steps --cov=retrieval_session_store --cov=retrieval_session --cov=retrieval_session_config --cov=retrieval_session_containers --cov=retrieval_native_launch --cov=retrieval_native_lifetime --cov=retrieval_native_service --cov=retrieval_enforcement --cov=retrieval_native_main --cov=retrieval_native_registration --cov=retrieval_film --cov=retrieval_indexer --cov=retrieval_native_preparation --cov=retrieval_source_pin --cov=retrieval_runtime --cov=retrieval_readonly_runtime --cov=retrieval_quota_reader --cov=local_retrieval --cov=retrieval_fault --cov=retrieval_f02 --cov=create_retrieval_storage --cov=limit_retrieval_storage --cov=install_retrieval_engine --cov=replace_retrieval_engine --cov=retrieval_tracked --cov-branch --cov-report=xml:coverage/retrieval.xml --cov-fail-under=90 scripts/tests/test_local_retrieval.py scripts/tests/test_retrieval_config.py scripts/tests/test_retrieval_client.py scripts/tests/test_retrieval_dispatch.py scripts/tests/test_retrieval_registration.py scripts/tests/test_retrieval_view.py scripts/tests/test_retrieval_mounts.py scripts/tests/test_retrieval_network.py scripts/tests/test_retrieval_writer.py scripts/tests/test_retrieval_lifetime.py scripts/tests/test_retrieval_session_engine.py scripts/tests/test_retrieval_session_files.py scripts/tests/test_retrieval_session_film.py scripts/tests/test_retrieval_session_layout.py scripts/tests/test_retrieval_session_start.py scripts/tests/test_retrieval_session_store.py scripts/tests/test_retrieval_session.py scripts/tests/test_retrieval_session_config.py scripts/tests/test_retrieval_session_containers.py scripts/tests/test_retrieval_service.py scripts/tests/test_retrieval_removal.py scripts/tests/test_retrieval_archive.py scripts/tests/test_retrieval_retirement.py scripts/tests/test_retrieval_retirement_packet.py scripts/tests/test_retrieval_metainfo.py scripts/tests/test_retrieval_relocation.py scripts/tests/test_retrieval_control.py scripts/tests/test_retrieval_authority.py scripts/tests/test_retrieval_rate_grant.py scripts/tests/test_retrieval_promotion.py scripts/tests/test_retrieval_creation.py scripts/tests/test_retrieval_native_socket.py scripts/tests/test_retrieval_search.py scripts/tests/test_retrieval_native_config.py scripts/tests/test_retrieval_native_launch.py scripts/tests/test_retrieval_native_lifetime.py scripts/tests/test_retrieval_native_service.py scripts/tests/test_retrieval_enforcement.py scripts/tests/test_retrieval_native_main.py scripts/tests/test_retrieval_native_registration.py scripts/tests/test_retrieval_film.py scripts/tests/test_retrieval_indexer.py scripts/tests/test_retrieval_native_preparation.py scripts/tests/test_retrieval_source_pin.py scripts/tests/test_retrieval_writable_runtime.py scripts/tests/test_retrieval_readonly_runtime.py scripts/tests/test_retrieval_quota_reader.py scripts/tests/test_retrieval_object_retirement.py scripts/tests/test_retrieval_launch.py scripts/tests/test_retrieval_storage.py scripts/tests/test_limit_retrieval_storage.py scripts/tests/test_retrieval_fault.py scripts/tests/test_retrieval_f02.py scripts/tests/test_install_retrieval_engine.py scripts/tests/test_replace_retrieval_engine.py scripts/tests/test_retrieval_tracked.py

# Check Docker semantics, the client seccomp profile, the gateway namespace read, its administration routes, the real quota helpers and the source set-up on the real Prowlarr image; needs the pinned gateway image (see the README to restore it) and the `retrieval-client-build` and `retrieval-prowlarr-build` images.
retrieval-contract:
    uv run --frozen --group ci python scripts/check_python_tests.py -q scripts/tests/test_retrieval_runtime.py scripts/tests/test_retrieval_seccomp_runtime.py scripts/tests/test_retrieval_gateway_runtime.py scripts/tests/test_retrieval_gateway_roles_runtime.py scripts/tests/test_retrieval_indexer_runtime.py scripts/tests/test_retrieval_quota_runtime.py scripts/tests/test_limit_retrieval_storage_runtime.py

# Print the F01 (gateway loss) fault plan; changes nothing.
retrieval-fault-plan:
    uv run --frozen --group ci python scripts/retrieval_fault.py

# Owner-run only: execute F01 against the owner's running installation.
retrieval-fault-f01 storage:
    uv run --frozen --group ci python scripts/retrieval_fault.py --storage {{quote(storage)}} --execute

# Print the F02 (blocked tunnel) fault plan; changes nothing.
retrieval-fault-f02-plan:
    uv run --frozen --group ci python scripts/retrieval_f02.py

# Owner-run only: execute F02 against the owner's running installation.
retrieval-fault-f02 storage:
    uv run --frozen --group ci python scripts/retrieval_f02.py --execute --storage {{quote(storage)}}

# Owner-run only: create private state from the owner's WireGuard file; starts nothing.
retrieval-init storage wireguard maximum_rate:
    uv run --frozen --group ci python scripts/local_retrieval.py init --storage {{quote(storage)}} --wireguard {{quote(wireguard)}} --maximum-rate {{quote(maximum_rate)}}

# Owner-run only: scan the images, start the gateway, prove the tunnel, then the client.
retrieval-start storage:
    uv run --frozen --group ci python scripts/local_retrieval.py start --storage {{quote(storage)}}

# Verify the running installation without changing it.
retrieval-status storage:
    uv run --frozen --group ci python scripts/local_retrieval.py status --storage {{quote(storage)}}

# Stop Prowlarr, the client, then the gateway; retain state and credentials.
retrieval-stop storage:
    uv run --frozen --group ci python scripts/local_retrieval.py stop --storage {{quote(storage)}}

# Stop Prowlarr, the client, then the gateway, by the proven exact ids.
retrieval-tracked-stop storage:
    uv run --frozen --group ci python scripts/retrieval_tracked.py stop --storage {{quote(storage)}}
