"""Exercise durable dispatch using real private SQLite/files and a doubled HTTP boundary."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
import retrieval_dispatch as dispatch
from retrieval_client import PrivateClientSession, RegistrationWireReceipt
from retrieval_config import Refusal, write_private


class Fixture:
    """Keep admission/proof doubles outside the real journal, lock and wire implementation."""

    def __init__(self, base: Path, source_name: str = "movie.mp4") -> None:
        self.root = base / "retrieval"
        self.root.mkdir(mode=0o700)
        installation = secrets.token_hex(8)
        storage = str(uuid4())
        write_private(self.root / ".lock", "")
        write_private(
            self.root / "installation.json",
            json.dumps(
                {
                    "version": 2,
                    "identity": installation,
                    "storage_uuid": storage,
                    "wireguard_sha256": "a" * 64,
                    "subnet": "10.231.251.0/24",
                }
            ),
        )
        self.blob = b"synthetic metadata\x00\n"
        self.binding = dispatch.DispatchBinding(
            installation,
            "b" * 64,
            "net:[1234]",
            storage,
            str(uuid4()),
            "private-source",
            source_name,
            "c" * 40,
            "d" * 64,
            hashlib.sha256(self.blob).hexdigest(),
            4,
        )
        self.authorized = True
        self.permitted = True
        self.fail_add = False
        self.calls: list[bytes] = []
        self.leases: list[dispatch.RegistrationDispatch] = []
        self.cookie = secrets.token_urlsafe(24)
        self.client = PrivateClientSession(
            self.binding.client_id, lambda: self.authorized, execute=self.exchange
        )
        self.client.login(secrets.token_urlsafe(24))
        self.journal = dispatch.DispatchJournal(
            self.root, lambda _binding: self.authorized, lambda: 1_000_000
        )

    def initialize(self) -> None:
        dispatch.initialize_dispatch_journal(self.root, lambda: True)

    def exchange(self, _args: list[str], data: bytes, _limit: int) -> bytes:
        self.calls.append(data)
        if b"/auth/login" in data:
            return (
                b"HTTP/1.1 200 OK\r\nSet-Cookie: SID="
                + self.cookie.encode()
                + b"; HttpOnly\r\n\r\nOk."
            )
        if self.fail_add:
            raise Refusal("client_exchange_unconfirmed")
        return b"HTTP/1.1 200 OK\r\n\r\nOk."

    def write(self, lease: dispatch.RegistrationDispatch) -> None:
        self.leases.append(lease)
        # A separate connection must see the committed fence before the first HTTP write.
        with closing(sqlite3.connect(self.database)) as db:
            assert db.execute(
                "SELECT state FROM dispatches WHERE attempt=?",
                (self.binding.attempt_id,),
            ).fetchone() == ("started",)
        lease.add(self.client, self.blob)
        if self.binding.source_name != "payload":
            lease.rename(self.client)

    @property
    def database(self) -> Path:
        return self.root / dispatch.JOURNAL_DIRECTORY / dispatch.DATABASE

    def run(self, qualifies: bool = True) -> dispatch.DispatchReceipt:
        return self.journal.dispatch(
            self.binding, self.write, lambda: qualifies, permit=lambda: self.permitted
        )


def test_complete_foreground_protocol_commits_receipt_and_never_replays(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.initialize()
    result = h.run()
    assert result.binding == h.binding
    assert result.observed_at_ms == 1_000_000
    assert h.journal.pending() is None
    assert len(h.calls) == 3  # login, stopped add, fixed rename
    before = len(h.calls)
    assert h.run().binding == h.binding
    assert h.journal.receipt(h.binding) == result
    assert len(h.calls) == before
    assert h.cookie not in h.database.read_bytes().decode("latin1")
    assert h.blob not in h.database.read_bytes()


def test_source_already_named_payload_requires_only_the_add_receipt(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path, "payload")
    h.initialize()
    assert h.run().binding == h.binding
    assert len(h.calls) == 2


def test_receipt_requires_positive_readback_and_rechecks_authority(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.initialize()
    h.run()
    assert h.journal.receipt(h.binding, lambda: False) is None
    assert h.journal.receipt(h.binding, lambda: True) is not None

    def revoke() -> bool:
        h.authorized = False
        return True

    with pytest.raises(Refusal, match="authority"):
        h.journal.receipt(h.binding, revoke)


def test_pending_dispatch_never_invokes_receipt_readback(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.initialize()
    h.fail_add = True
    with pytest.raises(Refusal):
        h.run()

    def forbidden() -> bool:
        pytest.fail("Unresolved dispatch must not contact the client for a receipt")

    assert h.journal.receipt(h.binding, forbidden) is None


@pytest.mark.parametrize(
    "kind", ["empty-return", "missing-rename", "swallowed-failure"]
)
def test_normal_callback_return_is_not_foreground_success(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    h.initialize()

    def incomplete(lease: dispatch.RegistrationDispatch) -> None:
        if kind == "empty-return":
            return
        if kind == "swallowed-failure":
            h.fail_add = True
            try:
                lease.add(h.client, h.blob)
            except Refusal:
                return
        else:
            lease.add(h.client, h.blob)

    with pytest.raises(Refusal, match="foreground_unconfirmed"):
        h.journal.dispatch(h.binding, incomplete, lambda: True, permit=lambda: True)
    assert h.journal.pending() == h.binding
    assert h.journal.receipt(h.binding) is None
    before = len(h.calls)
    with pytest.raises(Refusal, match="recovery_required"):
        h.run()
    assert len(h.calls) == before


def test_process_restart_keeps_uncertainty_and_blocks_even_a_replacement_client(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.initialize()

    def interrupted(lease: dispatch.RegistrationDispatch) -> None:
        h.leases.append(lease)
        raise RuntimeError("synthetic process failure")

    with pytest.raises(RuntimeError, match="synthetic"):
        h.journal.dispatch(h.binding, interrupted, lambda: True, permit=lambda: True)
    recreated = dispatch.DispatchJournal(h.root, lambda _binding: True)
    pending = recreated.pending()
    assert pending == h.binding
    assert recreated.receipt(h.binding) is None
    replacement = replace(h.binding, client_id="e" * 64, attempt_id=str(uuid4()))
    before = len(h.calls)
    with pytest.raises(Refusal, match="recovery_required"):
        recreated.dispatch(replacement, h.write, lambda: True, permit=lambda: True)
    with pytest.raises(Refusal, match="capability_unavailable"):
        h.leases[0].add(h.client, h.blob)
    assert len(h.calls) == before


def test_unqualified_readback_never_finishes_or_repeats_a_dispatch(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.initialize()
    with pytest.raises(Refusal, match="readback_unconfirmed"):
        h.run(qualifies=False)
    assert h.journal.pending() == h.binding
    before = len(h.calls)
    with pytest.raises(Refusal, match="recovery_required"):
        h.run()
    assert len(h.calls) == before


def test_live_permission_is_checked_between_add_and_rename(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.initialize()

    def revoked(lease: dispatch.RegistrationDispatch) -> None:
        lease.add(h.client, h.blob)
        h.permitted = False
        lease.rename(h.client)

    with pytest.raises(Refusal, match="permit_unavailable"):
        h.journal.dispatch(h.binding, revoked, lambda: True, permit=lambda: h.permitted)
    assert h.journal.pending() == h.binding
    assert len(h.calls) == 2


def test_foreign_bytes_and_repeated_add_are_not_dispatched(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.initialize()

    def invalid(lease: dispatch.RegistrationDispatch) -> None:
        with pytest.raises(Refusal, match="metainfo_mismatch"):
            lease.add(h.client, b"other bytes")
        with pytest.raises(Refusal, match="capability_unavailable"):
            lease.add(h.client, h.blob)

    with pytest.raises(Refusal, match="foreground_unconfirmed"):
        h.journal.dispatch(h.binding, invalid, lambda: True, permit=lambda: True)
    assert len(h.calls) == 1


def test_initialization_never_resets_partial_or_missing_history(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    with pytest.raises(Refusal, match="initialization_unqualified"):
        dispatch.initialize_dispatch_journal(h.root, lambda: False)
    assert not h.database.parent.exists()
    h.initialize()
    h.database.unlink()
    with pytest.raises(Refusal, match="already_initialized"):
        h.initialize()
    with pytest.raises(Refusal, match="journal_unavailable"):
        h.journal.receipt(h.binding)
    assert not h.database.exists()
    assert len(h.calls) == 1


@pytest.mark.parametrize(
    "kind", ["world-readable", "symlink-journal", "unexpected-wal"]
)
def test_unsafe_database_artifacts_refuse_before_client_writes(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    h.initialize()
    if kind == "world-readable":
        h.database.chmod(0o644)
    elif kind == "symlink-journal":
        foreign = tmp_path / "foreign"
        foreign.write_bytes(b"untouched")
        Path(str(h.database) + "-journal").symlink_to(foreign)
    else:
        write_private(Path(str(h.database) + "-wal"), "unknown")
    with pytest.raises(Refusal, match="database_(unsafe|artifact)"):
        h.run()
    assert len(h.calls) == 1
    if kind == "symlink-journal":
        assert (tmp_path / "foreign").read_bytes() == b"untouched"


def test_same_lifecycle_lock_excludes_a_real_independent_process(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.initialize()
    program = """import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from local_retrieval import locked
from retrieval_config import Refusal
try:
    with locked(Path(sys.argv[2])):
        raise SystemExit(0)
except Refusal:
    raise SystemExit(73)
"""

    def excluded() -> bool:
        result = subprocess.run(
            [
                sys.executable,
                "-E",
                "-s",
                "-c",
                program,
                str(Path(dispatch.__file__).parent),
                str(h.root),
            ],
            capture_output=True,
            timeout=5,
            check=False,
        )
        assert result.returncode == 73
        return True

    def exclusive(lease: dispatch.RegistrationDispatch) -> None:
        excluded()
        h.write(lease)

    assert (
        h.journal.dispatch(
            h.binding, exclusive, lambda: True, permit=lambda: True
        ).binding
        == h.binding
    )
    assert h.journal.receipt(h.binding, excluded) is not None


def test_inherited_capability_cannot_dispatch_under_another_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    h.initialize()

    def inherited(lease: dispatch.RegistrationDispatch) -> None:
        original = os.getpid()
        with monkeypatch.context() as context:
            context.setattr(os, "getpid", lambda: original + 1)
            with pytest.raises(Refusal, match="capability_unavailable"):
                lease.add(h.client, h.blob)
        h.write(lease)

    assert (
        h.journal.dispatch(
            h.binding, inherited, lambda: True, permit=lambda: True
        ).binding
        == h.binding
    )


def test_completed_receipt_is_exact_and_requires_current_authority(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.initialize()
    h.run()
    assert h.journal.receipt(replace(h.binding, reference="f" * 40)) is None
    h.authorized = False
    with pytest.raises(Refusal, match="authority_unavailable"):
        h.journal.receipt(h.binding)
    assert len(h.calls) == 3


def test_add_permit_is_not_rearmed_during_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    h.initialize()
    permits: list[Callable[[], bool]] = []
    add = h.client.add_stopped
    rename = h.client.rename_registration_file

    def capture(
        attempt: str, data: bytes, permit: Callable[[], bool], *, reference: str
    ) -> RegistrationWireReceipt:
        permits.append(permit)
        assert reference == h.binding.reference
        return add(attempt, data, permit, reference=reference)

    def checked(
        reference: str, name: str, permit: Callable[[], bool]
    ) -> RegistrationWireReceipt:
        assert permits[0] is not permit
        assert permits[0]() is False
        return rename(reference, name, permit)

    monkeypatch.setattr(h.client, "add_stopped", capture)
    monkeypatch.setattr(h.client, "rename_registration_file", checked)
    assert h.run().binding == h.binding
    assert permits[0]() is False


def test_reentrant_authority_cannot_consume_the_same_permit_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    h.initialize()
    permits: list[Callable[[], bool]] = []
    nested_results: list[bool] = []
    inside = False
    add = h.client.add_stopped

    def capture(
        attempt: str, data: bytes, permit: Callable[[], bool], *, reference: str
    ) -> RegistrationWireReceipt:
        permits.append(permit)
        assert reference == h.binding.reference
        return add(attempt, data, permit, reference=reference)

    def authority(_binding: dispatch.DispatchBinding) -> bool:
        nonlocal inside
        if permits and not inside:
            inside = True
            try:
                nested_results.append(permits[0]())
            finally:
                inside = False
        return True

    monkeypatch.setattr(h.client, "add_stopped", capture)
    h.journal = dispatch.DispatchJournal(h.root, authority)
    assert h.run().binding == h.binding
    assert nested_results
    assert not any(nested_results)


def test_revocation_during_authority_validation_cannot_grant_a_late_write(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path, "payload")
    h.initialize()

    def authority(_binding: dispatch.DispatchBinding) -> bool:
        if h.leases:
            h.leases[0].revoke()
        return True

    h.journal = dispatch.DispatchJournal(h.root, authority)
    with pytest.raises(Refusal, match="permit_unavailable"):
        h.run()
    assert len(h.calls) == 1
    assert h.journal.pending() == h.binding


def test_foreign_client_cannot_receive_the_bound_registration(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.initialize()
    foreign = PrivateClientSession("e" * 64, lambda: True, execute=h.exchange)
    foreign.login(secrets.token_urlsafe(24))
    before = len(h.calls)

    def wrong_client(lease: dispatch.RegistrationDispatch) -> None:
        lease.add(foreign, h.blob)

    with pytest.raises(Refusal, match="capability_unavailable"):
        h.journal.dispatch(h.binding, wrong_client, lambda: True, permit=lambda: True)
    assert len(h.calls) == before


def test_another_unresolved_dispatch_suppresses_fresh_completion_receipts(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.initialize()
    h.run()
    newer = replace(h.binding, attempt_id=str(uuid4()), reference="f" * 40)

    def interrupted(_lease: dispatch.RegistrationDispatch) -> None:
        raise RuntimeError("synthetic interruption")

    with pytest.raises(RuntimeError, match="synthetic"):
        h.journal.dispatch(newer, interrupted, lambda: True, permit=lambda: True)
    assert h.journal.pending() == newer
    assert h.journal.receipt(h.binding) is None
    before = len(h.calls)
    with pytest.raises(Refusal, match="recovery_required"):
        h.run()
    assert len(h.calls) == before
