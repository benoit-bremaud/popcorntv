"""Turn the owner's session record into the engine and server configurations (#564, S5).

The owner writes `/etc/popcorntv/retrieval-native/<generation>.session.json` (root:1000, 0440):
the full engine configuration, the full server configuration and the Prowlarr image. It holds the
qualification and the network policy. It must not hold what only the installation can show: the
client id, the gateway id and the network namespace. It must not name the containers of closed
sessions either: the root-owned history proves them (S9). This module adds exactly these.
"""

from __future__ import annotations

import copy
import json
import os
import re
import stat
import time
from pathlib import Path

import retrieval_lifetime as lifetime
import retrieval_native_config as native
from retrieval_config import Refusal
from retrieval_native_main import load_prowlarr_key
from retrieval_service import ENGINE_ROOT, build_lifetime_service_package
from retrieval_session_store import CLOSED_LIMIT
from retrieval_tracked import IMAGE_ID

_ROOT = Path("/")
_KIND = "popcorntv-session-v1"
_SERVER_KIND = "popcorntv-server-retrieval-v1"
OPERATOR_FILES = "etc/popcorntv/retrieval-native"
SERVER_FILE = "retrieval-server.json"
_SERVER_LIMIT = 64 * 1024
SOCKET = "/run/popcorntv-retrieval/control.sock"
# Only used to check the owner's record before any container exists.
# The longest possible namespace, so that the size check covers every real one.
_SAMPLE = ("1" * 64, "2" * 64, "net:[" + "9" * 20 + "]")
_NAMESPACE = re.compile(r"net:\[[1-9][0-9]{0,19}\]")
_CREDENTIALS = (("credential", "credential"), ("search_credential", "searchCredential"))

Document = dict[str, object]


def _part(document: Document, name: str) -> Document:
    value = document[name]
    if not isinstance(value, dict):
        raise TypeError
    return value


def _add(document: Document, name: str, value: object) -> None:
    """Add one observed fact. The owner's record may not already claim it."""
    if name in document:
        raise ValueError
    document[name] = value


class SessionTemplate:
    """The owner's expectations for one generation, never completed by guesses."""

    def __init__(self, generation: str, document: Document) -> None:
        self.generation = generation
        if document.keys() != {"kind", "engine", "server", "prowlarrImageId"}:
            raise ValueError
        self._engine = _part(document, "engine")
        self._server = _part(document, "server")
        self.prowlarr_image = str(document["prowlarrImageId"])
        if document["kind"] != _KIND or not IMAGE_ID.fullmatch(self.prowlarr_image):
            raise ValueError
        config = native._decode(*self._engine_file(*_SAMPLE))
        self.maximum_rate = config.maximum_rate
        self.client_image = config.guard.image_id
        self.qualification = config.guard.qualification_digest
        self._config = config

    def _engine_file(
        self, client: str, gateway: str, namespace: str
    ) -> tuple[bytes, lifetime.LifetimeBinding]:
        engine = copy.deepcopy(self._engine)
        binding = _part(engine, "inspection_binding")
        _add(binding, "client_id", client)
        _add(binding, "namespace_id", namespace)
        _add(_part(engine, "network"), "gateway_id", gateway)
        raw = json.dumps(engine, sort_keys=True, separators=(",", ":")) + "\n"
        owner = lifetime.LifetimeBinding(
            self.generation,
            str(binding["installation_id"]),
            str(binding["storage_id"]),
            client,
            "",
            "",
            "",
        )
        return raw.encode("ascii"), owner

    def _server_file(self, client: str, namespace: str, closed: list[str]) -> bytes:
        server = copy.deepcopy(self._server)
        _add(server, "closedContainers", closed)
        named = _part(server, "client")
        _add(named, "clientId", client)
        _add(named, "namespaceId", namespace)
        return (json.dumps(server, sort_keys=True) + "\n").encode("utf-8")

    def complete(
        self, client: str, gateway: str, namespace: object, closed: list[str]
    ) -> tuple[bytes, bytes]:
        """Return both files, checked by the engine's own decoder."""
        try:
            if not isinstance(namespace, str) or not _NAMESPACE.fullmatch(namespace):
                raise ValueError
            raw, owner = self._engine_file(client, gateway, namespace)
            native._decode(raw, owner)
            return raw, self._server_file(client, namespace, closed)
        except (ValueError, TypeError, KeyError, Refusal):
            raise Refusal("session_observation_invalid") from None

    def require(self, storage: Path, identity: str, storage_id: str) -> None:
        """Prove that both parts describe this installation, and agree with each other."""
        root = storage / "retrieval"
        config, server = self._config, self._server
        binding = config.inspection_binding
        downloads = str(root / "transfer/downloads")
        expected: Document = {
            "kind": _SERVER_KIND,
            "socketPath": SOCKET,
            "client": {"installationId": identity, "storageId": storage_id},
            "cacheRoot": downloads,
            "writerRoots": [downloads],
        }
        for engine_name, server_name in _CREDENTIALS:
            credential = getattr(config, engine_name)
            expected[server_name] = {
                "name": credential.name,
                "key": credential.key.hex(),
                "expiresAtMs": credential.expires_at_ms,
            }
        if (
            (binding.installation_id, binding.storage_id) != (identity, storage_id)
            or config.installation_root != root
            or str(config.socket_path) != SOCKET
            or any(server.get(name) != value for name, value in expected.items())
            or "closedContainers" in server
            or len(
                self._server_file(_SAMPLE[0], _SAMPLE[2], [_SAMPLE[1]] * CLOSED_LIMIT)
            )
            > _SERVER_LIMIT
        ):
            raise Refusal("session_record_mismatch")
        _require_installed(self.generation, config.lifetime_package_digest)
        # The engine reads this file only after the start, so check it before.
        load_prowlarr_key(self.generation, time.time_ns() // 1_000_000)
        for folder, name in self.targets():
            if os.path.lexists(_ROOT / folder / name):
                raise Refusal("session_configuration_exists")

    def targets(self) -> tuple[tuple[str, str], tuple[str, str]]:
        return (
            (OPERATOR_FILES, self.generation + ".json"),
            ("etc/popcorntv", SERVER_FILE),
        )


def _require_installed(generation: str, digest: str) -> None:
    """Compare the installed units with those this installed tree builds."""
    package = build_lifetime_service_package(generation)
    if package["package_digest"] != digest:
        raise Refusal("session_package_mismatch")
    for file in package["files"]:
        if file["path"].startswith(ENGINE_ROOT + "/"):
            continue
        folder, name = file["path"].rsplit("/", 1)
        try:
            with (
                lifetime._directory(_ROOT, folder) as parent,
                lifetime._file(parent, name) as fd,
            ):
                content = file["content"].encode("utf-8")
                if os.read(fd, len(content) + 1) != content:
                    raise Refusal("session_package_mismatch")
        except (OSError, lifetime.LifetimeRefusal):
            raise Refusal("session_units_missing") from None


def load_template(generation: str) -> SessionTemplate:
    raw = native.read_operator_file(generation + ".session.json", native._LIMIT)
    try:
        document = json.loads(raw)
        if not isinstance(document, dict):
            raise TypeError
        return SessionTemplate(generation, document)
    except (ValueError, TypeError, KeyError, RecursionError, Refusal):
        raise Refusal("session_record_invalid") from None


def staged_name(name: str, generation: str) -> str:
    return f".{name}.{generation}.new"


def _publish(folder: str, name: str, content: bytes, generation: str) -> None:
    """Show the whole private file or none, and never replace one."""
    staged = staged_name(name, generation)
    with lifetime._directory(_ROOT, folder) as parent:
        fd = os.open(
            staged,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o400,
            dir_fd=parent,
        )
        try:
            os.fchown(fd, -1, native._GROUP)
            os.fchmod(fd, stat.S_IRUSR | stat.S_IRGRP)
            if os.write(fd, content) != len(content):
                raise Refusal("session_configuration_uncertain")
            os.fsync(fd)
        finally:
            os.close(fd)
        if lifetime._exists(parent, name):
            raise Refusal("session_configuration_exists")
        os.rename(staged, name, src_dir_fd=parent, dst_dir_fd=parent)
        os.fsync(parent)


def server_client(parent: int) -> object:
    """Name the client of the current server file, within the size that `start` accepts."""
    with lifetime._file(parent, SERVER_FILE) as fd:
        raw = os.read(fd, _SERVER_LIMIT + 1)
    if len(raw) > _SERVER_LIMIT:
        raise ValueError
    value: object = json.loads(raw.decode("utf-8"))
    named = value.get("client") if isinstance(value, dict) else None
    return named.get("clientId") if isinstance(named, dict) else None


def publish(
    template: SessionTemplate,
    client: str,
    gateway: str,
    namespace: object,
    closed: list[str],
) -> None:
    """Write both configurations with the observed ids. The server file comes last."""
    contents = template.complete(client, gateway, namespace, closed)
    try:
        for (folder, name), content in zip(template.targets(), contents, strict=True):
            _publish(folder, name, content, template.generation)
    except (OSError, lifetime.LifetimeRefusal):
        raise Refusal("session_configuration_uncertain") from None
