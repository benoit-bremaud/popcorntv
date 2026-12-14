"""Read generation-specific operator expectations without granting runtime authority."""

from __future__ import annotations

import json
import os
import stat
import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

import retrieval_lifetime as lifetime
from retrieval_authority import NativeEnforcementObservation
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding
from retrieval_native_service import (
    NativeRuntimeConfiguration,
    compose_native_service,
    run_native_service,
)
from retrieval_native_socket import NativeSocketCredential, NativeSourceObservation
from retrieval_network import POLICY_FIELDS, RegistrationNetworkProfile
from retrieval_relocation import RelocationDestination
from retrieval_view import GuardedClientProfile

_LIMIT = 256 * 1024
_ROOT = Path("/")
_GROUP = 1000
_KIND = "popcorntv-native-config-v3"


def _encode(config: NativeRuntimeConfiguration) -> bytes:
    document = asdict(config)
    del document["network"]["binding"]
    document["credential"]["key"] = config.credential.key.hex()
    document["kind"] = _KIND
    return (
        json.dumps(document, sort_keys=True, separators=(",", ":"), default=str) + "\n"
    ).encode("ascii")


def _decode(raw: bytes, owner: lifetime.LifetimeBinding) -> NativeRuntimeConfiguration:
    data = json.loads(raw.decode("ascii"))
    if not isinstance(data, dict):
        raise TypeError
    binding = DispatchBinding(**data["inspection_binding"])
    if (binding.installation_id, binding.storage_id, binding.client_id) != (
        owner.installation_id,
        owner.storage_id,
        owner.client_id,
    ):
        raise ValueError
    network = data["network"]
    for field in POLICY_FIELDS:
        if not isinstance(network[field], list):
            raise TypeError
        network[field] = tuple(network[field])
    credential = data["credential"]
    credential["key"] = bytes.fromhex(credential["key"])
    paths = {}
    for field in ("installation_root", "application_database", "socket_path"):
        value = data[field]
        if (
            not isinstance(value, str)
            or value.startswith("//")
            or any(ord(c) < 32 or ord(c) == 127 for c in value)
        ):
            raise ValueError
        value.encode("utf-8")
        paths[field] = Path(value)
    config = NativeRuntimeConfiguration(
        paths["installation_root"],
        paths["application_database"],
        paths["socket_path"],
        binding,
        GuardedClientProfile(**data["guard"]),
        RegistrationNetworkProfile(binding=binding, **network),
        NativeSocketCredential(**credential),
        data["project_id"],
        data["owner_limit_bytes"],
        data["minimum_inodes"],
        data["maximum_rate"],
        owner.generation,
        data["lifetime_package_digest"],
        data["hard_bytes"],
        data["hard_inodes"],
    )
    config.validate(time.time_ns() // 1_000_000)
    # Exact round trip rejects unknown fields, duplicates and noncanonical paths.
    if _encode(config) != raw:
        raise ValueError
    return config


def load_native_configuration(generation: str) -> NativeRuntimeConfiguration:
    """Accept only a fixed root:1000, mode 0440 file matching the lifetime record."""
    try:
        lifetime.generation_path(generation)
        with lifetime._directory(_ROOT, lifetime._RECORD_DIRECTORY) as parent:
            owner = lifetime._record(parent, generation)
        with (
            lifetime._directory(_ROOT, "etc/popcorntv/retrieval-native") as parent,
            lifetime._file(parent, generation + ".json") as fd,
        ):
            info = os.fstat(fd)
            if (
                info.st_gid != _GROUP
                or stat.S_IMODE(info.st_mode) != 0o440
                or not 0 < info.st_size <= _LIMIT
            ):
                raise ValueError
            raw = os.read(fd, _LIMIT + 1)
            after = os.fstat(fd)
            if len(raw) != info.st_size or after.st_ctime_ns != info.st_ctime_ns:
                raise ValueError
        return _decode(raw, owner)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        RecursionError,
        Refusal,
        lifetime.LifetimeRefusal,
    ):
        raise Refusal("native_configuration_unavailable") from None


def run_configured_generation(
    generation: str,
    enforcement: Callable[
        [DispatchBinding, RelocationDestination | None], NativeEnforcementObservation
    ],
    source_observer: Callable[[], NativeSourceObservation] | None = None,
) -> None:
    """Start only from the fixed generation file and an independent enforcement reader."""
    configuration = load_native_configuration(generation)
    service = compose_native_service(
        configuration, enforcement, source_observer=source_observer
    )
    run_native_service(service, configuration.socket_path)
