"""Compose provider finality with real lifecycle, private SQLite and preserved config files."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
import retrieval_retirement as retirement
from retrieval_archive import archive_configuration
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding, DispatchJournal, operator_database
from retrieval_relocation import RelocationDestination
from retrieval_retirement import RegistrationRetirement, RetirementApplicationContext
from retrieval_writer import WriterAnchor, WriterLifecycle
from test_retrieval_object_retirement import Fixture as ObjectFixture


class Fixture(ObjectFixture):
    """Keep the real writer/daemon parsers and archive syscall; fake only kernel/daemon/policy."""

    def __init__(self, base: Path) -> None:
        super().__init__(base)
        self.archive_allowed = True
        self.authorized_binding: Callable[[DispatchBinding], bool] = lambda binding: (
            binding == self.view.binding
        )
        self.on_archive_permit: Callable[[], None] = lambda: None
        self.finality = self.fresh_finality()

    def permit_archive(self, binding: DispatchBinding, anchor: WriterAnchor) -> bool:
        assert binding == self.view.binding
        assert anchor == self.anchor
        self.on_archive_permit()
        return self.archive_allowed

    def fresh_finality(self) -> RegistrationRetirement:
        return RegistrationRetirement(
            self.root,
            self.service,
            lambda binding: self.allowed and self.authorized_binding(binding),
            self.permit_remove,
            self.permit_archive,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )

    def ready(self) -> None:
        self.pending()
        self.retire()

    def states(self) -> tuple[str, str | None]:
        with closing(sqlite3.connect(self.database)) as db:
            dispatch = db.execute(
                "SELECT state FROM dispatches WHERE attempt=?",
                (self.view.binding.attempt_id,),
            ).fetchone()
            provider = db.execute(
                "SELECT state FROM provider_retirements WHERE client=?", (self.client,)
            ).fetchone()
        assert dispatch is not None
        return str(dispatch[0]), None if provider is None else str(provider[0])


def test_preserved_config_and_retired_dispatch_supply_exact_provider_finality(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.ready()
    payload = h.root / "transfer/downloads/keep"
    payload.write_bytes(b"kept payload")
    before = len(h.calls)
    proof = h.finality.reconcile(h.view.binding)
    assert proof.binding == h.view.binding
    assert proof.writer.anchor == h.anchor
    context = RetirementApplicationContext(
        h.view.binding.attempt_id, str(uuid4()), h.now
    )
    packet = json.loads(proof.transport_packet(context, h.now))
    assert packet["plan"]["attemptId"] == h.view.binding.attempt_id
    assert packet["plan"]["targetId"] == context.target_id
    assert packet["kind"] == "registration-retired"
    assert h.states() == ("retired", "complete")
    assert not (h.root / "config").exists()
    archived = h.root / ("retired-config-" + h.client)
    assert (archived.stat().st_dev, archived.stat().st_ino) == (
        h.anchor.config_device,
        h.anchor.config_inode,
    )
    assert (archived / "qBittorrent/qBittorrent.conf").is_file()
    assert payload.read_bytes() == b"kept payload"
    assert DispatchJournal(h.root, lambda _binding: True).pending() is None
    assert all(
        call[:2]
        not in (
            ["docker", "start"],
            ["docker", "stop"],
            ["docker", "rm"],
            ["docker", "events"],
            ["docker", "inspect"],
        )
        for call in h.calls[before:]
    )
    h.finality = h.fresh_finality()
    assert h.finality.reconcile(h.view.binding) == proof
    journal = DispatchJournal(h.root, lambda _binding: True)
    with pytest.raises(Refusal, match="dispatch_client_retired"):
        journal.receipt(h.view.binding)
    new_binding = replace(h.view.binding, client_id="e" * 64, attempt_id=str(uuid4()))
    writes: list[bool] = []
    journal = DispatchJournal(h.root, lambda _binding: True)
    with pytest.raises(Refusal, match="dispatch_configuration_rotation_required"):
        journal.dispatch(
            new_binding,
            lambda _lease: writes.append(True),
            lambda: True,
            permit=lambda: True,
        )
    assert writes == []
    # Even manually recreating config does not remove the durable rotation barrier.
    (h.root / "config").mkdir(mode=0o700)
    before = len(h.calls)
    next_writer = WriterLifecycle(
        h.root, lambda client: client == "e" * 64, execute=h.exchange
    )
    with pytest.raises(Refusal, match="writer_history_unsettled"):
        next_writer.prepare("e" * 64, h.path, h.path)
    assert len(h.calls) == before
    with pytest.raises(Refusal, match="archive_changed"):
        h.finality.reconcile(h.view.binding)


def test_missing_positive_object_retirement_prevents_archive(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.pending()
    with pytest.raises(Refusal, match="writer_object_retirement_unconfirmed"):
        h.finality.reconcile(h.view.binding)
    assert h.states() == ("started", None)
    assert h.settings.is_file()


def test_lost_archive_reply_recovers_same_inode_without_resetting_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    h.ready()
    original = archive_configuration
    calls = 0

    def lost(root: Path, client: str, identity: tuple[int, int]) -> None:
        nonlocal calls
        calls += 1
        assert h.states() == ("started", "archiving")
        original(root, client, identity)
        raise Refusal("synthetic_lost_archive_reply")

    monkeypatch.setattr(retirement, "archive_configuration", lost)
    with pytest.raises(Refusal, match="synthetic_lost"):
        h.finality.reconcile(h.view.binding)
    assert h.states() == ("started", "archiving")
    assert not (h.root / "config").exists()
    monkeypatch.setattr(retirement, "archive_configuration", original)
    assert h.fresh_finality().reconcile(h.view.binding).binding == h.view.binding
    assert calls == 1
    assert h.states() == ("retired", "complete")


@pytest.mark.parametrize(
    "kind",
    ["denied", "live-child", "replaced-config", "missing-config", "foreign-target"],
)
def test_archive_refuses_unqualified_or_changed_scope(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    h.ready()
    if kind == "denied":
        h.archive_allowed = False
    elif kind == "live-child":
        h.on_archive_permit = lambda: h.events(True)
    elif kind == "replaced-config":
        (h.root / "config").rename(h.root / "untracked")
        (h.root / "config").mkdir(mode=0o700)
    elif kind == "missing-config":
        (h.root / "config").rename(h.root / "untracked")
    else:
        (h.root / ("retired-config-" + h.client)).mkdir(mode=0o700)
    with pytest.raises(Refusal):
        h.finality.reconcile(h.view.binding)
    assert h.states()[0] == "started"


@pytest.mark.parametrize(
    "kind",
    [
        "other-dispatch",
        "other-client",
        "other-writer",
        "complete-target",
        "wrong-binding",
    ],
)
def test_other_history_never_becomes_retirement_permission(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    h.ready()
    binding = h.view.binding
    with closing(sqlite3.connect(h.database)) as db:
        if kind in ("other-dispatch", "other-client"):
            other = replace(
                binding,
                attempt_id=str(uuid4()),
                client_id="e" * 64 if kind == "other-client" else h.client,
            )
            db.execute(
                "INSERT INTO dispatches(attempt,binding,state) VALUES (?,?,'complete')",
                (other.attempt_id, other.encode()),
            )
        elif kind == "other-writer":
            path = "/pctv-writer-" + binding.installation_id + "-" + str(uuid4())
            anchor = replace(
                h.anchor, client_id="e" * 64, cgroup_path=path, cgroup_parent=path
            )
            db.execute(
                "INSERT INTO writer_fences(client,parent,anchor,state) VALUES (?,?,?,'prepared')",
                (anchor.client_id, path, anchor.encode()),
            )
        elif kind == "complete-target":
            db.execute("UPDATE dispatches SET state='complete'")
        else:
            binding = replace(binding, source_id="other-source")
            h.authorized_binding = lambda _binding: True
        db.commit()
    with pytest.raises(Refusal):
        h.finality.reconcile(binding)
    assert h.settings.is_file()
    assert h.states()[1] is None


@pytest.mark.parametrize("kind", ["permission", "live-child"])
def test_lost_final_publication_recovers_committed_finality_without_rearchiving(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    h = Fixture(tmp_path)
    h.ready()
    original = operator_database

    @contextmanager
    def traced(root: Path) -> Iterator[sqlite3.Connection]:
        with original(root) as db:
            commits = 0

            def trace(statement: str) -> None:
                nonlocal commits
                if statement == "COMMIT":
                    commits += 1
                    if commits == 2:
                        if kind == "permission":
                            h.allowed = False
                        else:
                            h.events(True)

            db.set_trace_callback(trace)
            yield db

    monkeypatch.setattr(retirement, "operator_database", traced)
    reason = (
        "retirement_authority_unavailable"
        if kind == "permission"
        else "writer_exit_unconfirmed"
    )
    with pytest.raises(Refusal, match=reason):
        h.finality.reconcile(h.view.binding)
    assert h.states() == ("retired", "complete")
    h.allowed = True
    h.events(False)
    monkeypatch.setattr(retirement, "operator_database", original)
    assert h.fresh_finality().reconcile(h.view.binding).binding == h.view.binding


def test_final_transaction_rolls_back_both_states_after_archive(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.ready()
    with closing(sqlite3.connect(h.database)) as db:
        db.execute(
            "CREATE TRIGGER refuse_provider_completion BEFORE UPDATE ON provider_retirements WHEN NEW.state='complete' BEGIN SELECT RAISE(ABORT, 'synthetic commit failure'); END"
        )
        db.commit()
    with pytest.raises(Refusal, match="retirement_state_unavailable"):
        h.finality.reconcile(h.view.binding)
    assert h.states() == ("started", "archiving")
    assert not (h.root / "config").exists()
    with closing(sqlite3.connect(h.database)) as db:
        db.execute("DROP TRIGGER refuse_provider_completion")
        db.commit()
    assert h.fresh_finality().reconcile(h.view.binding).binding == h.view.binding
    assert h.states() == ("retired", "complete")


def test_directory_sync_failure_retains_uncertainty_until_archive_requalified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    h = Fixture(tmp_path)
    h.ready()
    original = os.fsync

    def fail(_fd: int) -> None:
        raise OSError("synthetic directory sync failure")

    monkeypatch.setattr(os, "fsync", fail)
    with pytest.raises(Refusal, match="retirement_state_unavailable"):
        h.finality.reconcile(h.view.binding)
    assert h.states() == ("started", "archiving")
    target = h.root / ("retired-config-" + h.client)
    assert (target.stat().st_dev, target.stat().st_ino) == (
        h.anchor.config_device,
        h.anchor.config_inode,
    )
    assert (target / "qBittorrent/qBittorrent.conf").is_file()
    assert not (h.root / "config").exists()
    finality = h.fresh_finality()
    with pytest.raises(Refusal, match="retirement_state_unavailable"):
        finality.reconcile(h.view.binding)
    assert h.states() == ("started", "archiving")
    monkeypatch.setattr(os, "fsync", original)
    assert h.fresh_finality().reconcile(h.view.binding).binding == h.view.binding


def test_changed_archive_history_is_not_adopted(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.ready()
    other = replace(h.view.binding, source_id="other-source")
    with closing(sqlite3.connect(h.database)) as db:
        db.execute(
            "INSERT INTO provider_retirements VALUES (?,?,?,'archiving')",
            (h.client, h.anchor.encode(), other.encode()),
        )
        db.commit()
    with pytest.raises(Refusal, match="retirement_history_invalid"):
        h.finality.reconcile(h.view.binding)
    assert h.settings.is_file()
    assert h.states() == ("started", "archiving")


def accepted_transfer(h: Fixture) -> RelocationDestination:
    h.pending()
    folder = h.root / "transfer/downloads" / str(uuid4())
    folder.mkdir(mode=0o700)
    payload = folder / "payload"
    payload.write_bytes(b"retained movie")
    dest = RelocationDestination(
        folder.name, payload.stat().st_dev, payload.stat().st_ino, folder.stat().st_ino
    )
    with closing(sqlite3.connect(h.database)) as db, db:
        db.execute("UPDATE dispatches SET state='complete'")
        db.execute(
            "INSERT INTO relocations(attempt,binding,destination,state) SELECT attempt,binding,?,'complete' FROM dispatches",
            (dest.encode(),),
        )
    return dest


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "alias",
        "writer",
        "permit",
        "pending",
        "daemon",
        "history",
        "destination",
        "other",
        "stale",
    ],
)
def test_cache_retirement_is_separate_and_reobserved(tmp_path: Path, case: str) -> None:
    h = Fixture(tmp_path)
    b = h.view.binding
    d = accepted_transfer(h)
    if case != "writer":
        h.retire()
    if case == "pending":
        with closing(sqlite3.connect(h.database)) as db, db:
            db.execute("UPDATE relocations SET state='started'")
    if case == "other":
        with closing(sqlite3.connect(h.database)) as db, db:
            db.execute(
                "INSERT INTO dispatches(attempt,binding,state) VALUES (?,?,'complete')",
                (str(uuid4()), b.encode()),
            )

    def archive() -> None:
        h.finality.archive_cache_transfer(
            b,
            d,
            permit_eviction=lambda selected, target: (
                case != "permit" and (selected, target) == (b, d)
            ),
        )

    with pytest.raises(Refusal):
        h.finality.reconcile(b)
    with pytest.raises(Refusal):
        retirement.observe_cache_retirement(h.service, b, d)
    if case in {"writer", "permit", "pending", "other"}:
        with pytest.raises(Refusal):
            archive()
        assert h.settings.exists()
        assert h.states() == ("complete", None)
        return
    archive()
    archive()
    assert h.states() == ("retired", "complete")
    with pytest.raises(Refusal):
        h.finality.reconcile(b)
    if case == "alias":
        (h.root / "config").mkdir(mode=0o700)
    if case == "daemon":
        h.daemon["ID"] = "other-daemon"
    if case == "history":
        with closing(sqlite3.connect(h.database)) as db, db:
            db.execute("UPDATE provider_retirements SET state='archiving'")
    if case == "stale":
        with closing(sqlite3.connect(h.database)) as db, db:
            db.execute("UPDATE writer_fences SET removal_fingerprint=?", ("0" * 64,))
    selected = replace(d, inode=d.inode + 1) if case == "destination" else d
    before = len(h.calls)
    if case == "valid":
        assert retirement.observe_cache_retirement(h.service, b, d) == h.now
    else:
        with pytest.raises(Refusal):
            retirement.observe_cache_retirement(h.service, b, selected)
    assert (
        h.root / "transfer/downloads" / d.generation_id / "payload"
    ).read_bytes() == b"retained movie"
    assert all(
        call[:2] not in (["docker", "rm"], ["docker", "stop"], ["docker", "start"])
        for call in h.calls[before:]
    )
