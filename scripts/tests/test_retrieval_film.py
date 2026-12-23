"""Exercise film creation through the signed service, real journals and a real folder.

Only the kernel, Docker and independent qualification facts are synthetic.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import struct
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import closing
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
from retrieval_native_socket import NativeControlServer, NativeSocketCredential
from retrieval_relocation import RelocationDestination
from retrieval_source_pin import descriptor_birth_ns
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
            promotion_execute=self.mount,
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

    def mount(self, args: list[str], data: bytes, limit: int) -> bytes:
        self.promotions.append(data)
        return self.promote(args, data, limit)

    def http(self, args: list[str], data: bytes, limit: int) -> bytes:
        if b"/torrents/setLocation" not in data:
            return super().http(args, data, limit)
        self.http_calls.append("setLocation")
        self.locate(self.generation)
        return b"HTTP/1.1 200 OK\r\n\r\nOk."

    def locate(self, folder: str) -> None:
        """Where the synthetic client says that its stopped transfer is."""
        self.properties["save_path"] = self.info[0]["save_path"] = "/data/" + folder
        self.info[0]["content_path"] = "/data/" + folder + "/payload"

    def bind(self, snapshot: dict[str, object]) -> None:
        """Record the created file as the server does, before any preparation request."""
        self.destination = RelocationDestination(
            str(snapshot["generationId"]),
            int(str(snapshot["device"])),
            int(str(snapshot["inode"])),
            int(str(snapshot["directoryInode"])),
        )
        births = []
        for path in (self.film, self.film.parent):
            fd = os.open(path, os.O_RDONLY)
            births.append(str(descriptor_birth_ns(fd)))
            os.close(fd)
        identity = {
            "device": snapshot["device"],
            "inode": snapshot["inode"],
            "birthtimeNs": births[0],
            "directoryInode": snapshot["directoryInode"],
            "directoryBirthtimeNs": births[1],
        }
        with closing(sqlite3.connect(self.app_database)) as db, db:
            db.execute(
                "UPDATE retrieval_cache_generations SET cache_object=?",
                (json.dumps(identity),),
            )

    def restart(self, taken_back: bool = True) -> None:
        """A new server epoch, while the transfer of the previous one still runs."""
        epoch = str(uuid4())
        with closing(sqlite3.connect(self.app_database)) as db, db:
            target = db.execute(
                "SELECT target_id FROM preparation_attempts"
            ).fetchone()[0]
            db.execute("UPDATE retrieval_cache_runtime SET epoch=?", (epoch,))
            db.execute(
                "UPDATE retrieval_cache_generations SET reconciled_epoch=?",
                (epoch if taken_back else None,),
            )
            db.execute(
                "INSERT OR REPLACE INTO retrieval_rate_grants(generation_id,target_id,epoch,token,issued_at_ms,expires_at_ms,maximum_rate,wanted_rate,state) VALUES (?,?,?,?,?,?,1,1,'confirmed')",
                (
                    self.generation,
                    target,
                    str(uuid4()),
                    str(uuid4()),
                    self.now,
                    self.now + 30_000,
                ),
            )

    def steps(self, *operations: str) -> list[object]:
        return [self.step(operation) for operation in operations]

    def step(self, operation: str) -> str:
        value = self.request() | {
            "operation": operation,
            "version": 3,
            "destination": {
                "device": str(self.destination.device),
                "directoryInode": str(self.destination.directory_inode),
                "inode": str(self.destination.inode),
            },
        }
        raw = encode(value)
        result = decode(
            self.film_service.exchange(raw, mac(raw)), str(value["requestId"]), 3
        )
        return str(result["kind"])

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
    signature = mac(raw)
    with pytest.raises(Refusal):
        h.film_service.exchange(raw, signature)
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
    film, request = controller(h, change), h.request()
    with pytest.raises(Refusal, match=reason):
        film.create(request)
    assert h.rows() == [(h.generation, None)]


def test_a_slow_creation_is_refused(h: FilmFixture) -> None:
    def slow() -> None:
        h.elapsed += 25

    h.during = slow
    film, request = controller(h, lambda proof: proof), h.request()
    with pytest.raises(Refusal, match="film_deadline"):
        film.create(request)
    assert h.rows() == [(h.generation, None)]


def test_controller_belongs_to_its_process(
    h: FilmFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    owned = FilmFileController(h.root, h.provider.film, execute=h.helper)
    request = h.request()
    monkeypatch.setattr(owned, "_pid", 1)
    with pytest.raises(Refusal, match="film_scope_unavailable"):
        owned.create(request)


@pytest.fixture
def created(h: FilmFixture) -> FilmFixture:
    """One film created and recorded, its transfer still in the registration folder."""
    h.generation = h.destination.generation_id
    h.locate(h.binding.attempt_id)
    snapshot = h.send()["snapshot"]
    assert isinstance(snapshot, dict)
    h.bind(snapshot)
    return h


def test_each_step_of_a_created_film_can_be_asked_again(created: FilmFixture) -> None:
    h, inode = created, created.film.stat().st_ino
    # Recorded by the server: the same empty file is returned.
    assert h.send()["kind"] == "payload"
    asked = len(h.grants)
    assert h.steps("relocate", "relocate") == ["preparation"] * 2
    # Moved: the creation is over. It is refused without running the helper.
    assert h.send()["kind"] == "unavailable"
    assert h.steps("promote", "promote") == ["preparation"] * 2
    h.film.write_bytes(b"film")
    # Writable, with data: the server repeats both steps after a restart.
    assert h.steps("relocate", "promote") == ["preparation"] * 2
    assert h.send()["kind"] == "unavailable"
    assert len(h.grants) == asked
    assert h.http_calls.count("setLocation") == 1
    assert len(h.promotions) == 1
    assert (h.film.stat().st_ino, h.film.read_bytes()) == (inode, b"film")
    assert h.count("stop") == 0


@pytest.mark.parametrize("table", ["relocations", "promotions"])
@pytest.mark.parametrize("operation", ["relocate", "promote"])
def test_uncertain_step_of_a_created_film_is_never_repeated(
    created: FilmFixture, table: str, operation: str
) -> None:
    h = created
    assert h.steps("relocate", "promote") == ["preparation"] * 2
    with runtime.locked(h.root), operator_database(h.root) as db:
        db.execute(f"UPDATE {table} SET state='started'")
    assert h.step(operation) == "unavailable"
    assert h.http_calls.count("setLocation") == 1
    assert len(h.promotions) == 1
    # An uncertain preparation withdraws the client, unlike an uncertain creation.
    assert h.count("stop") == 1


def test_a_server_restart_lets_the_running_film_only_be_stopped(
    created: FilmFixture,
) -> None:
    h = created
    assert h.steps("relocate", "promote") == ["preparation"] * 2
    h.restart()
    h.info[0]["state"] = "downloading"
    assert h.film_service.supervise() is True
    for operation, kind in (("read", "snapshot"), ("start", "unavailable")):
        value = h.request() | {"operation": operation, "version": 1}
        raw = encode(value)
        result = decode(
            h.film_service.exchange(raw, mac(raw)), str(value["requestId"]), 1
        )
        assert result["kind"] == kind


@pytest.mark.parametrize("taken_back", [True, False])
def test_the_watchdog_waits_for_the_stop_only_when_the_film_is_taken_back(
    created: FilmFixture, taken_back: bool
) -> None:
    h, clock = created, [0.0]
    assert h.steps("relocate", "promote") == ["preparation"] * 2
    with tempfile.TemporaryDirectory(prefix="pctv-film-") as directory:
        endpoint = NativeControlServer(
            Path(directory) / "control.sock", h.film_service, monotonic=lambda: clock[0]
        )
        try:
            h.restart(taken_back)
            h.info[0]["state"] = "downloading"
            clock[0] = 2.0
            endpoint.service_actions()
            assert endpoint.accepting_requests is taken_back
            assert h.count("stop") == (0 if taken_back else 1)
            # The earlier grant ends at its own expiry: the running transfer is withdrawn.
            h.now += 30_000
            clock[0] = 4.0
            endpoint.service_actions()
            assert endpoint.accepting_requests is False
            assert h.count("stop") == 1
        finally:
            endpoint.server_close()


@pytest.fixture
def running(created: FilmFixture) -> FilmFixture:
    """A promoted film whose transfer runs under the grant of an earlier server epoch."""
    assert created.steps("relocate", "promote") == ["preparation"] * 2
    created.restart()
    created.info[0]["state"] = "downloading"
    assert created.film_service.supervise()
    return created


def on_ledger_read(
    h: FilmFixture, monkeypatch: pytest.MonkeyPatch, act: Callable[[int], None]
) -> list[int]:
    """Call `act` before each opening of the application database by the engine."""
    connect, reads, busy = sqlite3.connect, [0], [False]

    def opened(name: str, **options: object) -> sqlite3.Connection:
        if h.app_database.name in str(name) and not busy[0]:
            reads[0] += 1
            busy[0] = True
            try:
                act(reads[0])
            finally:
                busy[0] = False
        return connect(name, **options)  # type: ignore[call-overload,no-any-return]

    monkeypatch.setattr(sqlite3, "connect", opened)
    return reads


def test_a_restart_inside_a_check_keeps_the_client(
    running: FilmFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    h, at = running, [0]
    reads = on_ledger_read(
        h, monkeypatch, lambda read: h.restart() if read == at[0] else None
    )
    assert h.film_service.supervise()
    total, repeated = reads[0], 0
    assert total > 10
    # One look reads the ledger about 200 times: a step of 17 spreads the moments over the
    # whole look without falling at the same point of its repeated reads.
    for at[0] in range(1, total + 1, 17):
        reads[0] = 0
        assert h.film_service.supervise(), at[0]
        repeated += reads[0] > total
    # Without the second look, these restarts would have stopped the client for good.
    assert repeated > 0
    assert h.count("stop") == 0


@pytest.mark.parametrize("kind", ["not taken back", "changes again"])
def test_a_second_failed_look_stops_the_client(
    running: FilmFixture, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    h = running

    def act(read: int) -> None:
        if kind == "changes again":
            h.restart()
        elif read == 4:
            h.restart(taken_back=False)

    on_ledger_read(h, monkeypatch, act)
    assert not h.film_service.supervise()
    assert h.count("stop") == 1


def test_a_short_database_lock_keeps_the_client(running: FilmFixture) -> None:
    h = running
    with closing(
        sqlite3.connect(h.app_database, isolation_level=None, check_same_thread=False)
    ) as server:
        server.execute("PRAGMA locking_mode=EXCLUSIVE")
        server.execute("BEGIN EXCLUSIVE")
        opened = threading.Timer(0.1, server.close)
        opened.start()
        try:
            assert h.film_service.supervise()
        finally:
            opened.join()
    assert h.count("stop") == 0


@pytest.mark.parametrize(
    ("operation", "code", "stops"),
    [
        ("read", "runtime_observation_changed", 0),
        ("read", "runtime_quota_changed", 1),
        ("stop", "runtime_observation_changed", 1),
    ],
)
def test_only_a_read_leaves_a_changed_ledger_to_the_next_check(
    running: FilmFixture,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
    code: str,
    stops: int,
) -> None:
    def refuse(*_: object) -> bytes:
        raise Refusal(code)

    controller = running.film_service._controller
    monkeypatch.setattr(controller, "observe", refuse)
    monkeypatch.setattr(controller, "apply", refuse)
    value = running.request() | {"operation": operation, "version": 1}
    raw = encode(value)
    answer = running.film_service.exchange(raw, mac(raw))
    assert decode(answer, str(value["requestId"]), 1)["kind"] == "unavailable"
    assert running.count("stop") == stops


# Shared contract frames, like native-search-v7.json: the server suite can replay the same file.
CONTRACT = json.loads(
    (Path(__file__).parent / "fixtures" / "native-film-v8.json").read_text("utf-8")
)


class ContractFilms:
    """The measured answer of the contract, in place of a real folder."""

    def create(self, value: dict[str, object]) -> tuple[RelocationDestination, int]:
        assert value == CONTRACT["requests"][0]["request"]
        snapshot = json.loads(CONTRACT["responses"][0]["body"])["snapshot"]
        return RelocationDestination(
            snapshot["generationId"],
            int(snapshot["device"]),
            int(snapshot["inode"]),
            int(snapshot["directoryInode"]),
        ), snapshot["observedAtMs"]


@pytest.mark.parametrize("name", ["payload", "unavailable"])
def test_shared_contract_frames_are_those_of_the_service(
    h: FilmFixture, name: str
) -> None:
    service = create_native_control_service(
        h.provider,
        NativeSocketCredential(
            CONTRACT["credentialName"],
            bytes.fromhex(CONTRACT["keyHex"]),
            CONTRACT["credentialExpiresAtMs"],
        ),
        now=lambda: CONTRACT["nowMs"],
    )
    if name == "payload":
        service._films = cast(FilmFileController, ContractFilms())
    request = CONTRACT["requests"][0]
    raw = request["body"].encode()
    assert encode(request["request"]) == raw
    # The real request of the fixture and the contract have the same shape.
    real = h.request()
    for part in ("binding", "client"):
        assert (
            cast(dict[str, object], real[part]).keys()
            == request["request"][part].keys()
        )
    assert real.keys() == request["request"].keys()
    response = next(r for r in CONTRACT["responses"] if r["name"] == name)
    body = response["body"].encode()
    assert service.exchange(raw, bytes.fromhex(request["macHex"])) == (
        struct.pack("!I", len(body)) + body + bytes.fromhex(response["macHex"])
    )


# The real server transport and read-only cache view, against the real engine socket.
SERVER = """
import { createNativeMovieTransports } from './src/retrieval/native-control-transport.ts';
import { openCacheFiles } from './src/retrieval/cache-files.ts';
const { request, root, socketPath } = JSON.parse(process.argv[1]);
const now = request.issuedAtMs;
const key = Buffer.from(Array.from({ length: 32 }, (_, i) => i));
const transport = createNativeMovieTransports({
  socketPath, client: request.client, now: () => now,
  credential: { name: 'film-test', key, expiresAtMs: now + 60000 },
});
const row = { ...request.binding, id: request.binding.generationId, cacheObject: null };
const view = openCacheFiles(root, null, 65536, undefined, { readonlyPayloads: true });
try {
  const receipt = await transport.createPayload(row, AbortSignal.timeout(20000));
  if (!receipt) throw Error('Creation refused');
  console.log(JSON.stringify(view.verifyCreated(row.id, receipt)));
} finally { view.close(); }
"""


@pytest.mark.parametrize("wrong_inode", [False, True])
def test_server_and_engine_agree_on_one_film_file(
    h: FilmFixture, wrong_inode: bool
) -> None:
    h.generation = h.destination.generation_id
    h.locate(h.binding.attempt_id)
    with tempfile.TemporaryDirectory(prefix="pctv-film-") as directory:
        path = Path(directory) / "control.sock"
        data = {
            "request": h.request(),
            "root": str(h.film.parent.parent),
            "socketPath": str(path),
        }
        command = ["node", "--import", "tsx", "--input-type=module", "-e", SERVER]
        # Closing the endpoint withdraws the client, so every step stays inside.
        with NativeControlServer(path, h.film_service) as server:
            with subprocess.Popen(
                [*command, json.dumps(data)],
                cwd=Path(__file__).resolve().parents[2] / "apps/server",
                stdout=subprocess.PIPE,
                text=True,
            ) as child:
                server.timeout, deadline = 0.1, time.monotonic() + 60
                while child.poll() is None and time.monotonic() < deadline:
                    server.handle_request()
                child.kill()
                output = child.communicate()[0]
            assert child.returncode == 0
            identity = json.loads(output)
            info, folder = h.film.stat(), h.film.parent.stat()
            assert identity["device"] == str(info.st_dev)
            assert identity["inode"] == str(info.st_ino)
            assert identity["directoryInode"] == str(folder.st_ino)
            # The identity that the server measured is the one that the engine then checks.
            with closing(sqlite3.connect(h.app_database)) as db, db:
                db.execute(
                    "UPDATE retrieval_cache_generations SET cache_object=?",
                    (output.strip(),),
                )
            right = RelocationDestination(
                h.generation, info.st_dev, info.st_ino, folder.st_ino
            )
            if wrong_inode:
                h.destination = replace(right, inode=info.st_ino + 1)
                assert h.step("relocate") == "unavailable"
                assert "setLocation" not in h.http_calls
                assert h.count("stop") == 0
            h.destination = right
            assert h.steps("relocate", "promote") == ["preparation"] * 2
            assert h.http_calls.count("setLocation") == 1
            assert h.film.stat().st_ino == info.st_ino
