"""Compose actual guarded launch, promotion, source, network and quota readers on synthetic OS edges."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import cache_quota_inspection as quota
import local_retrieval as runtime
import pytest
from retrieval_config import Refusal
from retrieval_control import NativeControlAuthority, NativeTransferController
from retrieval_dispatch import DispatchBinding, operator_database
from retrieval_network import WritableNetworkObservation
from retrieval_promotion import MountPromotionController, PromotionAuthority
from retrieval_registration import RegistrationAuthority, StoppedRegistrationController
from retrieval_relocation import RelocationDestination
from retrieval_runtime import WritableRuntimeInspector
from retrieval_view import GuardedClientProfile
from source_pin_fixture import source_pin_fixture
from test_retrieval_launch import Fixture as LaunchFixture
from test_retrieval_view import writable_inspector


def volume_seen_from(root: Path, path: Path) -> os.statvfs_result:
    """Answer like ext4: inside the project, the size of the volume is the project limit."""
    blocks, free = (1_000_000, 900_000) if path == root.parent else (4096, 4092)
    return os.statvfs_result(
        (4096, 4096, blocks, free, free, 100_000, 90_000, 90_000, 0, 255)
    )


class Fixture(LaunchFixture):
    """All domain readers/controllers/journals remain real; only kernel/process/HTTP facts are supplied."""

    def __init__(self, base: Path, *, promoted: bool = True) -> None:
        super().__init__(base, guarded=True)
        self.launch()
        self.hashes = [hashlib.sha1(b"film").hexdigest()]
        layout = hashlib.sha256(
            json.dumps([4, 4, self.hashes], separators=(",", ":")).encode()
        ).hexdigest()
        self.binding = replace(self.view.binding, layout_fingerprint=layout)
        self.view.binding = self.net.binding = self.binding
        self.net.profile = replace(self.net.profile, binding=self.binding)
        self.profile = GuardedClientProfile(self.anchor.client_image, "2" * 64)
        self.writable = writable_inspector(self.view, self.profile)
        self.folder = self.root / "transfer/downloads" / str(uuid4())
        self.folder.mkdir(mode=0o700)
        self.payload = self.folder / "payload"
        self.payload.touch(mode=0o600)
        info = self.payload.stat()
        self.destination = RelocationDestination(
            self.folder.name, info.st_dev, info.st_ino, self.folder.stat().st_ino
        )
        self.source, self.app_database = source_pin_fixture(
            self.root, self.binding, self.destination, lambda: self.now
        )
        self.http_calls: list[str] = []
        self.info = [
            {
                "hash": self.binding.reference,
                "infohash_v1": self.binding.reference,
                "infohash_v2": "",
                "has_metadata": True,
                "save_path": "/data/" + self.folder.name,
                "content_path": "/data/" + self.folder.name + "/payload",
                "tags": "pctv-attempt-" + self.binding.attempt_id,
                "auto_tmm": False,
                "force_start": False,
                "seq_dl": True,
                "state": "stoppedDL",
                "total_size": 4,
                "dl_limit": 1,
                "up_limit": 16384,
                "downloaded": 0,
                "completed": 0,
                "progress": 0,
            }
        ]
        self.properties = {
            "save_path": "/data/" + self.folder.name,
            "total_size": 4,
            "piece_size": 4,
            "dl_limit": 1,
            "up_limit": 16384,
            "total_downloaded": 0,
        }
        self.authority = RegistrationAuthority(
            self.binding, self.now, True, True, True, True, True, ()
        )
        stopped = StoppedRegistrationController(
            self.root,
            lambda _binding: self.authority,
            lambda: "synthetic-password",
            execute=self.http,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )
        with runtime.locked(self.root), operator_database(self.root) as db:
            db.execute(
                "INSERT INTO dispatches(attempt,binding,state) VALUES (?,?,'complete')",
                (self.binding.attempt_id, self.binding.encode()),
            )
            db.execute(
                "INSERT INTO relocations(attempt,binding,destination,state) VALUES (?,?,?,'complete')",
                (
                    self.binding.attempt_id,
                    self.binding.encode(),
                    self.destination.encode(),
                ),
            )
        promotion = MountPromotionController(
            self.root,
            lambda _binding, _destination: PromotionAuthority(
                self.now, self.profile, 101, self.anchor, True, True, True, True
            ),
            self.view.inspector.observe_locked,
            self.writable.observe_locked,
            stopped,
            lambda *_args: True,
            execute=self.promote,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )
        self.promotion = promotion
        if promoted:
            promotion.promote(self.binding, self.destination)
            self.authority = replace(self.authority, payload_writes_blocked=False)
        self.reader = self.fresh_reader()
        self.controller = NativeTransferController(
            self.root,
            lambda _binding, _destination: NativeControlAuthority(
                self.authority, True, 1000
            ),
            lambda: "synthetic-password",
            lambda *_args: True,
            source=self.source,
            runtime_inspector=self.reader,
            execute=self.http,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )

    def fresh_reader(self) -> WritableRuntimeInspector:
        return WritableRuntimeInspector(
            self.root,
            self.service,
            self.source,
            self.writable,
            self.profile,
            self.net.expected,
            owner_limit_bytes=quota.GIB,
            minimum_inodes=10,
            execute=self.net.exchange,
            filesystem=lambda path: volume_seen_from(self.root, path),
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )

    def promote(self, args: list[str], data: bytes, limit: int) -> bytes:
        assert args == [
            "docker",
            "exec",
            "--privileged",
            "--user",
            "0:0",
            "-i",
            self.client,
            "/usr/local/bin/client-view-promote",
        ]
        assert limit == 4096
        # Sole synthetic kernel transition at the fixed helper boundary.
        mount = self.view.proc / "101/mountinfo"
        mount.write_text(
            self.view.root_mount + self.view.data_mount.replace(" ro,", " rw,")
        )
        value = json.loads(data)
        value["writable"] = True
        return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode(
            "ascii"
        )

    def http(self, _args: list[str], data: bytes, _limit: int) -> bytes:
        config = data.decode()
        if "/auth/login" in config:
            self.http_calls.append("login")
            return b"HTTP/1.1 200 OK\r\nSet-Cookie: SID=synthetic-cookie; HttpOnly\r\n\r\nOk."
        operation = config.split("/api/v2/", 1)[1].split('"', 1)[0].split("?", 1)[0]
        self.http_calls.append(operation)
        responses: dict[str, object] = {
            "app/preferences": {
                "dht": False,
                "pex": False,
                "lsd": False,
                "upnp": False,
                "bypass_local_auth": False,
                "current_network_interface": "tun0",
            },
            "torrents/info": self.info,
            "torrents/properties": self.properties,
            "torrents/files": [{"index": 0, "name": "payload", "size": 4}],
            "torrents/pieceHashes": self.hashes,
            "torrents/pieceStates": [0],
        }
        return b"HTTP/1.1 200 OK\r\n\r\n" + json.dumps(responses[operation]).encode()


class Kernel:
    """Synthetic fixed-helper foreground output; actual Python identity and limit checks remain real."""

    def __init__(self, h: Fixture, monkeypatch: pytest.MonkeyPatch) -> None:
        self.h, self.reads, self.project, self.hard, self.used = h, 0, 101, 4, 0
        self.after_read: Callable[[int], None] = lambda _count: None
        monkeypatch.setattr(h.reader._quota_reader, "_execute", self.exchange)

    def exchange(self, args: list[str], data: bytes, limit: int) -> bytes:
        assert args == [
            "docker",
            "exec",
            "--privileged",
            "--user",
            "0:0",
            "-i",
            self.h.client,
            "/usr/local/bin/client-quota-read",
        ]
        assert limit == 4096
        request = json.loads(data)
        self.reads += 1
        value = {
            "inspectionOnly": True,
            "request": request,
            "reading": {
                "device": request["device"],
                "projectId": self.project,
                "inspectionOnly": True,
                "hardBytes": str(self.hard * 1024),
                "softBytes": str(self.hard * 1024),
                "hardInodes": "100",
                "softInodes": "100",
                "usedBytes": str(self.used),
                "usedInodes": "2",
            },
        }
        self.after_read(self.reads)
        return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def test_exact_live_writer_network_source_and_finite_quota_are_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    kernel = Kernel(h, monkeypatch)
    with runtime.locked(h.root):
        observed = h.reader.observe_locked(h.binding, h.destination)
    assert observed.writer.anchor == h.anchor
    assert (observed.writer.pid, observed.writer.start_ticks) == (101, 42)
    assert observed.network.view.guard_profile_fingerprint == h.profile.fingerprint()
    assert observed.source.writer_token
    assert observed.source.reserved_bytes == 4
    assert observed.quota.hard_bytes == 4096
    assert observed.quota.inspection_only is True
    assert observed.inspection_only is True
    assert observed.observed_at_ms == h.now
    assert kernel.reads == 2
    before = len(h.http_calls)
    packet = json.loads(h.controller.observe(h.binding, h.destination))
    assert packet["authority"]["vpnReady"] is True
    assert len(h.http_calls) > before
    assert kernel.reads > 2
    assert h.count("start") == 1
    assert h.count("stop") == 0


@pytest.mark.parametrize(
    "kind",
    [
        "project",
        "quota-unlimited",
        "quota-exceeded",
        "writer-state",
        "writer-pid",
        "network",
        "guard",
        "promotion",
        "origin",
        "reservation",
        "barrier",
    ],
)
def test_native_controller_refuses_measurement_loss_before_private_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    h = Fixture(tmp_path)
    kernel = Kernel(h, monkeypatch)
    if kind == "project":
        kernel.project = 102
    elif kind == "quota-unlimited":
        kernel.hard = 0
    elif kind == "quota-exceeded":
        kernel.used = 4097
    elif kind == "writer-state":
        with closing(sqlite3.connect(h.database)) as db:
            db.execute("UPDATE writer_fences SET state='fencing'")
            db.commit()
    elif kind == "writer-pid":
        path = h.view.proc / "101/stat"
        path.write_text(path.read_text().removesuffix("42") + "43")
    elif kind == "network":
        h.net.frames[2] = h.net.peer_key + "\t10.0.0.0/8"
    elif kind == "guard":
        path = h.view.proc / "101/status"
        path.write_text(
            path.read_text().replace("Seccomp_filters:\t2", "Seccomp_filters:\t1")
        )
    elif kind in ("promotion", "origin"):
        with closing(sqlite3.connect(h.database)) as db:
            if kind == "promotion":
                db.execute("UPDATE promotions SET state='started'")
            else:
                db.execute("UPDATE promotions SET origin='{}'")
            db.commit()
    else:
        with closing(sqlite3.connect(h.app_database)) as db:
            if kind == "reservation":
                db.execute("UPDATE retrieval_cache_generations SET reserved_bytes=8192")
            else:
                db.execute("DELETE FROM retrieval_cache_writers")
            db.commit()
    before = list(h.http_calls)
    with pytest.raises(Refusal):
        h.controller.observe(h.binding, h.destination)
    assert h.http_calls == before
    assert h.count("stop") == 0


@pytest.mark.parametrize("kind", ["quota-limits", "barrier", "process", "deadline"])
def test_bracketed_inspection_refuses_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    h = Fixture(tmp_path)
    kernel = Kernel(h, monkeypatch)

    def changed(count: int) -> None:
        if count != 1:
            return
        if kind == "quota-limits":
            kernel.hard = 8
        elif kind == "process":
            path = h.view.proc / "101/stat"
            path.write_text(path.read_text().removesuffix("42") + "43")
        elif kind == "deadline":
            h.elapsed = 5.0
        else:
            with closing(sqlite3.connect(h.app_database)) as db:
                db.execute(
                    "UPDATE retrieval_cache_writers SET token=?", (str(uuid4()),)
                )
                db.commit()

    kernel.after_read = changed
    with runtime.locked(h.root), pytest.raises(Refusal):
        h.reader.observe_locked(h.binding, h.destination)


def test_gateway_restarted_after_the_network_check_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    Kernel(h, monkeypatch)
    observe = h.reader._network.observe_locked

    def restarted(binding: DispatchBinding) -> WritableNetworkObservation:
        evidence = observe(binding)
        path = h.view.proc / "201/stat"
        path.write_text(path.read_text().removesuffix("42") + "43")
        return evidence

    monkeypatch.setattr(h.reader._network, "observe_locked", restarted)
    with (
        runtime.locked(h.root),
        pytest.raises(Refusal, match="^quota_reader_identity_changed$"),
    ):
        h.reader.observe_locked(h.binding, h.destination)


def test_raw_quota_permission_failure_cannot_become_physical_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    kernel = Kernel(h, monkeypatch)

    def denied(_args: list[str], _data: bytes, _limit: int) -> bytes:
        raise PermissionError("synthetic kernel denial")

    monkeypatch.setattr(h.reader._quota_reader, "_execute", denied)
    with (
        runtime.locked(h.root),
        pytest.raises(Refusal, match="quota_reader_unavailable"),
    ):
        h.reader.observe_locked(h.binding, h.destination)
    assert kernel.reads == 0


@pytest.mark.parametrize(
    "kind", ["view-root", "source-instance", "owner-limit", "inode-limit"]
)
def test_concrete_scope_and_limits_are_required(tmp_path: Path, kind: str) -> None:
    h = Fixture(tmp_path)
    if kind == "source-instance":
        from retrieval_source_pin import SourcePinInspector

        foreign = SourcePinInspector(h.root, h.app_database, now=lambda: h.now)
        with pytest.raises(Refusal, match="control_runtime_scope_invalid"):
            NativeTransferController(
                h.root,
                lambda *_args: NativeControlAuthority(h.authority, True, 1000),
                lambda: "synthetic-password",
                lambda *_args: True,
                source=foreign,
                runtime_inspector=h.reader,
            )
        return
    if kind == "view-root":
        h.view.root = h.root.parent / "foreign"
        h.writable = writable_inspector(h.view, h.profile)
    with pytest.raises(Refusal, match="runtime_inspector_unqualified"):
        WritableRuntimeInspector(
            h.root,
            h.service,
            h.source,
            h.writable,
            h.profile,
            h.net.expected,
            owner_limit_bytes=(101 * quota.GIB if kind == "owner-limit" else quota.GIB),
            minimum_inodes=(0 if kind == "inode-limit" else 10),
        )


def test_volume_reserve_cannot_be_overridden_by_a_finite_project_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    Kernel(h, monkeypatch)
    h.reader._filesystem = lambda _path: os.statvfs_result(
        (4096, 4096, 1000, 1000, 1000, 1000, 1000, 1000, 0, 255)
    )
    before = list(h.http_calls)
    with pytest.raises(Refusal, match="runtime_quota_unavailable"):
        h.controller.observe(h.binding, h.destination)
    assert h.http_calls == before
