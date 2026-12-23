"""Complete the owner's session record on a temporary root tree with synthetic ownership."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import retrieval_lifetime as lifetime
import retrieval_native_config as native
import retrieval_session_config as config
from native_service_fixture import configuration
from retrieval_config import Refusal
from retrieval_native_socket import NativeSocketCredential
from retrieval_service import ENGINE_ROOT, build_lifetime_service_package
from retrieval_session_store import CLOSED_LIMIT
from test_retrieval_authority import AuthorityFixture

IDENTITY = "a" * 16
STORAGE_ID = "f3d1c3a4-6f0e-4d7e-9a53-0b1c2d3e4f50"
CLIENT, GATEWAY, NAMESPACE = "2" * 64, "1" * 64, "net:[4026532999]"
IMAGE = "sha256:" + "d" * 64
CLOSED = ["5" * 64]


class Records:
    """Everything the owner and the installer write before a start."""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.token = uuid4().hex
        self.storage = base / "storage"
        self.tree = base / "host"
        self.operator = self.tree / config.OPERATOR_FILES
        self.server = self.tree / "etc/popcorntv" / config.SERVER_FILE
        monkeypatch.setattr(config, "_ROOT", self.tree)
        monkeypatch.setattr(native, "_ROOT", self.tree)
        monkeypatch.setattr(native, "_GROUP", os.getgid())
        package = build_lifetime_service_package(self.token)
        self.units = []
        for file in package["files"]:
            if not file["path"].startswith(ENGINE_ROOT + "/"):
                path = self.tree / file["path"]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(file["content"])
                path.chmod(0o444)
                self.units.append(path)
        self.operator.mkdir(parents=True)
        fixture = AuthorityFixture(base, monkeypatch)
        # After the fixture, which sets its own values.
        monkeypatch.setattr(lifetime, "_ROOT_UID", os.getuid())
        root = self.storage / "retrieval"
        settings = configuration(fixture, Path(config.SOCKET))
        expires = time.time_ns() // 1_000_000 + 600_000
        binding = replace(
            settings.inspection_binding,
            installation_id=IDENTITY,
            storage_id=STORAGE_ID,
            client_id="3" * 64,
            namespace_id="net:[7]",
        )
        settings = replace(
            settings,
            installation_root=root,
            inspection_binding=binding,
            network=replace(settings.network, binding=binding, gateway_id="4" * 64),
            generation=self.token,
            lifetime_package_digest=package["package_digest"],
            credential=replace(settings.credential, expires_at_ms=expires),
            search_credential=replace(
                settings.search_credential, expires_at_ms=expires
            ),
        )
        engine = json.loads(native._encode(settings))
        for part, name in (
            ("inspection_binding", "client_id"),
            ("inspection_binding", "namespace_id"),
            ("network", "gateway_id"),
        ):
            del engine[part][name]
        downloads = str(root / "transfer/downloads")
        self.document: dict[str, Any] = {
            "kind": "popcorntv-session-v1",
            "prowlarrImageId": IMAGE,
            "engine": engine,
            "server": {
                "kind": "popcorntv-server-retrieval-v1",
                "socketPath": config.SOCKET,
                "client": {"installationId": IDENTITY, "storageId": STORAGE_ID},
                "cacheRoot": downloads,
                "writerRoots": [downloads],
                "credential": self._credential(settings.credential),
                "searchCredential": self._credential(settings.search_credential),
            },
        }
        self.key = {"expiresAtMs": expires, "key": "e" * 32, "name": "prowlarr-test"}
        self.write()
        for path in (self.tree, *self.tree.rglob("*")):
            if path.is_dir():
                path.chmod(0o755)

    @staticmethod
    def _credential(value: NativeSocketCredential) -> dict[str, object]:
        return {
            "name": value.name,
            "key": value.key.hex(),
            "expiresAtMs": value.expires_at_ms,
        }

    def put(self, name: str, content: bytes) -> None:
        path = self.operator / name
        path.unlink(missing_ok=True)
        path.write_bytes(content)
        path.chmod(0o440)

    def write(self) -> None:
        self.put(self.token + ".session.json", json.dumps(self.document).encode())
        key = json.dumps(self.key, sort_keys=True, separators=(",", ":"))
        self.put(self.token + ".prowlarr.json", (key + "\n").encode())

    def require(self) -> config.SessionTemplate:
        template = config.load_template(self.token)
        template.require(self.storage, IDENTITY, STORAGE_ID)
        return template


@pytest.fixture
def records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Records:
    return Records(tmp_path, monkeypatch)


def test_the_observed_ids_complete_both_files(records: Records) -> None:
    template = records.require()
    assert template.maximum_rate == 1024
    assert template.prowlarr_image == IMAGE
    config.publish(template, CLIENT, GATEWAY, NAMESPACE, CLOSED)
    engine_file = records.operator / (records.token + ".json")
    owner = lifetime.LifetimeBinding(
        records.token, IDENTITY, STORAGE_ID, CLIENT, str(uuid4()), "1", "2"
    )
    # The engine's own loader accepts the published file.
    loaded = native._decode(engine_file.read_bytes(), owner)
    assert loaded.network.gateway_id == GATEWAY
    assert loaded.inspection_binding.namespace_id == NAMESPACE
    server = json.loads(records.server.read_bytes())
    assert server["closedContainers"] == CLOSED
    assert server["client"] == {
        "installationId": IDENTITY,
        "storageId": STORAGE_ID,
        "clientId": CLIENT,
        "namespaceId": NAMESPACE,
    }
    for path in (engine_file, records.server):
        assert path.stat().st_mode & 0o777 == 0o440
    assert not list(records.tree.rglob("*.new"))


Change = Callable[[dict[str, Any]], object]


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(kind="other"),
        lambda d: d.update(extra=1),
        lambda d: d.pop("server"),
        lambda d: d.update(server=[]),
        lambda d: d.update(prowlarrImageId="latest"),
        lambda d: d["engine"]["inspection_binding"].update(client_id=CLIENT),
        lambda d: d["engine"]["inspection_binding"].update(namespace_id=NAMESPACE),
        lambda d: d["engine"]["network"].update(gateway_id=GATEWAY),
        lambda d: d["engine"].update(maximum_rate=1),
        lambda d: d["engine"].update(generation=uuid4().hex),
        lambda d: d["engine"]["credential"].update(expires_at_ms=1),
        lambda d: d["engine"].pop("network"),
    ],
)
def test_an_invalid_record_is_refused(records: Records, change: Change) -> None:
    change(records.document)
    records.write()
    with pytest.raises(Refusal, match="^session_record_invalid$"):
        config.load_template(records.token)


@pytest.mark.parametrize("raw", [b"{", b"[]"])
def test_a_record_that_is_not_an_object_is_refused(
    records: Records, raw: bytes
) -> None:
    records.put(records.token + ".session.json", raw)
    with pytest.raises(Refusal, match="^session_record_invalid$"):
        config.load_template(records.token)


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d["server"].update(kind="other"),
        lambda d: d["server"].update(socketPath="/run/other/control.sock"),
        lambda d: d["server"].update(cacheRoot="/other"),
        lambda d: d["server"].update(writerRoots=[]),
        lambda d: d["server"].update(closedContainers=[]),
        lambda d: d["server"]["client"].update(installationId="b" * 16),
        lambda d: d["server"]["client"].update(clientId=CLIENT),
        lambda d: d["server"]["credential"].update(key="0" * 64),
        lambda d: d["server"]["searchCredential"].update(expiresAtMs=1),
        lambda d: d["engine"].update(installation_root="/other"),
        lambda d: d["engine"].update(socket_path="/run/other/control.sock"),
        lambda d: d["engine"]["inspection_binding"].update(installation_id="b" * 16),
    ],
)
def test_parts_that_disagree_are_refused(records: Records, change: Change) -> None:
    change(records.document)
    records.write()
    with pytest.raises(Refusal, match="^session_record_(mismatch|invalid)$"):
        records.require()


def test_the_largest_accepted_server_file_can_be_read_back(records: Records) -> None:
    trackers = [f"https://tracker.example/{i}/" for i in range(32)]
    records.document["server"].update(
        ownerLimitBytes=2**30,
        provisioningAllowanceBytes=65536,
        allocation={
            "device": "2049",
            "inode": "12",
            "blockBytes": 4096,
            "hardBytes": 2**30,
            "maximumPayloadBytes": 2**20,
            "generationOverheadBytes": 131072,
        },
        adultProfiles=[
            {"accountId": "owner", "profileId": "adult", "group": "household"}
        ],
        linkBytesPerSecond=1000000,
        trackers=trackers,
    )
    records.write()
    longest = "net:[" + "9" * 20 + "]"
    full = [f"{i:064x}" for i in range(192)]
    assert len(full) == CLOSED_LIMIT
    size = len(records.require().complete("a" * 64, "b" * 64, longest, full)[1])
    # Fill from the end so tracker zero still has room for the overflow byte.
    remaining = 65536 - size
    for i in reversed(range(len(trackers))):
        extra = min(remaining, 2048 - len(trackers[i]))
        trackers[i] += "x" * extra
        remaining -= extra
    assert remaining == 0
    assert len(trackers[0]) < 2048
    records.write()
    template = records.require()
    config.publish(template, "a" * 64, "b" * 64, longest, full)
    published = records.server.read_bytes()
    assert len(published) == 65536
    document = json.loads(published)
    assert document["closedContainers"] == full
    assert document["client"]["namespaceId"] == longest
    assert document["trackers"] == trackers
    # Pass the exact published bytes through stdin, never through command-line arguments.
    subprocess.run(
        [
            "node",
            "--import",
            "tsx",
            "--input-type=module",
            "-e",
            """
        import { isDeepStrictEqual } from 'node:util';
        import { readFileSync } from 'node:fs';
        import { parseRetrievalConfig } from './src/retrieval/server-config.ts';
        const raw = readFileSync(0, 'utf8');
        if (!isDeepStrictEqual(parseRetrievalConfig(raw), JSON.parse(raw))) {
          throw new Error('Published configuration changed during parsing');
        }
        """,
        ],
        cwd=Path(__file__).resolve().parents[2] / "apps/server",
        input=published,
        check=True,
        timeout=30,
    )
    with lifetime._directory(config._ROOT, "etc/popcorntv") as parent:
        assert config.server_client(parent) == "a" * 64
    trackers[0] += "x"
    records.write()
    with pytest.raises(Refusal, match="^session_record_mismatch$"):
        records.require()


def test_an_oversized_server_file_is_refused_before_the_start(records: Records) -> None:
    records.document["server"]["trackers"] = ["x" * (64 * 1024)]
    records.write()
    with pytest.raises(Refusal, match="^session_record_mismatch$"):
        records.require()


@pytest.mark.parametrize("index", range(4))
def test_missing_or_changed_units_are_refused(records: Records, index: int) -> None:
    unit = records.units[index]
    original = unit.read_text()
    unit.unlink()
    with pytest.raises(Refusal, match="^session_units_missing$"):
        records.require()
    unit.write_text(original + "#")
    unit.chmod(0o444)
    with pytest.raises(Refusal, match="^session_package_mismatch$"):
        records.require()


def test_another_package_digest_is_refused(records: Records) -> None:
    records.document["engine"]["lifetime_package_digest"] = "9" * 64
    records.write()
    with pytest.raises(Refusal, match="^session_package_mismatch$"):
        records.require()


def test_an_expired_prowlarr_key_is_refused_before_the_start(records: Records) -> None:
    records.key["expiresAtMs"] = 1
    records.write()
    with pytest.raises(Refusal, match="^native_prowlarr_key_unavailable$"):
        records.require()


@pytest.mark.parametrize("which", [0, 1])
def test_an_existing_configuration_is_never_replaced(
    records: Records, which: int
) -> None:
    template = records.require()
    path = (records.operator / (records.token + ".json"), records.server)[which]
    path.write_text("mine")
    with pytest.raises(Refusal, match="^session_configuration_exists$"):
        records.require()
    with pytest.raises(Refusal, match="^session_configuration_exists$"):
        config.publish(template, CLIENT, GATEWAY, NAMESPACE, CLOSED)
    assert path.read_text() == "mine"


@pytest.mark.parametrize(
    ("client", "gateway", "namespace"),
    [
        ("short", GATEWAY, NAMESPACE),
        (CLIENT, CLIENT, NAMESPACE),
        (CLIENT, GATEWAY, "net:[0]"),
        (CLIENT, GATEWAY, "net:[" + "9" * 21 + "]"),
        (CLIENT, GATEWAY, None),
    ],
)
def test_an_invalid_observation_writes_nothing(
    records: Records, client: str, gateway: str, namespace: object
) -> None:
    template = records.require()
    with pytest.raises(Refusal, match="^session_observation_invalid$"):
        config.publish(template, client, gateway, namespace, CLOSED)
    assert not records.server.exists()
    assert not (records.operator / (records.token + ".json")).exists()


def test_a_short_or_failed_write_is_never_shown(
    records: Records, monkeypatch: pytest.MonkeyPatch
) -> None:
    template = records.require()
    genuine = os.write
    monkeypatch.setattr(os, "write", lambda fd, raw: genuine(fd, raw[:-1]))
    with pytest.raises(Refusal, match="^session_configuration_uncertain$"):
        config.publish(template, CLIENT, GATEWAY, NAMESPACE, CLOSED)
    monkeypatch.undo()
    assert not (records.operator / (records.token + ".json")).exists()


def test_a_missing_folder_is_uncertain(records: Records) -> None:
    template = records.require()
    records.operator.rename(records.operator.with_name("moved"))
    with pytest.raises(Refusal, match="^session_configuration_uncertain$"):
        config.publish(template, CLIENT, GATEWAY, NAMESPACE, CLOSED)


def test_the_template_is_not_changed_by_its_use(records: Records) -> None:
    template = config.load_template(records.token)
    before = copy.deepcopy(template._engine)
    first = template.complete(CLIENT, GATEWAY, NAMESPACE, CLOSED)
    second = template.complete(CLIENT, GATEWAY, NAMESPACE, CLOSED)
    assert second == first
    assert template._engine == before
