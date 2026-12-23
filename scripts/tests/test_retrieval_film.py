"""Exercise film creation through the signed service, real journals and a real folder.

Only the kernel, Docker and independent qualification facts are synthetic.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import cast
from uuid import uuid4

import local_retrieval as runtime
import pytest
from retrieval_authority import create_native_control_service
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding, operator_database
from retrieval_film import FilmAuthority, FilmFileController
from retrieval_native_socket import NativeSocketCredential
from test_retrieval_authority import AuthorityFixture
from test_retrieval_native_socket import decode, encode, mac


class FilmFixture(AuthorityFixture):
    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(base, monkeypatch)
        shutil.rmtree(self.folder)
        with runtime.locked(self.root), operator_database(self.root) as db:
            db.execute("DELETE FROM relocations")
        self.generation = str(uuid4())
        self.grants: list[dict[str, object]] = []
        self.alter: Callable[[dict[str, object]], object] = lambda receipt: receipt
        self.during: Callable[[], None] = lambda: None
        self.film_service = create_native_control_service(
            self.provider,
            NativeSocketCredential("film-test", bytes(range(32)), self.now + 60000),
            execute=self.http,
            film_execute=self.helper,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
            sleep=self.sleep,
        )

    @property
    def film(self) -> Path:
        return self.root / "transfer/downloads" / self.generation / "payload"

    def helper(self, args: list[str], data: bytes, limit: int) -> bytes:
        assert args == [
            *["docker", "exec", "--privileged", "--user", "0:0", "-i"],
            *[self.client, "/usr/local/bin/client-film-create"],
        ]
        assert limit == 4096
        value = json.loads(data)
        self.grants.append(value)
        folder = self.root / "transfer/downloads" / value["generationId"]
        folder.mkdir(mode=0o700, exist_ok=True)
        payload = folder / "payload"
        payload.touch(mode=0o600)
        self.during()
        receipt: dict[str, object] = {
            "directoryInode": str(folder.stat().st_ino),
            "inode": str(payload.stat().st_ino),
            "request": value,
        }
        return json.dumps(
            self.alter(receipt), sort_keys=True, separators=(",", ":")
        ).encode("ascii")

    def request(self) -> dict[str, object]:
        b = self.binding
        return {
            "binding": {
                "attemptId": b.attempt_id,
                "backend": "qbittorrent",
                "expectedBytes": b.expected_bytes,
                "generationId": self.generation,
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
            "issuedAtMs": self.now,
            "operation": "create_payload",
            "rate": None,
            "requestId": str(uuid4()),
            "validUntilMs": self.now + 5000,
            "version": 8,
        }

    def send(self, value: dict[str, object] | None = None) -> dict[str, object]:
        value = value or self.request()
        raw = encode(value)
        result = decode(
            self.film_service.exchange(raw, mac(raw)), str(value["requestId"]), 8
        )
        assert result["kind"] in ("payload", "unavailable")
        return result

    def rows(self) -> list[tuple[object, ...]]:
        with (
            runtime.locked(self.root),
            operator_database(self.root, readonly=True) as db,
        ):
            return db.execute("SELECT generation,destination FROM films").fetchall()


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FilmFixture:
    return FilmFixture(tmp_path, monkeypatch)


def test_created_film_is_measured_and_a_repeat_returns_it(h: FilmFixture) -> None:
    first = h.send()
    info = h.film.stat()
    assert first["snapshot"] == {
        "device": str(info.st_dev),
        "directoryInode": str(h.film.parent.stat().st_ino),
        "generationId": h.generation,
        "inode": str(info.st_ino),
        "observedAtMs": h.now,
    }
    grant = h.grants[0]["grant"]
    assert isinstance(grant, dict)
    assert (grant["projectId"], grant["uid"]) == (101, 1000)
    assert h.send()["snapshot"] == first["snapshot"]
    assert len(h.rows()) == 1
    assert h.count("stop") == 0


def test_lost_receipt_is_recovered_by_the_same_generation(h: FilmFixture) -> None:
    def lost() -> None:
        raise Refusal("client_io_deadline")

    h.during = lost
    assert h.send()["kind"] == "unavailable"
    assert h.rows() == [(h.generation, None)]
    inode = h.film.stat().st_ino
    h.during = lambda: None
    snapshot = h.send()["snapshot"]
    assert isinstance(snapshot, dict)
    assert snapshot["inode"] == str(inode)
    # An uncertain creation never withdraws the client.
    assert h.count("stop") == 0


def test_another_generation_for_the_attempt_is_refused(h: FilmFixture) -> None:
    assert h.send()["kind"] == "payload"
    h.generation = str(uuid4())
    assert h.send()["kind"] == "unavailable"
    assert len(h.grants) == 1
    assert not h.film.parent.exists()


def test_a_generation_used_by_another_attempt_is_refused(h: FilmFixture) -> None:
    with runtime.locked(h.root), operator_database(h.root) as db:
        db.execute(
            "INSERT INTO films(attempt,binding,generation) VALUES (?,'{}',?)",
            (str(uuid4()), h.generation),
        )
    assert h.send()["kind"] == "unavailable"
    assert h.grants == []


@pytest.mark.parametrize("kind", ["replaced", "content", "extra", "mode"])
def test_changed_film_is_never_adopted(h: FilmFixture, kind: str) -> None:
    assert h.send()["kind"] == "payload"
    if kind == "replaced":
        h.film.rename(h.root / "kept")
        h.film.touch(mode=0o600)
    elif kind == "content":
        h.film.write_bytes(b"film")
    elif kind == "extra":
        (h.film.parent / "other").touch(mode=0o600)
    else:
        h.film.chmod(0o640)
    assert h.send()["kind"] == "unavailable"


@pytest.mark.parametrize(
    "alter",
    [
        lambda r: {**r, "inode": "1"},
        lambda r: {**r, "directoryInode": "1"},
        lambda r: {**r, "inode": 5},
        lambda r: {**r, "inode": "0"},
        lambda r: {**r, "inode": str(2**64)},
        lambda r: {**r, "extra": True},
        lambda r: {**r, "request": {**r["request"], "generationId": str(uuid4())}},
        lambda r: [],
        lambda r: "x" * 5000,
    ],
)
def test_invalid_receipts_leave_only_the_intent(
    h: FilmFixture, alter: Callable[[dict[str, object]], object]
) -> None:
    h.alter = alter
    assert h.send()["kind"] == "unavailable"
    assert h.rows() == [(h.generation, None)]


def test_late_receipt_or_changed_view_is_refused(h: FilmFixture) -> None:
    def late() -> None:
        h.now += 5000

    h.during = late
    assert h.send()["kind"] == "unavailable"

    def promoted() -> None:
        mount = h.view.proc / "101/mountinfo"
        mount.write_text(h.view.root_mount + h.view.data_mount.replace(" ro,", " rw,"))

    h.during = promoted
    assert h.send()["kind"] == "unavailable"
    assert h.rows() == [(h.generation, None)]


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE dispatches SET state='started'",
        "INSERT INTO relocations(attempt,binding,destination,state) SELECT attempt,binding,'{}','started' FROM dispatches",
        "INSERT INTO promotions SELECT json_extract(binding,'$.client_id'),binding,'{}','[]','{}','{}','started' FROM dispatches",
        "INSERT INTO provider_retirements SELECT json_extract(binding,'$.client_id'),'{}',binding,'archiving' FROM dispatches",
    ],
)
def test_history_must_allow_a_creation(h: FilmFixture, sql: str) -> None:
    with runtime.locked(h.root), operator_database(h.root) as db:
        assert db.execute(sql).rowcount == 1
    assert h.send()["kind"] == "unavailable"
    assert h.grants == []
    assert h.rows() == []


@pytest.mark.parametrize(
    "change",
    [
        "physical_quota_qualified",
        "all_writers_guarded",
        "lifetime_qualified",
        "project",
        "writer",
        "stale",
        "deadline",
    ],
)
def test_missing_qualification_creates_nothing(h: FilmFixture, change: str) -> None:
    h.change = change
    assert h.send()["kind"] == "unavailable"
    assert h.grants == []
    assert h.rows() == []


@pytest.mark.parametrize("key", ["attemptId", "sourceId", "expectedBytes"])
def test_request_cannot_supply_another_binding(h: FilmFixture, key: str) -> None:
    value = h.request()
    binding = value["binding"]
    assert isinstance(binding, dict)
    binding[key] = {"attemptId": str(uuid4()), "sourceId": "x", "expectedBytes": 9}[key]
    assert h.send(value)["kind"] == "unavailable"
    assert h.grants == []


def test_journal_of_an_older_engine_creates_nothing(h: FilmFixture) -> None:
    with runtime.locked(h.root), operator_database(h.root) as db:
        db.execute("DROP TABLE films")
    assert h.send()["kind"] == "unavailable"
    assert h.grants == []


def test_attempt_cannot_be_its_own_generation(h: FilmFixture) -> None:
    h.generation = h.binding.attempt_id
    assert h.send()["kind"] == "unavailable"
    assert h.grants == []


@pytest.mark.parametrize(
    "change",
    [
        {"operation": "remove_payload"},
        {"operation": "read"},
        {"rate": 1},
        {"destination": {}},
        {"version": 6},
    ],
)
def test_other_requests_of_this_version_are_refused(
    h: FilmFixture, change: dict[str, object]
) -> None:
    raw = encode({**h.request(), **change})
    with pytest.raises(Refusal):
        h.film_service.exchange(raw, mac(raw))
    assert h.grants == []


def controller(
    h: FilmFixture, change: Callable[[FilmAuthority], object]
) -> FilmFileController:
    """Apply a change to the second observation only."""
    seen: list[FilmAuthority] = []

    def authority(binding: DispatchBinding) -> FilmAuthority:
        seen.append(h.provider.film(binding))
        return cast(FilmAuthority, change(seen[-1]) if len(seen) == 2 else seen[-1])

    return FilmFileController(
        h.root,
        authority,
        execute=h.helper,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
    )


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (
            lambda p: replace(
                p, view=replace(p.view, payload_mount_id=p.view.payload_mount_id + 1)
            ),
            "film_view_changed",
        ),
        (
            lambda p: replace(
                p, view=replace(p.view, client_pid=p.view.client_pid + 1)
            ),
            "film_view_changed",
        ),
        (lambda p: replace(p, project_id=p.project_id + 1), "film_view_changed"),
        (lambda p: replace(p, project_id=0), "film_authority_invalid"),
        (lambda p: None, "film_authority_invalid"),
    ],
)
def test_a_valid_but_different_second_view_is_refused(
    h: FilmFixture, change: Callable[[FilmAuthority], object], reason: str
) -> None:
    with pytest.raises(Refusal, match=reason):
        controller(h, change).create(h.request())
    assert h.rows() == [(h.generation, None)]


def test_a_slow_creation_is_refused(h: FilmFixture) -> None:
    def slow() -> None:
        h.elapsed += 25

    h.during = slow
    with pytest.raises(Refusal, match="film_deadline"):
        controller(h, lambda proof: proof).create(h.request())
    assert h.rows() == [(h.generation, None)]


def test_controller_belongs_to_its_process(
    h: FilmFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    owned = FilmFileController(h.root, h.provider.film, execute=h.helper)
    monkeypatch.setattr(owned, "_pid", 1)
    with pytest.raises(Refusal, match="film_scope_unavailable"):
        owned.create(h.request())
