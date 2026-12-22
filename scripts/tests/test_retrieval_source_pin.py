"""Prove native source inspection against real application migrations, WAL and cache objects."""

from __future__ import annotations

import ctypes
import json
import os
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import local_retrieval as runtime
import pytest
import retrieval_source_pin as pins
from retrieval_config import Refusal
from retrieval_control import NativeControlAuthority, NativeTransferController
from retrieval_native_socket import NativeControlService, NativeSocketCredential
from retrieval_source_pin import SourcePinInspector, descriptor_birth_ns
from retrieval_writer import WriterLifecycle
from test_retrieval_control import Fixture


def change(h: Fixture, sql: str, values: tuple[object, ...] = ()) -> None:
    with closing(sqlite3.connect(h.app_database)) as db:
        db.execute(sql, values)
        db.commit()


def observe(h: Fixture) -> pins.SourcePinObservation:
    with runtime.locked(h.root):
        return h.source.observe_locked(h.binding, h.destination)


def test_original_accepted_source_retained_pin_and_descriptor_identity(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    before = h.app_database.read_bytes()
    result = observe(h)
    assert result.binding == h.binding
    assert result.destination == h.destination
    assert result.observed_at_ms == h.now
    assert len(result.pins) == 1
    assert len(result.epoch) == 36
    assert h.app_database.read_bytes() == before
    assert h.payload.read_bytes() == b""
    # Growing the same owned file is valid; length never proves verified playback bytes.
    h.payload.write_bytes(b"data")
    assert observe(h).destination == h.destination


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM retrieval_cache_writers",
        "UPDATE retrieval_cache_pins SET token='not-a-uuid'",
        "UPDATE retrieval_cache_runtime SET epoch='00000000-0000-4000-8000-000000000001'",
        "UPDATE retrieval_cache_generations SET reconciled_epoch=NULL",
        "UPDATE retrieval_cache_generations SET reserved_bytes=0",
        "UPDATE retrieval_cache_generations SET backend='other'",
        "UPDATE retrieval_cache_generations SET source_id='other'",
        "UPDATE retrieval_cache_generations SET layout_fingerprint='other'",
        "UPDATE retrieval_cache_generations SET cache_object=NULL",
        "UPDATE preparation_attempts SET state='retired',retirement_reason='finished'",
        "UPDATE preparation_attempts SET backend='other'",
        "UPDATE retrieval_registrations SET namespace_id='net:[9999]'",
        "UPDATE retrieval_registrations SET installation_id='ffffffffffffffff'",
        "UPDATE retrieval_registrations SET reference='eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee'",
        "UPDATE retrieval_registrations SET source_name='other.mp4'",
        "UPDATE retrieval_registrations SET expected_bytes=100",
        "UPDATE retrieval_registrations SET dispatched_at_ms=NULL",
        "UPDATE retrieval_registrations SET dispatched_at_ms=9007199254740991",
        "DELETE FROM retrieval_registrations",
        "INSERT INTO retrieval_cache_eviction(id,token,generation_id,reason) SELECT 1,'token',id,'idle_playback' FROM retrieval_cache_generations",
    ],
)
def test_durable_source_or_deletion_barrier_withdrawal_refuses_without_control_io(
    tmp_path: Path, sql: str
) -> None:
    h = Fixture(tmp_path)
    change(h, sql)
    before = list(h.calls)
    with pytest.raises(Refusal):
        h.native.apply(str(uuid4()), h.binding, h.destination, "start")
    assert h.calls == before
    with pytest.raises(Refusal):
        observe(h)


@pytest.mark.parametrize(
    "field",
    [
        "device",
        "inode",
        "birthtimeNs",
        "directoryInode",
        "directoryBirthtimeNs",
        "extra",
    ],
)
def test_retained_cache_identity_is_not_an_authority_claim(
    tmp_path: Path, field: str
) -> None:
    h = Fixture(tmp_path)
    with closing(sqlite3.connect(h.app_database)) as db:
        identity = json.loads(
            db.execute(
                "SELECT cache_object FROM retrieval_cache_generations"
            ).fetchone()[0]
        )
    identity[field] = "1"
    change(
        h,
        "UPDATE retrieval_cache_generations SET cache_object=?",
        (json.dumps(identity),),
    )
    with pytest.raises(Refusal):
        observe(h)


@pytest.mark.parametrize(
    "kind",
    [
        "file-replaced",
        "folder-replaced",
        "symlink",
        "hardlink",
        "oversized",
        "mode",
        "database-mode",
        "parent-mode",
        "database-symlink",
    ],
)
def test_actual_files_are_required_and_never_adopted(tmp_path: Path, kind: str) -> None:
    h = Fixture(tmp_path)
    if kind == "file-replaced":
        h.payload.rename(h.payload.with_name("old"))
        h.payload.touch(mode=0o600)
    elif kind == "folder-replaced":
        h.folder.rename(h.folder.with_name("old"))
        h.folder.mkdir(mode=0o700)
        h.payload.touch(mode=0o600)
    elif kind == "symlink":
        h.payload.rename(h.payload.with_name("old"))
        h.payload.symlink_to("old")
    elif kind == "hardlink":
        os.link(h.payload, h.payload.with_name("alias"))
    elif kind == "oversized":
        h.payload.write_bytes(b"x" * (h.binding.expected_bytes + 1))
    elif kind == "mode":
        h.payload.chmod(0o644)
    elif kind == "database-mode":
        h.app_database.chmod(0o644)
    elif kind == "parent-mode":
        h.app_database.parent.chmod(0o755)
    else:
        h.app_database.rename(h.app_database.with_name("old.db"))
        h.app_database.symlink_to("old.db")
    with pytest.raises(Refusal):
        observe(h)


def test_live_wal_unpin_between_descriptor_observations_is_not_hidden_by_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    original = pins.descriptor_birth_ns
    called = False
    with closing(sqlite3.connect(h.app_database)) as writer:
        assert writer.execute("PRAGMA journal_mode").fetchone() == ("wal",)

        def birth(fd: int) -> int:
            nonlocal called
            if not called:
                called = True
                writer.execute("DELETE FROM retrieval_cache_writers")
                writer.commit()
            return original(fd)

        monkeypatch.setattr(pins, "descriptor_birth_ns", birth)
        with pytest.raises(Refusal, match="source_pin_writer_unavailable"):
            observe(h)
    assert called


def test_native_authority_rechecks_pin_after_actual_private_login(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    original = h.native._execute
    changed = False

    def exchange(args: list[str], data: bytes, limit: int) -> bytes:
        nonlocal changed
        result = original(args, data, limit)
        if not changed and b"/auth/login" in data:
            changed = True
            change(h, "DELETE FROM retrieval_cache_writers")
        return result

    # Substitute only the raw HTTP executor; admission, native authority and journals remain real.
    h.native._execute = exchange
    with pytest.raises(Refusal):
        h.native.apply(str(uuid4()), h.binding, h.destination, "start")
    assert changed
    assert "control/start" not in h.calls


def test_deadline_and_foreign_generation_refuse(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    clock = iter([0.0, 3.0])
    inspector = SourcePinInspector(
        h.root, h.app_database, now=lambda: h.now, monotonic=lambda: next(clock, 3.0)
    )
    with pytest.raises(Refusal, match="source_pin_deadline"):
        inspector.observe_locked(h.binding, h.destination)
    changed = replace(h.destination, generation_id=str(uuid4()))
    with pytest.raises(Refusal):
        h.source.observe_locked(h.binding, changed)


def test_socket_requires_concrete_source_inspection_even_with_a_supplied_authority(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    controller = NativeTransferController(
        h.root,
        lambda _binding, _destination: NativeControlAuthority(h.authority, True, 1000),
        lambda: "synthetic-password",
        lambda *_args: False,
    )
    credential = NativeSocketCredential("native-test", bytes(32), h.now + 1000)
    lifecycle = WriterLifecycle(h.root, lambda _client: False)
    with pytest.raises(Refusal, match="native_controller_unqualified"):
        NativeControlService(
            controller,
            credential,
            lifecycle,
            now=lambda: h.now,
        )


def test_descriptor_birthtime_matches_reopened_inode_without_ctime_fallback(
    tmp_path: Path,
) -> None:
    file = tmp_path / "payload"
    file.touch(mode=0o600)
    with file.open("rb") as first, file.open("rb") as second:
        assert (
            descriptor_birth_ns(first.fileno())
            == descriptor_birth_ns(second.fileno())
            > 0
        )
    assert ctypes.sizeof(pins._Statx) == 256
    assert pins._Statx.birth.offset == 80


def test_missing_kernel_birthtime_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Unsupported:
        pass

    monkeypatch.setattr(ctypes, "CDLL", lambda *_args, **_kwargs: Unsupported())
    file = tmp_path / "payload"
    file.touch(mode=0o600)
    with file.open("rb") as stream:
        descriptor = stream.fileno()
        with pytest.raises(Refusal, match="source_pin_statx_unavailable"):
            descriptor_birth_ns(descriptor)


@pytest.mark.parametrize(
    "kind", ["many-pins", "large-field", "wrong-birth", "database-replaced"]
)
def test_bounds_and_actual_database_identity_refuse(tmp_path: Path, kind: str) -> None:
    h = Fixture(tmp_path)
    if kind == "many-pins":
        with closing(sqlite3.connect(h.app_database)) as db:
            db.executemany(
                "INSERT INTO retrieval_cache_pins(token,generation_id) VALUES (?,?)",
                [(str(uuid4()), h.destination.generation_id) for _ in range(129)],
            )
            db.commit()
    elif kind == "large-field":
        change(
            h,
            "UPDATE retrieval_cache_generations SET cache_object=?",
            ("x" * (128 * 1024),),
        )
    elif kind == "wrong-birth":
        with closing(sqlite3.connect(h.app_database)) as db:
            identity = json.loads(
                db.execute(
                    "SELECT cache_object FROM retrieval_cache_generations"
                ).fetchone()[0]
            )
        identity["birthtimeNs"] = str(int(identity["birthtimeNs"]) + 1)
        change(
            h,
            "UPDATE retrieval_cache_generations SET cache_object=?",
            (json.dumps(identity),),
        )
    else:
        h.app_database.rename(h.app_database.with_name("old.db"))
        h.app_database.touch(mode=0o600)
    with pytest.raises(Refusal):
        observe(h)


@pytest.mark.parametrize("kind", ["pin-replaced", "folder-replaced", "root-replaced"])
def test_concurrent_object_or_barrier_replacement_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    h = Fixture(tmp_path)
    original = pins.descriptor_birth_ns
    called = False

    def birth(fd: int) -> int:
        nonlocal called
        value = original(fd)
        if not called:
            called = True
            if kind == "pin-replaced":
                change(h, "UPDATE retrieval_cache_writers SET token=?", (str(uuid4()),))
            elif kind == "folder-replaced":
                h.folder.rename(h.folder.with_name("old"))
                h.folder.mkdir(mode=0o700)
                h.payload.touch(mode=0o600)
            else:
                h.root.rename(h.root.with_name("old-root"))
                h.root.mkdir(mode=0o700)
        return value

    monkeypatch.setattr(pins, "descriptor_birth_ns", birth)
    with pytest.raises(Refusal):
        observe(h)
    assert called


def test_writer_barrier_survives_operation_pin_release(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    original = observe(h)
    change(h, "DELETE FROM retrieval_cache_pins")
    retained = observe(h)
    assert retained.pins == ()
    assert retained.writer_token == original.writer_token
    assert h.payload.read_bytes() == b""


def test_ordinary_reader_churn_does_not_withdraw_stable_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    original = pins.descriptor_birth_ns
    called = False

    def birth(fd: int) -> int:
        nonlocal called
        if not called:
            called = True
            change(h, "DELETE FROM retrieval_cache_pins")
        return original(fd)

    monkeypatch.setattr(pins, "descriptor_birth_ns", birth)
    retained = observe(h)
    assert called
    assert retained.pins == ()
    assert len(retained.writer_token) == 36
