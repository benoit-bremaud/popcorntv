"""Exercise actual pending application plans and native registration with synthetic client IO."""

from __future__ import annotations

import base64
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import NoReturn
from uuid import uuid4

import pytest
from retrieval_config import Refusal
from retrieval_control import NativeTransferController
from retrieval_native_registration import NativeRegistrationBridge
from retrieval_native_socket import NativeControlService, NativeSocketCredential
from retrieval_source_pin import SourcePinInspector
from retrieval_writer import WriterLifecycle
from test_retrieval_native_socket import decode, encode, mac
from test_retrieval_registration import Fixture


class RegistrationFixture(Fixture):
    """Use actual migrations with one dispatched application plan, not an accepted cache source."""

    def __init__(self, base: Path) -> None:
        super().__init__(base)
        state = base / "application-state"
        state.mkdir(mode=0o700)
        self.database = state / "state.db"
        demand, target = str(uuid4()), str(uuid4())
        b = self.binding
        self.selector: dict[str, object] = {
            "attemptId": b.attempt_id,
            "dispatchedAtMs": self.now,
            "expectedBytes": b.expected_bytes,
            "layoutFingerprint": b.layout_fingerprint,
            "reference": b.reference,
            "sourceId": b.source_id,
            "sourceName": b.source_name,
            "targetId": target,
        }
        self.client: dict[str, object] = {
            "clientId": b.client_id,
            "installationId": b.installation_id,
            "namespaceId": b.namespace_id,
            "storageId": b.storage_id,
        }
        with closing(sqlite3.connect(self.database)) as db:
            for path in sorted(
                (Path(__file__).resolve().parents[2] / "apps/server/drizzle").glob(
                    "*.sql"
                )
            ):
                db.executescript(path.read_text())
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(
                "INSERT INTO preparation_demands(id,kind,tmdb_id,created_at) VALUES (?,'movie',1,'2026-12-13')",
                (demand,),
            )
            db.execute(
                "INSERT INTO preparation_targets(id,demand_id,kind,tmdb_id,season,episode,resolution,observed_at_ms,valid_until_ms,created_at) VALUES (?,?,'movie',1,-1,-1,'needs_preparation',?,?,'2026-12-13')",
                (target, demand, self.now, self.now + 60_000),
            )
            db.execute(
                "INSERT INTO preparation_attempts(id,target_id,backend,state,created_at,updated_at) VALUES (?,?,'qbittorrent','uncertain','2026-12-13','2026-12-13')",
                (b.attempt_id, target),
            )
            db.execute(
                "INSERT INTO retrieval_registrations(attempt_id,reference,source_id,source_name,expected_bytes,layout_fingerprint,installation_id,client_id,namespace_id,storage_id,dispatched_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    b.attempt_id,
                    b.reference,
                    b.source_id,
                    b.source_name,
                    b.expected_bytes,
                    b.layout_fingerprint,
                    b.installation_id,
                    b.client_id,
                    b.namespace_id,
                    b.storage_id,
                    self.now,
                ),
            )
            db.commit()
        self.database.chmod(0o600)
        self.bridge = NativeRegistrationBridge(
            self.root,
            self.database,
            self.controller,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )

    def request(self, operation: str = "register") -> dict[str, object]:
        return {
            "artifact": base64.b64encode(self.blob).decode()
            if operation == "register"
            else None,
            "binding": dict(self.selector),
            "client": dict(self.client),
            "issuedAtMs": self.now,
            "operation": operation,
            "rate": None,
            "requestId": str(uuid4()),
            "validUntilMs": self.now + 5000,
            "version": 2,
        }

    def update(self, sql: str) -> None:
        with closing(sqlite3.connect(self.database)) as db:
            db.execute(sql)
            db.commit()

    def service(self) -> NativeControlService:
        source = SourcePinInspector(self.root, self.database, now=lambda: self.now)

        def no_control(*_args: object) -> NoReturn:
            raise AssertionError(
                "Registration must not invoke writable transfer control"
            )

        native = NativeTransferController(
            self.root,
            no_control,
            lambda: "synthetic-password",
            lambda *_: False,
            source=source,
        )
        return NativeControlService(
            native,
            NativeSocketCredential(
                "retrieval-control-test", bytes(range(32)), self.now + 60_000
            ),
            WriterLifecycle(self.root, lambda _: False),
            now=lambda: self.now,
            registration=self.bridge,
        )


def test_registration_and_observation_use_actual_plan_and_native_journal(
    tmp_path: Path,
) -> None:
    h = RegistrationFixture(tmp_path)
    service = h.service()
    request = h.request()
    raw = encode(request)
    response = decode(service.exchange(raw, mac(raw)), str(request["requestId"]), 2)
    assert response["version"] == 2
    assert response["kind"] == "registration"
    packet = response["snapshot"]
    assert isinstance(packet, dict)
    assert packet["proof"]["dispatcherFinal"] is True
    assert h.calls.count("add") == 1
    assert h.calls.count("rename") == 1
    read = h.request("read_registration")
    raw = encode(read)
    assert (
        decode(service.exchange(raw, mac(raw)), str(read["requestId"]), 2)["kind"]
        == "registration"
    )
    assert h.calls.count("add") == 1
    assert h.calls.count("rename") == 1


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE preparation_attempts SET state='retired',retirement_reason='not_accepted'",
        "UPDATE preparation_attempts SET state='accepted',upstream_reference='wrong'",
        "UPDATE preparation_targets SET resolution='already_playable'",
        "UPDATE preparation_targets SET observed_at_ms=999999,valid_until_ms=1000000",
        "UPDATE preparation_targets SET observed_at_ms=1000001",
        "UPDATE retrieval_registrations SET dispatched_at_ms=NULL",
        "UPDATE retrieval_registrations SET source_id='different'",
        "UPDATE retrieval_registrations SET namespace_id='net:[9999]'",
        "DELETE FROM retrieval_registrations",
    ],
)
def test_changed_application_plan_never_dispatches(tmp_path: Path, sql: str) -> None:
    h = RegistrationFixture(tmp_path)
    h.update(sql)
    request = h.request()
    with pytest.raises(Refusal):
        h.bridge.exchange(request, lambda: True)
    assert h.calls == []


@pytest.mark.parametrize(
    "artifact", ["", "not-base64", "Zg===", "a" * 2_796_205, 2, None]
)
def test_invalid_artifact_never_reaches_native_registration(
    tmp_path: Path, artifact: object
) -> None:
    h = RegistrationFixture(tmp_path)
    request = h.request()
    request["artifact"] = artifact
    with pytest.raises(Refusal):
        h.bridge.exchange(request, lambda: True)
    assert h.calls == []


def test_plan_withdrawal_after_native_login_blocks_add(tmp_path: Path) -> None:
    h = RegistrationFixture(tmp_path)
    h.after_read = lambda _: h.update(
        "UPDATE preparation_targets SET resolution='unresolved'"
    )
    request = h.request()
    with pytest.raises(Refusal):
        h.bridge.exchange(request, lambda: True)
    assert "add" not in h.calls


def test_absent_history_is_observation_only(tmp_path: Path) -> None:
    h = RegistrationFixture(tmp_path)
    assert h.bridge.exchange(h.request("read_registration"), lambda: True) is None
    assert h.calls == []


def test_symlink_database_is_refused(tmp_path: Path) -> None:
    h = RegistrationFixture(tmp_path)
    actual = h.database.with_name("actual.db")
    h.database.rename(actual)
    h.database.symlink_to(actual)
    request = h.request()
    with pytest.raises(Refusal):
        h.bridge.exchange(request, lambda: True)
    assert h.calls == []


def test_replayed_add_never_repeats_a_native_write(tmp_path: Path) -> None:
    h = RegistrationFixture(tmp_path)
    h.bridge.exchange(h.request(), lambda: True)
    try:
        h.bridge.exchange(h.request(), lambda: True)
    except Refusal:
        pass
    assert h.calls.count("add") == 1


def test_native_policy_is_required_independently_of_matching_plan(
    tmp_path: Path,
) -> None:
    h = RegistrationFixture(tmp_path)

    h.authority = replace(h.authority, payload_writes_blocked=False)
    request = h.request()
    with pytest.raises(Refusal):
        h.bridge.exchange(request, lambda: True)
    assert "add" not in h.calls


def test_shared_database_parent_is_refused_before_native_io(tmp_path: Path) -> None:
    h = RegistrationFixture(tmp_path)
    h.database.parent.chmod(0o755)
    request = h.request()
    with pytest.raises(Refusal):
        h.bridge.exchange(request, lambda: True)
    assert h.calls == []
