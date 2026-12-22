"""Exercise stopped relocation with real private files, journal, wire receipts and strict readback."""

from __future__ import annotations

import json
import re
import sqlite3
import urllib.parse
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from retrieval_client import PrivateClientSession, RegistrationWireReceipt
from retrieval_config import Refusal
from retrieval_dispatch import DispatchJournal
from retrieval_registration import KnownRegistrationJob
from retrieval_relocation import RelocationDestination, StoppedRelocationController
from retrieval_source_pin import SourcePinInspector
from retrieval_writer import WriterLifecycle
from test_retrieval_registration import Fixture as RegistrationFixture


class Fixture(RegistrationFixture):
    def __init__(self, base: Path) -> None:
        super().__init__(base)
        self.allowed = True
        self.move_failure = ""
        self.after_move: Callable[[], None] = lambda: None
        self.generation = str(uuid4())
        self.folder = self.root / "transfer/downloads" / self.generation
        (self.root / "transfer").mkdir(mode=0o700)
        self.folder.parent.mkdir(mode=0o700)
        self.folder.mkdir(mode=0o700)
        self.payload = self.folder / "payload"
        self.payload.write_bytes(b"")
        self.payload.chmod(0o600)
        info = self.payload.stat()
        self.destination = RelocationDestination(
            self.generation, info.st_dev, info.st_ino, self.folder.stat().st_ino
        )
        self.relocator = self.fresh_relocator()
        assert self.register() is not None

    def fresh_relocator(
        self, source: SourcePinInspector | None = None
    ) -> StoppedRelocationController:
        return StoppedRelocationController(
            self.root,
            lambda _binding: self.authority,
            lambda: "synthetic-password",
            lambda _binding, _destination: self.allowed,
            source=source,
            execute=self.exchange,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
            sleep=self.sleep,
        )

    def state(self) -> str | None:
        with closing(sqlite3.connect(self.root / "dispatch/state.sqlite3")) as db:
            row = db.execute(
                "SELECT state FROM relocations WHERE attempt=?",
                (self.binding.attempt_id,),
            ).fetchone()
        return None if row is None else str(row[0])

    def exchange(self, args: list[str], data: bytes, limit: int) -> bytes:
        if b"/torrents/setLocation" not in data:
            return super().exchange(args, data, limit)
        self.calls.append("relocate")
        assert self.state() == "started"  # Separate connection sees intent before IO.
        config = data.decode()
        match = re.search(r'(?m)^data = "(.*)"$', config)
        assert match is not None
        assert urllib.parse.parse_qs(match[1]) == {
            "hashes": [self.binding.reference],
            "location": ["/data/" + self.generation],
        }
        assert self.info[0]["state"] == "stoppedDL"
        assert self.states == [0]
        if self.move_failure == "before":
            raise Refusal("synthetic_location_timeout")
        self.info[0]["save_path"] = "/data/" + self.generation
        self.info[0]["content_path"] = "/data/" + self.generation + "/payload"
        self.properties["save_path"] = "/data/" + self.generation
        self.after_move()
        if self.move_failure == "after":
            raise Refusal("synthetic_location_timeout")
        return b"HTTP/1.1 200 OK\r\n\r\n"


def test_positive_fixed_generation_move_remains_stopped_and_lookup_never_replays(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    result = h.relocator.relocate(h.binding, h.destination)
    assert result.binding == h.binding
    assert result.destination == h.destination
    assert h.state() == "complete"
    assert h.calls.count("relocate") == 1
    client = json.loads(result.client_json)
    assert client["info"][0]["content_path"] == "/data/" + h.generation + "/payload"
    assert client["info"][0]["tags"] == "pctv-attempt-" + h.binding.attempt_id
    assert client["pieceStates"] == [0]
    assert h.payload.stat().st_size == 0
    assert h.fresh_relocator().relocate(h.binding, h.destination) == result
    assert h.calls.count("relocate") == 1
    assert h.calls.count("add") == 1


@pytest.mark.parametrize("phase", ["before", "after"])
def test_unknown_move_never_replays_even_when_location_appears_correct(
    tmp_path: Path, phase: str
) -> None:
    h = Fixture(tmp_path)
    h.move_failure = phase
    with pytest.raises(Refusal):
        h.relocator.relocate(h.binding, h.destination)
    assert h.state() == "started"
    assert h.calls.count("relocate") == 1
    h.move_failure = ""
    relocator = h.fresh_relocator()
    with pytest.raises(Refusal, match="relocation_recovery_required"):
        relocator.relocate(h.binding, h.destination)
    assert h.calls.count("relocate") == 1
    journal = DispatchJournal(h.root, lambda _binding: True)
    with pytest.raises(Refusal, match="dispatch_relocation_unsettled"):
        journal.receipt(h.binding)
    next_client = "e" * 64
    parent = "/pctv-writer-" + h.binding.installation_id + "-" + str(uuid4())
    writer = WriterLifecycle(
        h.root,
        lambda client: client == next_client,
        execute=h.exchange,
        cgroups=tmp_path / "absent-cgroups",
        proc=tmp_path / "absent-proc",
    )
    with pytest.raises(Refusal, match="writer_history_unsettled"):
        writer.prepare(next_client, parent, parent)


@pytest.mark.parametrize(
    "kind",
    [
        "denied",
        "progress",
        "nonempty",
        "symlink",
        "wrong-original",
        "occupied-generation",
    ],
)
def test_unqualified_original_or_destination_refuses_before_mutation(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    if kind == "denied":
        h.allowed = False
    elif kind == "progress":
        h.info[0]["downloaded"] = 1
    elif kind == "nonempty":
        h.payload.write_bytes(b"not empty")
    elif kind == "symlink":
        h.payload.rename(h.folder / "retained")
        h.payload.symlink_to(h.folder / "retained")
    elif kind == "wrong-original":
        with closing(sqlite3.connect(h.root / "dispatch/state.sqlite3")) as db:
            db.execute("UPDATE dispatches SET state='started'")
            db.commit()
    else:
        other = KnownRegistrationJob("e" * 40, str(uuid4()), h.generation)
        h.authority = replace(h.authority, other_jobs=(other,))
        row = h.row(other.reference, other.attempt_id, "payload")
        row.update(
            save_path="/data/" + h.generation,
            content_path="/data/" + h.generation + "/payload",
        )
        h.info.append(row)
    with pytest.raises(Refusal):
        h.relocator.relocate(h.binding, h.destination)
    assert h.state() is None
    assert "relocate" not in h.calls


@pytest.mark.parametrize(
    "kind", ["progress", "policy", "payload-replacement", "expiry"]
)
def test_changed_post_move_evidence_never_completes_intent(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)

    def change() -> None:
        if kind == "progress":
            h.info[0]["downloaded"] = 1
        elif kind == "policy":
            h.authority = replace(h.authority, payload_writes_blocked=False)
        elif kind == "payload-replacement":
            h.payload.rename(h.folder / "retained")
            h.payload.write_bytes(b"")
            h.payload.chmod(0o600)
        else:
            h.now += 5001

    h.after_move = change
    with pytest.raises(Refusal):
        h.relocator.relocate(h.binding, h.destination)
    assert h.state() == "started"
    assert h.calls.count("relocate") == 1


def test_one_shot_wire_permit_is_revoked_after_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    original = PrivateClientSession.relocate_stopped
    retained: list[Callable[[], bool]] = []

    def observed(
        client: PrivateClientSession,
        reference: str,
        generation: str,
        permit: Callable[[], bool],
    ) -> RegistrationWireReceipt:
        retained.append(permit)
        return original(client, reference, generation, permit)

    monkeypatch.setattr(PrivateClientSession, "relocate_stopped", observed)
    h.relocator.relocate(h.binding, h.destination)
    assert len(retained) == 1
    assert retained[0]() is False


def test_denied_relocation_does_not_open_recoverable_operator_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import retrieval_relocation as relocation

    h = Fixture(tmp_path)
    h.allowed = False

    def forbidden(_root: Path) -> None:
        raise AssertionError("Denied operation opened the operator journal")

    monkeypatch.setattr(relocation, "operator_database", forbidden)
    with pytest.raises(Refusal, match="relocation_unqualified"):
        h.relocator.relocate(h.binding, h.destination)
    assert h.state() is None
    assert "relocate" not in h.calls


@pytest.mark.parametrize("old_path", [False, True])
def test_bounded_settlement_waits_for_exact_stopped_generation_without_repeating_post(
    tmp_path: Path, old_path: bool
) -> None:
    h = Fixture(tmp_path)

    def begin_move() -> None:
        h.info[0]["state"] = "moving"
        if old_path:
            h.info[0]["save_path"] = "/data/" + h.binding.attempt_id
            h.info[0]["content_path"] = "/data/" + h.binding.attempt_id + "/payload"
            h.properties["save_path"] = "/data/" + h.binding.attempt_id

    def settle(operation: str) -> None:
        if operation == "torrents/info" and h.calls.count("relocate") == 1:
            h.info[0].update(
                state="stoppedDL",
                save_path="/data/" + h.generation,
                content_path="/data/" + h.generation + "/payload",
            )
            h.properties["save_path"] = "/data/" + h.generation

    h.after_move, h.after_read = begin_move, settle
    result = h.relocator.relocate(h.binding, h.destination)
    assert result.destination == h.destination
    assert h.state() == "complete"
    assert h.calls.count("relocate") == 1
    assert h.elapsed >= 0.1


@pytest.mark.parametrize("old_path", [False, True])
def test_persistent_moving_state_exhausts_only_bounded_reads(
    tmp_path: Path, old_path: bool
) -> None:
    h = Fixture(tmp_path)

    def never_settle() -> None:
        h.info[0]["state"] = "moving"
        if old_path:
            h.info[0].update(
                save_path="/data/" + h.binding.attempt_id,
                content_path="/data/" + h.binding.attempt_id + "/payload",
            )
            h.properties["save_path"] = "/data/" + h.binding.attempt_id

    h.after_move = never_settle
    with pytest.raises(Refusal, match="registration_readback_unconfirmed"):
        h.relocator.relocate(h.binding, h.destination)
    after_post = h.calls[h.calls.index("relocate") + 1 :]
    assert after_post.count("torrents/info") == 5
    assert h.state() == "started"
    assert h.calls.count("relocate") == 1
    relocator = h.fresh_relocator()
    with pytest.raises(Refusal, match="relocation_recovery_required"):
        relocator.relocate(h.binding, h.destination)
    assert h.calls.count("relocate") == 1


def test_unused_wire_permit_is_revoked_when_authority_fails_before_consumption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    original_method = PrivateClientSession.relocate_stopped
    original_authority = h.authority
    retained: list[Callable[[], bool]] = []

    def reject_before_permit(
        client: PrivateClientSession,
        reference: str,
        generation: str,
        permit: Callable[[], bool],
    ) -> RegistrationWireReceipt:
        retained.append(permit)
        h.authority = replace(h.authority, payload_writes_blocked=False)
        return original_method(client, reference, generation, permit)

    monkeypatch.setattr(PrivateClientSession, "relocate_stopped", reject_before_permit)
    with pytest.raises(Refusal):
        h.relocator.relocate(h.binding, h.destination)
    h.authority = original_authority
    assert len(retained) == 1
    assert retained[0]() is False
    assert h.state() == "started"
    assert "relocate" not in h.calls
