"""Exercise authenticated local IPC against the real native journal/controller on synthetic IO."""

from __future__ import annotations

import hmac
import json
import socket
import sqlite3
import struct
import tempfile
import threading
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Protocol, cast
from uuid import uuid4

import local_retrieval as runtime
import pytest
import retrieval_native_socket as wire
from retrieval_config import Refusal
from retrieval_control import (
    KEPT_COMMANDS,
    NativeControlAuthority,
    NativeTransferController,
)
from retrieval_dispatch import DispatchBinding, operator_database
from retrieval_native_socket import (
    NativeControlServer,
    NativeControlService,
    NativeSocketCredential,
)
from retrieval_relocation import RelocationDestination
from retrieval_search import NativeSearchServer
from retrieval_writer import WriterLifecycle
from source_pin_fixture import source_pin_fixture
from test_retrieval_control import Fixture
from test_retrieval_writer import Fixture as WriterFixture

KEY = bytes(range(32))


class RequestFixture(Protocol):
    @property
    def binding(self) -> DispatchBinding: ...

    @property
    def destination(self) -> RelocationDestination: ...

    @property
    def now(self) -> int: ...


def request(
    h: RequestFixture,
    operation: str = "read",
    *,
    rate: object = None,
    identity: str | None = None,
) -> dict[str, object]:
    b = h.binding
    return {
        "binding": {
            "attemptId": b.attempt_id,
            "backend": "qbittorrent",
            "expectedBytes": b.expected_bytes,
            "generationId": h.destination.generation_id,
            "layoutFingerprint": b.layout_fingerprint,
            "sourceId": b.source_id,
            "upstreamReference": b.reference,
        },
        "client": {
            "clientId": b.client_id,
            "installationId": b.installation_id,
            "namespaceId": b.namespace_id,
            "storageId": b.storage_id,
        },
        "issuedAtMs": h.now,
        "operation": operation,
        "rate": rate,
        "requestId": identity or str(uuid4()),
        "validUntilMs": h.now + 5000,
        "version": 1,
    }


def encode(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()


def mac(raw: bytes) -> bytes:
    return hmac.digest(KEY, b"pctv-native-request-v1\n" + raw, "sha256")


def service(h: Fixture) -> NativeControlService:
    return NativeControlService(
        h.native,
        NativeSocketCredential("retrieval-control-test", KEY, h.now + 60_000),
        WriterLifecycle(h.root, lambda _client: False),
        now=lambda: h.now,
    )


def decode(frame: bytes, identity: str, version: int = 1) -> dict[str, object]:
    size = struct.unpack("!I", frame[:4])[0]
    assert 1 <= size <= 4 * 1024 * 1024
    assert len(frame) == size + 36
    body = frame[4:-32]
    assert hmac.compare_digest(
        frame[-32:],
        hmac.digest(
            KEY,
            b"pctv-native-response-v1\n" + identity.encode() + b"\n" + body,
            "sha256",
        ),
    )
    value: dict[str, object] = json.loads(body)
    assert value["requestId"] == identity
    assert value["version"] == version
    return value


def test_authenticated_read_and_durable_control_use_actual_native_history(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    endpoint = service(h)
    value = request(h, "set_rate", rate=500)
    raw = encode(value)
    reply = decode(endpoint.exchange(raw, mac(raw)), str(value["requestId"]))
    assert reply["kind"] == "snapshot"
    assert h.calls.count("control/set_rate") == 1
    decode(endpoint.exchange(raw, mac(raw)), str(value["requestId"]))
    assert (
        h.calls.count("control/set_rate") == 1
    )  # Completed UUID lookup never repeats its POST.
    value = request(h, "start")
    raw = encode(value)
    assert (
        decode(endpoint.exchange(raw, mac(raw)), str(value["requestId"]))["kind"]
        == "snapshot"
    )
    assert h.calls.count("control/start") == 1


def test_old_frame_of_a_removed_command_is_refused_before_native_io(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    value = request(h, "stop")
    raw = encode(value)
    endpoint = service(h)
    decode(endpoint.exchange(raw, mac(raw)), str(value["requestId"]))
    h.finished_commands(KEPT_COMMANDS)
    newer = request(h, "stop")
    signed = encode(newer)
    decode(endpoint.exchange(signed, mac(signed)), str(newer["requestId"]))
    assert h.control_state(str(value["requestId"])) is None
    before = list(h.calls)
    signature = mac(raw)
    h.now += 5000
    with pytest.raises(Refusal, match="^native_request_stale$"):
        endpoint.exchange(raw, signature)
    assert h.calls == before


@pytest.mark.parametrize(
    "kind",
    [
        "mac",
        "duplicate",
        "extra-proof",
        "expired",
        "future",
        "rate-bool",
        "unknown-op",
        "version-bool",
    ],
)
def test_bad_authentication_or_envelope_never_reaches_native_io(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    value = request(h)
    if kind == "extra-proof":
        value["quotaQualified"] = True
    elif kind == "expired":
        value["validUntilMs"] = h.now
    elif kind == "future":
        value["issuedAtMs"] = h.now + 1
    elif kind == "rate-bool":
        value.update(operation="set_rate", rate=True)
    elif kind == "unknown-op":
        value["operation"] = "docker-exec"
    elif kind == "version-bool":
        value["version"] = True
    raw = encode(value)
    if kind == "duplicate":
        raw = raw[:-1] + b',"version":1}'
    signed = b"x" * 32 if kind == "mac" else mac(raw)
    before = list(h.calls)
    endpoint = service(h)
    with pytest.raises(Refusal):
        endpoint.exchange(raw, signed)
    assert h.calls == before


@pytest.mark.parametrize(
    "field", ["generationId", "sourceId", "upstreamReference", "expectedBytes"]
)
def test_authenticated_foreign_selectors_do_not_supply_native_identity(
    tmp_path: Path, field: str
) -> None:
    h = Fixture(tmp_path)
    value = request(h, "start")
    selected = value["binding"]
    assert isinstance(selected, dict)
    selected[field] = {
        "generationId": str(uuid4()),
        "sourceId": "foreign",
        "upstreamReference": "e" * 40,
        "expectedBytes": 100,
    }[field]
    raw = encode(value)
    before = list(h.calls)
    assert (
        decode(service(h).exchange(raw, mac(raw)), str(value["requestId"]))["kind"]
        == "unavailable"
    )
    assert h.calls == before


def test_remote_unknown_write_stays_fenced_across_new_socket_services(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.control_failure = "after"
    value = request(h, "start")
    raw = encode(value)
    assert (
        decode(service(h).exchange(raw, mac(raw)), str(value["requestId"]))["kind"]
        == "unavailable"
    )
    assert h.control_state(str(value["requestId"])) == "started"
    h.control_failure = ""
    assert (
        decode(service(h).exchange(raw, mac(raw)), str(value["requestId"]))["kind"]
        == "unavailable"
    )
    assert h.calls.count("control/start") == 1


def test_readonly_resolution_cannot_mutate_the_operator_journal(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    with runtime.locked(h.root), operator_database(h.root, readonly=True) as db:
        assert db.execute("SELECT state FROM promotions").fetchone() == ("complete",)
        with pytest.raises(sqlite3.OperationalError):
            db.execute("DELETE FROM promotions")


def test_actual_unix_socket_frame_and_peer_permissions_with_synthetic_native_io(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    value = request(h)
    raw = encode(value)
    with tempfile.TemporaryDirectory(prefix="pctv-native-") as directory:
        path = Path(directory) / "control.sock"
        endpoint = NativeControlServer(path, service(h))
        thread = threading.Thread(target=endpoint.serve_forever)
        thread.start()
        try:
            assert path.stat().st_mode & 0o777 == 0o600
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(3)
                client.connect(str(path))
                client.sendall(struct.pack("!I", len(raw)) + raw + mac(raw))
                client.shutdown(socket.SHUT_WR)
                parts = bytearray()
                while part := client.recv(65536):
                    parts.extend(part)
            assert decode(bytes(parts), str(value["requestId"]))["kind"] == "snapshot"
        finally:
            endpoint.shutdown()
            thread.join(3)
            assert not thread.is_alive()
            endpoint.server_close()
        assert not path.exists()


def test_existing_socket_path_is_never_replaced_or_unlinked(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    with tempfile.TemporaryDirectory(prefix="pctv-native-") as directory:
        path = Path(directory) / "control.sock"
        path.write_text("retained")
        endpoint = service(h)
        with pytest.raises(Refusal, match="native_socket_path_invalid"):
            NativeControlServer(path, endpoint)
        assert path.read_text() == "retained"


def test_framing_has_an_absolute_deadline_not_a_resettable_idle_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    values = iter([0.0, 1.9, 2.1])
    monkeypatch.setattr(time, "monotonic", lambda: next(values, 2.1))
    timeouts: list[float] = []

    class Boundary:
        def settimeout(self, value: float) -> None:
            timeouts.append(value)

        def recv(self, _size: int) -> bytes:
            return b"x"

    invalid = cast(socket.socket, Boundary())
    with pytest.raises(Refusal, match="native_frame_deadline"):
        wire._receive(invalid, 10, 2)
    assert len(timeouts) == 2
    assert timeouts[0] == 2
    assert 0 < timeouts[1] < 0.11


def test_active_service_must_drain_before_socket_cleanup(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    with tempfile.TemporaryDirectory(prefix="pctv-native-") as directory:
        path = Path(directory) / "control.sock"
        endpoint = NativeControlServer(path, service(h))
        endpoint._lifecycle.acquire()
        try:
            with pytest.raises(Refusal, match="native_socket_drain_required"):
                endpoint.server_close()
            assert path.exists()
        finally:
            endpoint._lifecycle.release()
            endpoint.server_close()
        assert not path.exists()


def test_wrong_kernel_peer_uid_cannot_use_an_authenticated_service(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)

    class Peer:
        def getsockopt(self, _level: int, _option: int, _size: int) -> bytes:
            return struct.pack("=3i", 123, 1001, 1000)

    with tempfile.TemporaryDirectory(prefix="pctv-native-") as directory:
        endpoint = NativeControlServer(Path(directory) / "control.sock", service(h))
        try:
            assert endpoint.verify_request(cast(socket.socket, Peer()), "") is False
        finally:
            endpoint.server_close()


def test_credential_expiry_after_native_completion_cannot_publish_authority(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    moments = iter([h.now, h.now, h.now, h.now + 2])
    endpoint = NativeControlService(
        h.native,
        NativeSocketCredential("retrieval-control-test", KEY, h.now + 1),
        WriterLifecycle(h.root, lambda _client: False),
        now=lambda: next(moments, h.now + 2),
    )
    value = request(h, "start")
    raw = encode(value)
    signature = mac(raw)
    with pytest.raises(Refusal, match="native_credential_unavailable"):
        endpoint.exchange(raw, signature)
    assert h.control_state(str(value["requestId"])) == "complete"
    assert h.calls.count("control/start") == 1


@pytest.mark.parametrize("mode", ["exchange", "supervision", "shutdown"])
def test_withdrawn_native_policy_fences_actual_owned_writer(
    tmp_path: Path, mode: str
) -> None:
    h = WriterFixture(tmp_path)
    h.prepare()
    h.running()
    binding = h.view.binding
    generation = str(uuid4())
    folder = h.root / "transfer/downloads" / generation
    folder.mkdir(mode=0o700)
    payload = folder / "payload"
    payload.touch(mode=0o600)
    info = payload.stat()
    destination = RelocationDestination(
        generation, info.st_dev, info.st_ino, folder.stat().st_ino
    )
    source, _database = source_pin_fixture(h.root, binding, destination, lambda: h.now)
    with runtime.locked(h.root), operator_database(h.root) as db:
        db.execute(
            "INSERT INTO dispatches(attempt,binding,state) VALUES (?,?,'complete')",
            (binding.attempt_id, binding.encode()),
        )
        db.execute(
            "INSERT INTO relocations(attempt,binding,destination,state) VALUES (?,?,?,'complete')",
            (binding.attempt_id, binding.encode(), destination.encode()),
        )

    def withdrawn(
        _binding: DispatchBinding, _destination: RelocationDestination
    ) -> NativeControlAuthority:
        raise Refusal("synthetic_policy_withdrawn")

    def forbidden(_args: list[str], _data: bytes, _limit: int) -> bytes:
        pytest.fail("Withdrawn authority must refuse before any private HTTP command")

    controller = NativeTransferController(
        h.root,
        withdrawn,
        lambda: "synthetic-password",
        lambda *_args: True,
        source=source,
        execute=forbidden,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
    )
    endpoint = NativeControlService(
        controller,
        NativeSocketCredential("retrieval-control-test", KEY, h.now + 60_000),
        h.service,
        now=lambda: h.now,
    )
    identity = str(uuid4())
    raw = encode(
        {
            "binding": {
                "attemptId": binding.attempt_id,
                "backend": "qbittorrent",
                "expectedBytes": binding.expected_bytes,
                "generationId": destination.generation_id,
                "layoutFingerprint": binding.layout_fingerprint,
                "sourceId": binding.source_id,
                "upstreamReference": binding.reference,
            },
            "client": {
                "clientId": binding.client_id,
                "installationId": binding.installation_id,
                "namespaceId": binding.namespace_id,
                "storageId": binding.storage_id,
            },
            "issuedAtMs": h.now,
            "operation": "read",
            "rate": None,
            "requestId": identity,
            "validUntilMs": h.now + 5000,
            "version": 1,
        }
    )
    if mode == "shutdown":
        assert endpoint.withdraw_owned() is True
    elif mode == "supervision":
        assert endpoint.supervise() is False
    else:
        assert decode(endpoint.exchange(raw, mac(raw)), identity) == {
            "kind": "unavailable",
            "requestId": identity,
            "version": 1,
        }
    assert h.state() == "fenced"
    assert sum(args[:2] == ["docker", "stop"] for args in h.calls) == 1


def test_writer_from_another_installation_is_refused(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    credential = NativeSocketCredential("retrieval-control-test", KEY, h.now + 60_000)
    lifecycle = WriterLifecycle(tmp_path / "foreign", lambda _client: False)
    with pytest.raises(Refusal, match="native_controller_unqualified"):
        NativeControlService(
            h.native,
            credential,
            lifecycle,
            now=lambda: h.now,
        )


def test_periodic_supervision_uses_retained_writer_without_application_traffic(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    with closing(sqlite3.connect(h.app_database)) as db, db:
        db.execute("DELETE FROM retrieval_cache_pins")
    before = len([call for call in h.calls if call.startswith("control/")])
    assert service(h).supervise() is True
    assert len([call for call in h.calls if call.startswith("control/")]) == before


@pytest.mark.parametrize(
    "kind",
    [
        "vpn",
        "rate-policy",
        "upload-drift",
        "grant",
        "writer-barrier",
        "credential",
        "unknown-command",
    ],
)
def test_supervision_withdrawal_never_mutates_or_replays_a_torrent(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    endpoint = service(h)
    if kind == "vpn":
        h.authority = replace(h.authority, vpn_ready=False)
    elif kind == "rate-policy":
        h.authority = replace(h.authority, rate_policy_enforced=False)
    elif kind == "upload-drift":
        h.native.apply(str(uuid4()), h.binding, h.destination, "start")
        h.info[0]["up_limit"] = h.properties["up_limit"] = -1
    elif kind == "grant":
        h.native.apply(str(uuid4()), h.binding, h.destination, "set_rate", 500)
        h.native.apply(str(uuid4()), h.binding, h.destination, "start")
        h.maximum_rate = 100
    elif kind == "writer-barrier":
        with closing(sqlite3.connect(h.app_database)) as db, db:
            db.execute("DELETE FROM retrieval_cache_writers")
    elif kind == "credential":
        h.now += 60_000
    else:
        h.control_failure = "after"
        with pytest.raises(Refusal):
            h.native.apply(str(uuid4()), h.binding, h.destination, "start")
    writes = [call for call in h.calls if call.startswith("control/")]
    assert endpoint.supervise() is False
    assert [call for call in h.calls if call.startswith("control/")] == writes


def test_server_periodic_failure_latches_unavailable_after_policy_returns(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    clock = [0.0]
    with tempfile.TemporaryDirectory(prefix="pctv-native-") as directory:
        endpoint = NativeControlServer(
            Path(directory) / "control.sock", service(h), monotonic=lambda: clock[0]
        )
        try:
            assert endpoint._qualified
            h.authority = replace(h.authority, vpn_ready=False)
            clock[0] = 2.0
            endpoint.service_actions()
            assert not endpoint._qualified
            calls = list(h.calls)
            h.authority = replace(h.authority, vpn_ready=True)
            clock[0] = 4.0
            endpoint.service_actions()
            assert not endpoint._qualified
            assert h.calls == calls
        finally:
            endpoint.server_close()


def test_supervision_does_not_adopt_a_replacement_client(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    endpoint = service(h)
    assert endpoint.supervise() is True
    original = endpoint._owned_client
    with runtime.locked(h.root), operator_database(h.root) as db:
        db.execute("UPDATE writer_fences SET client=?", ("f" * 64,))
    calls = list(h.calls)
    assert endpoint.supervise() is False
    assert endpoint._owned_client == original
    assert h.calls == calls


def test_initial_supervision_failure_removes_only_its_new_socket(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.authority = replace(h.authority, vpn_ready=False)
    with tempfile.TemporaryDirectory(prefix="pctv-native-") as directory:
        path = Path(directory) / "control.sock"
        endpoint = service(h)
        with pytest.raises(Refusal, match="native_supervision_unavailable"):
            NativeControlServer(path, endpoint)
        assert not path.exists()
    assert not any(call.startswith("control/") for call in h.calls)


@pytest.mark.parametrize(
    ("version", "operation"),
    [(6, "observe_source"), (7, "read"), (0, "read"), (9, "read")],
)
def test_retired_search_and_unknown_versions_are_refused_on_the_control_socket(
    tmp_path: Path, version: int, operation: str
) -> None:
    """Version 6 is retired (ADR-0049 D3); 7 belongs to search.sock only."""
    h = Fixture(tmp_path)
    value = request(h, operation)
    value["version"] = version
    raw = encode(value)
    before = list(h.calls)
    endpoint = service(h)
    signature = mac(raw)
    with pytest.raises(Refusal, match="native_request_invalid"):
        endpoint.exchange(raw, signature)
    assert h.calls == before


def test_control_request_is_answered_while_a_search_is_in_flight(
    tmp_path: Path,
) -> None:
    """ADR-0049 condition 1: the search slot never holds the control slot."""
    from test_retrieval_search import Harness, _exchange

    h = Fixture(tmp_path)
    search = Harness()
    search.block = threading.Event()
    value = request(h)
    raw = encode(value)
    with tempfile.TemporaryDirectory(prefix="pctv-native-") as directory:
        control_path = Path(directory) / "control.sock"
        search_path = Path(directory) / "search.sock"
        control = NativeControlServer(control_path, service(h))
        searcher = NativeSearchServer(search_path, search.service)
        threads = [
            threading.Thread(target=control.serve_forever),
            threading.Thread(target=searcher.serve_forever),
        ]
        for thread in threads:
            thread.start()
        pending = threading.Thread(
            target=_exchange,
            args=(search_path, search.request("list_indexers")),
        )
        try:
            pending.start()
            assert search.entered.wait(3)
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(3)
                client.connect(str(control_path))
                client.sendall(struct.pack("!I", len(raw)) + raw + mac(raw))
                client.shutdown(socket.SHUT_WR)
                parts = bytearray()
                while part := client.recv(65536):
                    parts.extend(part)
            assert decode(bytes(parts), str(value["requestId"]))["kind"] == "snapshot"
            assert pending.is_alive()  # The search is still blocked in the gateway.
        finally:
            search.block.set()
            pending.join(3)
            for endpoint in (control, searcher):
                endpoint.shutdown()
            for thread in threads:
                thread.join(3)
            control.server_close()
            searcher.server_close()
