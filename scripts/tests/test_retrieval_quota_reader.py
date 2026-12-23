"""Exercise the fixed quota helper transport against actual writer/view observers and synthetic IO."""

from __future__ import annotations

import json
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import local_retrieval as runtime
import pytest
from retrieval_config import Refusal
from test_retrieval_writable_runtime import Fixture, Kernel


def test_fresh_request_binding_and_inspection_only_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    wire = Kernel(h, monkeypatch)
    seen: list[dict[str, object]] = []

    def exchange(args: list[str], data: bytes, limit: int) -> bytes:
        seen.append(json.loads(data))
        return wire.exchange(args, data, limit)

    monkeypatch.setattr(h.reader._quota_reader, "_execute", exchange)
    with runtime.locked(h.root):
        first = h.reader._quota_reader.read_locked(h.binding, 101)
        second = h.reader._quota_reader.read_locked(h.binding, 101)
    assert first == second
    assert first.inspection_only is True
    assert first.hard_bytes == 4096
    assert seen[0]["requestId"] != seen[1]["requestId"]
    assert all(item["projectId"] == 101 and item["uid"] == 1000 for item in seen)
    assert h.count("stop") == 0


@pytest.mark.parametrize("case", ["expired-before-exec", "remaining", "late-reply"])
def test_quota_helper_shares_deadline_with_view_inspection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    from retrieval_quota_reader import ClientQuotaReader

    h = Fixture(tmp_path)
    wire = Kernel(h, monkeypatch)
    elapsed = 10.0
    lifetimes: list[int] = []

    def inspect(_count: int) -> None:
        nonlocal elapsed
        elapsed = max(elapsed, 11.0 if case == "expired-before-exec" else 10.75)

    def exchange(args: list[str], data: bytes, limit: int) -> bytes:
        nonlocal elapsed
        request = json.loads(data)
        lifetimes.append(request["validUntilMs"] - request["issuedAtMs"])
        if case == "late-reply":
            elapsed = 11.01
        return wire.exchange(args, data, limit)

    h.view.on_inspect = inspect
    reader = ClientQuotaReader(
        h.root,
        h.service,
        h.writable,
        h.profile,
        execute=exchange,
        now=lambda: h.now,
        monotonic=lambda: elapsed,
    )
    with runtime.locked(h.root):
        if case == "remaining":
            assert reader.read_locked(h.binding, 101, deadline=11.0).hard_bytes == 4096
        else:
            with pytest.raises(Refusal):
                reader.read_locked(h.binding, 101, deadline=11.0)
    assert lifetimes == ([] if case == "expired-before-exec" else [250])


def test_production_exchange_is_stopped_at_the_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import retrieval_quota_reader

    h = Fixture(tmp_path)
    wire = Kernel(h, monkeypatch)
    timeouts: list[float] = []

    def bounded(
        args: list[str], data: bytes, limit: int, *, seconds: float = 12
    ) -> bytes:
        timeouts.append(seconds)
        return wire.exchange(args, data, limit)

    monkeypatch.setattr(retrieval_quota_reader, "bounded_exchange", bounded)
    reader = retrieval_quota_reader.ClientQuotaReader(
        h.root,
        h.service,
        h.writable,
        h.profile,
        execute=bounded,
        now=lambda: h.now,
        monotonic=lambda: 10.0,
    )
    with runtime.locked(h.root):
        reading = reader.read_locked(h.binding, 101, deadline=11.5)
    assert reading.hard_bytes == 4096
    assert timeouts == [1.5]


@pytest.mark.parametrize("change", ["device", "inode", "stale"])
def test_enforcement_view_must_still_match_before_quota_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    h = Fixture(tmp_path)
    wire = Kernel(h, monkeypatch)
    with runtime.locked(h.root):
        view = h.writable.observe_locked(h.binding)
        expected = {
            "device": replace(view, device=view.device + 1),
            "inode": replace(view, inode=view.inode + 1),
            "stale": replace(view, observed_at_ms=h.now - 5001),
        }[change]
        with pytest.raises(
            Refusal,
            match="^(quota_reader_identity_changed|registration_authority_stale)$",
        ):
            h.reader._quota_reader.read_locked(h.binding, 101, expected_view=expected)
    assert wire.reads == 0


@pytest.mark.parametrize(
    "kind",
    [
        "nonce",
        "project",
        "device",
        "extra",
        "numeric-bool",
        "quantity",
        "overflow",
        "inspection",
        "budget",
        "pid",
        "expiry",
    ],
)
def test_unknown_malformed_or_changed_receipts_are_never_adopted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    h = Fixture(tmp_path)
    wire = Kernel(h, monkeypatch)

    def exchange(args: list[str], data: bytes, limit: int) -> bytes:
        packet = json.loads(wire.exchange(args, data, limit))
        if kind == "nonce":
            packet["request"]["requestId"] = "11111111-1111-4111-8111-111111111111"
        elif kind == "numeric-bool":
            packet["request"]["version"] = True
        elif kind == "project":
            packet["reading"]["projectId"] = 102
        elif kind == "device":
            packet["reading"]["device"] = "1"
        elif kind == "extra":
            packet["reading"]["physicalQuotaQualified"] = True
        elif kind == "quantity":
            packet["reading"]["usedBytes"] = 0
        elif kind == "overflow":
            packet["reading"]["usedBytes"] = str(2**63)
        elif kind == "inspection":
            packet["inspectionOnly"] = False
        elif kind == "budget":
            return b"x" * 4097
        elif kind == "expiry":
            h.now += 5000
        else:
            path = h.view.proc / "101/stat"
            path.write_text(path.read_text().removesuffix("42") + "43")
        return json.dumps(packet, sort_keys=True, separators=(",", ":")).encode("ascii")

    monkeypatch.setattr(h.reader._quota_reader, "_execute", exchange)
    with runtime.locked(h.root), pytest.raises(Refusal):
        h.reader._quota_reader.read_locked(h.binding, 101)
    assert wire.reads == 1
    assert h.count("stop") == 0


def test_readonly_quota_helper_observes_before_any_promotion(tmp_path: Path) -> None:
    from retrieval_quota_reader import ClientQuotaReader
    from retrieval_view import GuardedClientProfile
    from test_retrieval_launch import Fixture as ReadonlyFixture

    h = ReadonlyFixture(tmp_path, guarded=True)
    h.launch()
    calls: list[dict[str, object]] = []

    def exchange(args: list[str], data: bytes, limit: int) -> bytes:
        assert args == [
            "docker",
            "exec",
            "--privileged",
            "--user",
            "0:0",
            "-i",
            h.client,
            "/usr/local/bin/client-quota-readonly",
        ]
        assert limit == 4096
        request = json.loads(data)
        calls.append(request)
        return json.dumps(
            {
                "inspectionOnly": True,
                "request": request,
                "reading": {
                    "device": request["device"],
                    "projectId": 42,
                    "inspectionOnly": True,
                    "hardBytes": "16777216",
                    "softBytes": "0",
                    "usedBytes": "16384",
                    "hardInodes": "128",
                    "softInodes": "0",
                    "usedInodes": "4",
                },
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("ascii")

    reader = ClientQuotaReader(
        h.root,
        h.service,
        h.view.inspector,
        GuardedClientProfile(h.anchor.client_image, "2" * 64),
        readonly=True,
        execute=exchange,
        now=lambda: h.now,
    )
    with runtime.locked(h.root):
        observed = reader.read_locked(h.view.binding, 42)
    assert observed.hard_bytes == 16777216
    assert observed.inspection_only is True
    assert len(calls) == 1
    assert h.count("stop") == 0
    mount = h.view.proc / "101/mountinfo"
    mount.write_text(mount.read_text().replace(" ro,", " rw,"))
    with runtime.locked(h.root), pytest.raises(Refusal):
        reader.read_locked(h.view.binding, 42)
    assert len(calls) == 1
    profile = GuardedClientProfile(h.anchor.client_image, "2" * 64)
    with pytest.raises(Refusal, match="quota_reader_scope_invalid"):
        ClientQuotaReader(
            h.root,
            h.service,
            h.view.inspector,
            profile,
        )


@pytest.mark.parametrize(
    "kind", ["ok", "quota-drift", "unlimited", "barrier", "pin", "epoch", "budget"]
)
def test_concrete_preparation_reads_kernel_limits_before_promotion(
    tmp_path: Path, kind: str
) -> None:
    import os
    import sqlite3
    from uuid import uuid4

    from retrieval_readonly_runtime import ReadonlyRuntimeInspector
    from retrieval_relocation import RelocationDestination
    from retrieval_runtime import ReadonlyPreparationInspector
    from retrieval_view import GuardedClientProfile
    from source_pin_fixture import source_pin_fixture
    from test_retrieval_launch import Fixture as ReadonlyFixture

    h = ReadonlyFixture(tmp_path, guarded=True)
    h.launch()
    folder = h.root / "transfer/downloads" / str(uuid4())
    folder.mkdir(mode=0o700)
    payload = folder / "payload"
    payload.touch(mode=0o600)
    destination = RelocationDestination(
        folder.name, payload.stat().st_dev, payload.stat().st_ino, folder.stat().st_ino
    )
    source, database = source_pin_fixture(
        h.root, h.view.binding, destination, lambda: h.now
    )
    profile = GuardedClientProfile(h.anchor.client_image, "2" * 64)
    readonly = ReadonlyRuntimeInspector(
        h.service,
        h.view.inspector,
        h.view.binding,
        profile,
        h.net.expected,
        execute=h.net.exchange,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
    )
    reads = 0

    def exchange(_args: list[str], data: bytes, _limit: int) -> bytes:
        nonlocal reads
        reads += 1
        request = json.loads(data)
        hard = "0" if kind == "unlimited" else "16777216"
        if kind == "quota-drift" and reads > 1:
            hard = "8388608"
        if kind in ("barrier", "pin", "epoch") and reads == 1:
            with closing(sqlite3.connect(database)) as db, db:
                if kind == "barrier":
                    db.execute("DELETE FROM retrieval_cache_writers")
                elif kind == "pin":
                    db.execute("DELETE FROM retrieval_cache_pins")
                else:
                    db.execute(
                        "UPDATE retrieval_cache_runtime SET epoch=?", (str(uuid4()),)
                    )
        if kind == "budget":
            h.elapsed = 5.0
        return json.dumps(
            {
                "inspectionOnly": True,
                "request": request,
                "reading": {
                    "device": request["device"],
                    "projectId": 42,
                    "inspectionOnly": True,
                    "hardBytes": hard,
                    "softBytes": "0",
                    "usedBytes": "16384",
                    "hardInodes": "128",
                    "softInodes": "0",
                    "usedInodes": "4",
                },
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("ascii")

    reader = ReadonlyPreparationInspector(
        readonly,
        source,
        42,
        owner_limit_bytes=1024**3,
        minimum_inodes=10,
        execute=exchange,
        filesystem=lambda _path: os.statvfs_result(
            (4096, 4096, 1000000, 900000, 900000, 100000, 90000, 90000, 0, 255)
        ),
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
    )
    with runtime.locked(h.root):
        if kind == "ok":
            observed = reader.observe_locked(h.view.binding, destination)
            assert observed.quota.hard_bytes == 16777216
            assert observed.inspection_only is True
            assert reads == 2
            assert observed.runtime.writer.anchor == h.anchor
        else:
            with pytest.raises(Refusal):
                reader.observe_locked(h.view.binding, destination)
    assert h.count("stop") == 0
