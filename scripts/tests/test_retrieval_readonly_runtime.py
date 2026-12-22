"""Exercise readonly startup through real writer/view/network readers on synthetic OS edges."""

from __future__ import annotations

import sqlite3
import tempfile
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import local_retrieval as runtime
import pytest
from retrieval_config import Refusal
from retrieval_control import NativeControlAuthority, NativeTransferController
from retrieval_dispatch import DispatchBinding, operator_database
from retrieval_native_socket import (
    NativeControlServer,
    NativeControlService,
    NativeSocketCredential,
)
from retrieval_readonly_runtime import ReadonlyRuntimeInspector
from retrieval_relocation import RelocationDestination
from retrieval_source_pin import SourcePinInspector
from retrieval_view import GuardedClientProfile
from test_retrieval_launch import Fixture


def inspector(h: Fixture) -> ReadonlyRuntimeInspector:
    return ReadonlyRuntimeInspector(
        h.service,
        h.view.inspector,
        h.view.binding,
        GuardedClientProfile(h.anchor.client_image, "2" * 64),
        h.net.expected,
        execute=h.net.exchange,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
    )


def endpoint(h: Fixture, *, qualified: bool = True) -> NativeControlService:
    def forbidden(
        _binding: DispatchBinding, _destination: RelocationDestination
    ) -> NativeControlAuthority:
        pytest.fail("Readonly supervision cannot request writable/source authority")

    controller = NativeTransferController(
        h.root,
        forbidden,
        lambda: h.password,
        lambda *_args: False,
        source=SourcePinInspector(h.root, h.root / "not-opened-app.sqlite"),
        now=lambda: h.now,
    )
    return NativeControlService(
        controller,
        NativeSocketCredential("readonly-test", bytes(range(32)), h.now + 60000),
        h.service,
        readonly_runtime=inspector(h) if qualified else None,
        now=lambda: h.now,
    )


def test_readonly_socket_starts_before_any_registration_or_promotion(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path, guarded=True)
    h.launch()
    service = endpoint(h)
    with runtime.locked(h.root):
        observed = inspector(h).observe_locked(h.client)
    assert observed.writer.anchor == h.anchor
    assert observed.observed_at_ms <= h.now
    assert observed.network.view.binding == h.view.binding
    with tempfile.TemporaryDirectory(prefix="pctv-readonly-") as directory:
        server = NativeControlServer(Path(directory) / "control.sock", service)
        try:
            assert server._qualified is True
            assert service.supervise() is True
            assert h.count("start") == 1
            assert h.count("stop") == 0
            assert not (h.root / "not-opened-app.sqlite").exists()
        finally:
            server.server_close()
    assert h.count("stop") == 1


def test_readonly_writer_without_concrete_inspector_is_withdrawn(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path, guarded=True)
    h.launch()
    assert endpoint(h, qualified=False).supervise() is False
    assert h.count("stop") == 1


@pytest.mark.parametrize(
    "kind",
    [
        "pending-dispatch",
        "pending-relocation",
        "pending-promotion",
        "writable-view",
        "network-drift",
        "process-drift",
        "expired-credential",
    ],
)
def test_readonly_phase_refuses_and_withdraws_without_start_or_transfer_replay(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path, guarded=True)
    h.launch()
    service = endpoint(h)
    if kind.startswith("pending-"):
        with runtime.locked(h.root), operator_database(h.root) as db:
            if kind == "pending-dispatch":
                db.execute(
                    "INSERT INTO dispatches(attempt,binding,state) VALUES (?,?,'started')",
                    (h.view.binding.attempt_id, h.view.binding.encode()),
                )
            elif kind == "pending-relocation":
                db.execute(
                    "INSERT INTO relocations(attempt,binding,destination,state) VALUES (?,?,?,'started')",
                    (h.view.binding.attempt_id, h.view.binding.encode(), "{}"),
                )
            else:
                db.execute(
                    "INSERT INTO promotions(client,binding,destination,policy,origin,grant,state) VALUES (?,?,?,'{}','{}','{}','started')",
                    (h.client, h.view.binding.encode(), "{}"),
                )
    elif kind == "writable-view":
        mount = h.view.proc / "101/mountinfo"
        mount.write_text(mount.read_text().replace(" ro,", " rw,"))
    elif kind == "network-drift":
        h.net.profile = replace(h.net.profile, endpoint="8.8.8.8:51820")
    elif kind == "process-drift":
        with closing(sqlite3.connect(h.database)) as db, db:
            db.execute("UPDATE writer_fences SET launch_ticks=43")
    else:
        h.now += 60001
    assert service.supervise() is False
    assert h.count("start") == 1
    assert h.count("stop") == 1


def test_inspector_cannot_observe_a_replacement_or_foreign_profile(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path, guarded=True)
    h.launch()
    observer = inspector(h)
    with (
        runtime.locked(h.root),
        pytest.raises(Refusal, match="readonly_runtime_identity"),
    ):
        observer.observe_locked("f" * 64)
    profile = GuardedClientProfile(h.anchor.client_image, "3" * 64)
    with pytest.raises(Refusal, match="readonly_runtime_configuration"):
        ReadonlyRuntimeInspector(
            h.service,
            h.view.inspector,
            h.view.binding,
            profile,
            h.net.expected,
        )


def test_process_change_during_network_read_is_not_published(tmp_path: Path) -> None:
    h = Fixture(tmp_path, guarded=True)
    h.launch()

    def change(_count: int) -> None:
        with closing(sqlite3.connect(h.database)) as db, db:
            db.execute("UPDATE writer_fences SET launch_ticks=43")

    h.net.on_exchange = change
    observer = inspector(h)
    with runtime.locked(h.root), pytest.raises(Refusal):
        observer.observe_locked(h.client)


def test_completed_promotion_uses_existing_writable_supervision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_retrieval_writable_runtime import Fixture as WritableFixture
    from test_retrieval_writable_runtime import Kernel

    h = WritableFixture(tmp_path)
    Kernel(h, monkeypatch)
    readonly = inspector(h)

    def forbidden(_client: str) -> None:
        pytest.fail("A completed promotion cannot fall back to readonly supervision")

    monkeypatch.setattr(readonly, "observe_locked", forbidden)
    service = NativeControlService(
        h.controller,
        NativeSocketCredential("phase-test", bytes(range(32)), h.now + 60000),
        h.service,
        readonly_runtime=readonly,
        now=lambda: h.now,
    )
    assert service.supervise() is True
    assert h.count("stop") == 0
    assert "torrents/info" in h.http_calls


def test_deadline_and_profile_drift_during_observation_refuse(tmp_path: Path) -> None:
    h = Fixture(tmp_path, guarded=True)
    h.launch()
    reader = inspector(h)
    h.net.on_exchange = lambda _count: setattr(h, "elapsed", 5.0)
    with runtime.locked(h.root), pytest.raises(Refusal):
        reader.observe_locked(h.client)
