"""Exercise real process signals and Unix IPC around concrete readers/controllers, with synthetic kernel/client IO."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import selectors
import signal
import socket
import struct
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import cast

import local_retrieval as runtime
import pytest
from native_service_fixture import composed, configuration
from retrieval_authority import create_native_control_service
from retrieval_config import Refusal
from retrieval_dispatch import operator_database
from retrieval_native_service import run_native_service
from retrieval_native_socket import NativeControlServer, NativeSocketCredential
from test_retrieval_authority import AuthorityFixture
from test_retrieval_native_socket import decode, encode, mac, request


@contextmanager
def actor(mode: str) -> Iterator[subprocess.Popen[bytes]]:
    root = Path(__file__).resolve().parents[2]
    environment = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join(
            [str(root / "scripts"), str(root / "scripts/tests")]
        ),
    )
    child = subprocess.Popen(
        [
            sys.executable,
            "-u",
            str(Path(__file__).with_name("native_service_fixture.py")),
            mode,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=environment,
    )
    try:
        yield child
    finally:
        if child.poll() is None:
            child.kill()
        child.communicate(timeout=10)
        for stream in (child.stdin, child.stdout, child.stderr):
            if stream is not None:
                stream.close()


def event(child: subprocess.Popen[bytes]) -> dict[str, object]:
    assert child.stdout is not None
    # Read a byte at a time so selector readiness cannot miss buffered following JSON lines.
    raw = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(child.stdout, selectors.EVENT_READ)
        while not raw.endswith(b"\n"):
            # Only a hang guard: the actor alone needs about 8 s on a busy machine.
            assert selector.select(60), "Synthetic native actor did not respond"
            value = os.read(child.stdout.fileno(), 1)
            assert value, "Synthetic native actor exited without its lifecycle result"
            raw.extend(value)
            assert len(raw) < 32768
    result: dict[str, object] = json.loads(raw)
    return result


def assert_retained(result: dict[str, object]) -> None:
    assert result["handlers_restored"] is True
    assert result["starts"] == 1
    assert result["retained_application_writers"] == 1


@pytest.mark.parametrize("termination", [signal.SIGTERM, signal.SIGINT])
def test_termination_drains_and_restores_handlers(termination: signal.Signals) -> None:
    with actor("normal") as child:
        assert event(child)["event"] == "ready"
        child.send_signal(termination)
        result = event(child)
        assert child.wait(10) == 0
        assert result["result"] == "stopped"
        assert result["writer_state"] == "fenced"
        assert result["socket_exists"] is False
        assert result["stops"] == 1
        assert_retained(result)


@pytest.mark.parametrize(
    "mode,reason",
    [
        ("startup-failure", "native_supervision_unavailable"),
        ("supervision-failure", "native_service_supervision_lost"),
        ("ready-failure", "synthetic_ready_failure"),
        ("stale", "native_socket_path_invalid"),
    ],
)
def test_failures_withdraw_and_never_report_success(mode: str, reason: str) -> None:
    with actor(mode) as child:
        result = event(child)
        if result["event"] == "ready":
            result = event(child)
        assert child.wait(10) == 2
        assert result["result"] == reason
        assert result["writer_state"] == "fenced"
        assert result["socket_exists"] is (mode == "stale")
        assert result["retained_socket"] == ("retained" if mode == "stale" else None)
        assert_retained(result)


def test_uncertain_withdrawal_cannot_be_a_clean_stop() -> None:
    with actor("withdrawal-failure") as child:
        assert event(child)["event"] == "ready"
        child.send_signal(signal.SIGTERM)
        result = event(child)
        assert child.wait(10) == 2
        assert result["result"] == "native_service_withdrawal_unconfirmed"
        assert result["writer_state"] == "fencing"
        assert result["socket_exists"] is False
        assert_retained(result)


def test_accepted_authenticated_read_finishes_before_signal_shutdown() -> None:
    with actor("drain") as child:
        ready = event(child)
        body = base64.b64decode(cast(str, ready["request"]))
        frame = struct.pack("!I", len(body)) + body + mac(body)
        with socket.socket(socket.AF_UNIX) as connection:
            connection.settimeout(10)
            connection.connect(cast(str, ready["socket"]))
            connection.sendall(frame)
            connection.shutdown(socket.SHUT_WR)
            assert event(child)["event"] == "operation-entered"
            child.send_signal(signal.SIGTERM)
            assert child.poll() is None
            assert child.stdin is not None
            child.stdin.write(b"release\n")
            child.stdin.flush()
            response = bytearray()
            while packet := connection.recv(65536):
                response.extend(packet)
            assert (
                decode(bytes(response), cast(str, ready["request_id"]))["kind"]
                == "snapshot"
            )
        result = event(child)
        assert child.wait(10) == 0
        assert result["result"] == "stopped"
        assert result["writer_state"] == "fenced"
        assert_retained(result)


def test_quiescence_cannot_reopen_admission_or_delete_socket_early(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    service = create_native_control_service(
        h.provider,
        NativeSocketCredential("lifecycle-test", bytes(range(32)), h.now + 60000),
        execute=h.http,
        promotion_execute=h.promote,
        now=lambda: h.now,
    )
    with NativeControlServer(tmp_path / "control.sock", service) as server:
        assert server.accepting_requests is True
        server.begin_shutdown()
        server.begin_shutdown()
        server.service_actions()
        assert server.accepting_requests is False
        assert (tmp_path / "control.sock").exists()
        raw = encode(request(h))
        signature = mac(raw)
        with pytest.raises(Refusal, match="native_request_unavailable"):
            service.exchange(raw, signature)
        assert h.count("stop") == 0
    assert h.state() == "fenced"
    assert not (tmp_path / "control.sock").exists()


def test_non_main_thread_refuses_before_changing_handlers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    service = create_native_control_service(
        h.provider,
        NativeSocketCredential("lifecycle-test", bytes(range(32)), h.now + 60000),
        execute=h.http,
        now=lambda: h.now,
    )
    previous = signal.getsignal(signal.SIGTERM)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(run_native_service, service, tmp_path / "control.sock")
        with pytest.raises(Refusal, match="native_service_context_invalid"):
            future.result(5)
    assert signal.getsignal(signal.SIGTERM) == previous
    assert h.count("stop") == 0
    assert not (tmp_path / "control.sock").exists()


@pytest.mark.parametrize("mode", ["startup-signal", "supervision-signal"])
def test_signal_during_supervision_is_a_normal_drain_not_a_false_failure(
    mode: str,
) -> None:
    with actor(mode) as child:
        result = event(child)
        if result["event"] == "ready":
            result = event(child)
        assert child.wait(10) == 0
        assert result["result"] == "stopped"
        assert result["writer_state"] == "fenced"
        assert result["socket_exists"] is False
        assert_retained(result)


def test_configuration_assembles_actual_readers_promotion_grants_and_supervision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "retrieval_native_service.observe_native_lifetime",
        lambda *args, **kwargs: "a" * 64,
    )
    before = len(h.calls)
    service = composed(h, configuration(h, tmp_path / "control.sock"))
    assert len(h.calls) == before
    assert not (tmp_path / "control.sock").exists()
    assert service.supervise() is True
    assert service._preparation is not None
    service._preparation.apply("promote", h.binding, h.destination)
    assert service.supervise() is True
    h.change = "lifetime_qualified"
    assert service.supervise() is False
    assert h.state() == "fenced"


@pytest.mark.parametrize(
    "kind",
    [
        "generation",
        "digest",
        "misaligned",
        "oversized",
        "inode-limit",
        "bool-limit",
        "relative",
        "traversal",
        "socket",
        "project",
        "rate",
        "bytes-bool",
        "inodes",
        "network",
        "credential",
        "search-same-name",
        "search-same-key",
        "search-expired",
        "search-missing",
        "port-zero",
        "port-high",
        "port-bool",
    ],
)
def test_configuration_refuses_bad_scope_before_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    config = configuration(h, tmp_path / "control.sock")
    if kind == "generation":
        config = replace(config, generation="../invalid")
    elif kind == "misaligned":
        config = replace(config, hard_bytes=4097)
    elif kind == "oversized":
        config = replace(config, hard_bytes=config.owner_limit_bytes + 1024)
    elif kind == "inode-limit":
        config = replace(config, hard_inodes=config.minimum_inodes - 1)
    elif kind == "bool-limit":
        config = replace(config, hard_inodes=True)
    elif kind == "digest":
        config = replace(config, lifetime_package_digest="true")
    elif kind == "relative":
        config = replace(config, installation_root=Path("relative"))
    elif kind == "traversal":
        config = replace(config, application_database=tmp_path / ".." / "app.sqlite")
    elif kind == "socket":
        config = replace(config, socket_path=tmp_path / "other.sock")
    elif kind == "project":
        config = replace(config, project_id=0)
    elif kind == "rate":
        config = replace(config, maximum_rate=1023)
    elif kind == "bytes-bool":
        config = replace(config, owner_limit_bytes=True)
    elif kind == "inodes":
        config = replace(config, minimum_inodes=0)
    elif kind == "network":
        config = replace(
            config,
            network=replace(
                config.network, binding=replace(h.binding, client_id="f" * 64)
            ),
        )
    elif kind == "search-same-name":
        search = replace(config.search_credential, name=config.credential.name)
        config = replace(config, search_credential=search)
    elif kind == "search-same-key":
        search = replace(config.search_credential, key=config.credential.key)
        config = replace(config, search_credential=search)
    elif kind == "search-expired":
        search = replace(config.search_credential, expires_at_ms=h.now)
        config = replace(config, search_credential=search)
    elif kind == "search-missing":
        config = replace(config, search_credential=None)  # type: ignore[arg-type]
    elif kind in ("port-zero", "port-high", "port-bool"):
        port = {"port-zero": 0, "port-high": 65536, "port-bool": True}[kind]
        config = replace(config, prowlarr_port=port)
    else:
        config = replace(
            config, credential=replace(config.credential, expires_at_ms=h.now)
        )
    before = len(h.calls)
    with pytest.raises(Refusal):
        composed(h, config)
    assert len(h.calls) == before
    assert h.state() == "running"


def test_fixed_network_expectation_rebinds_only_owned_jobs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    config = configuration(h, tmp_path / "control.sock")
    service = composed(h, config)
    assert service._readonly_runtime is not None
    expected = service._readonly_runtime._network._profile
    changed = replace(h.binding, attempt_id="12345678-1234-4234-8234-123456789abc")
    found = expected(changed)
    assert found.binding == changed
    assert found.firewall_v4 == config.network.firewall_v4
    for field in ("client_id", "storage_id", "installation_id", "namespace_id"):
        value = {
            "client_id": "f" * 64,
            "storage_id": "12345678-1234-4234-8234-123456789abc",
            "installation_id": "f" * 16,
            "namespace_id": "net:[9999]",
        }[field]
        bad = replace(h.binding)
        object.__setattr__(bad, field, value)
        with pytest.raises(Refusal, match="native_network_scope_changed"):
            expected(bad)


def test_composed_writer_cannot_withdraw_a_foreign_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    service = composed(h, configuration(h, tmp_path / "control.sock"))
    before = len(h.calls)
    with pytest.raises(Refusal, match="writer_permission_unavailable"):
        service._writer.fence("f" * 64)
    assert len(h.calls) == before
    assert h.state() == "running"


@pytest.mark.parametrize("phase", ["readonly", "promotion", "writable", "unavailable"])
def test_live_lifetime_loss_blocks_composed_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    config = configuration(h, tmp_path / "control.sock")
    changed = phase == "readonly"
    calls = []

    def measure(token: str, anchor: object, *, execute: object) -> str:
        assert token == config.generation
        assert anchor == h.service.running_incarnation_locked(h.client)
        assert callable(execute)
        calls.append(token)
        if changed and phase == "unavailable":
            raise Refusal("native_lifetime_unavailable")
        return "f" * 64 if changed else config.lifetime_package_digest

    monkeypatch.setattr("retrieval_native_service.observe_native_lifetime", measure)
    service = composed(h, config)
    if phase != "readonly":
        assert service.supervise()
        assert calls
        calls.clear()
        assert service._preparation is not None
        if phase == "writable":
            service._preparation.apply("promote", h.binding, h.destination)
            assert calls
            assert len(h.promotions) == 1
            calls.clear()
        changed = True
        if phase in ("promotion", "unavailable"):
            with pytest.raises(Refusal):
                service._preparation.apply("promote", h.binding, h.destination)
            assert calls
            assert not h.promotions
            return
    assert not service.supervise()
    assert calls
    assert h.state() == "fenced"


@pytest.mark.parametrize("kind", ["bytes", "inodes", "drift"])
def test_generation_limits_block_otherwise_valid_quota(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    config = configuration(h, tmp_path / "control.sock")
    monkeypatch.setattr(
        "retrieval_native_service.observe_native_lifetime",
        lambda *args, **kwargs: config.lifetime_package_digest,
    )
    if kind == "bytes":
        config = replace(config, hard_bytes=8192)
    if kind == "inodes":
        config = replace(config, hard_inodes=101)
    service = composed(h, config)
    assert service._preparation is not None
    if kind == "drift":
        service._preparation.apply("promote", h.binding, h.destination)
        assert service.supervise()
        h.kernel.hard = 8
        assert not service.supervise()
        assert h.state() == "fenced"
    else:
        with pytest.raises(Refusal):
            service._preparation.apply("promote", h.binding, h.destination)
        assert h.kernel.reads > 0
        assert not h.promotions


@pytest.mark.parametrize(
    "case",
    [
        "empty",
        "occupied",
        "valid",
        "missing",
        "extra",
        "late",
        "metadata",
        "path",
        "digest",
        "client",
        "expired",
        "unsettled",
    ],
)
def test_complete_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    config = configuration(h, tmp_path / "control.sock")
    monkeypatch.setattr(
        "retrieval_native_service.observe_native_lifetime",
        lambda *args, **kwargs: config.lifetime_package_digest,
    )
    empty = case in {"empty", "occupied"}
    if empty:
        with runtime.locked(h.root), operator_database(h.root) as db, db:
            db.execute("DELETE FROM relocations")
            db.execute("DELETE FROM dispatches")
    else:
        h.composed_promotion.promote(h.binding, h.destination)
    if case in {"empty", "missing"}:
        h.info.clear()
    elif case == "extra":
        h.info.extend(h.info.copy())
    elif case == "metadata":
        h.info[0]["has_metadata"] = False
    elif case == "path":
        h.info[0]["content_path"] = "/data/foreign/payload"
    elif case == "unsettled":
        with runtime.locked(h.root), operator_database(h.root) as db, db:
            db.execute("DELETE FROM relocations")

    def http(args: list[str], data: bytes, limit: int) -> bytes:
        result = h.http(args, data, limit)
        if "torrents/info" in h.http_calls[before_calls:]:
            if case == "late":
                h.info.clear()
            if case == "expired":
                h.elapsed += 6
        return result

    before_calls = len(h.http_calls)
    endpoint = composed(h, config, http)
    message = request(h, "inventory")
    digest = hashlib.sha256(encode([] if empty else [message["binding"]])).hexdigest()
    message.update(binding=digest if case != "digest" else "0" * 64, version=4)
    if case == "client":
        cast(dict[str, object], message["client"])["clientId"] = "f" * 64
    raw = encode(message)
    reply = decode(endpoint.exchange(raw, mac(raw)), str(message["requestId"]), 4)
    if case in {"valid", "empty"}:
        assert reply["kind"] == "inventory"
        assert reply["snapshot"] == {"digest": digest, "observedAtMs": h.now}
        assert h.http_calls[-4:] == [
            "login",
            "app/preferences",
            "torrents/info",
            "torrents/info",
        ]
    else:
        assert reply["kind"] == "unavailable"
    if case in {"client", "digest", "unsettled"}:
        assert len(h.http_calls) == before_calls


def test_inventory_protocol_never_accepts_control_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    endpoint = composed(h, configuration(h, tmp_path / "control.sock"))
    message = request(h, "inventory")
    message.update(binding="a" * 64, version=4)
    variants: tuple[dict[str, object], ...] = (
        {"operation": "start"},
        {"binding": "bad"},
        {"rate": 1},
        {"client": {}},
        {"version": 1},
    )
    for changes in variants:
        raw = encode({**message, **changes})
        signature = mac(raw)
        with pytest.raises(Refusal):
            endpoint.exchange(raw, signature)
    body = encode(message)
    unsigned = bytes(32)
    with pytest.raises(Refusal):
        endpoint.exchange(body, unsigned)
    assert not h.http_calls
