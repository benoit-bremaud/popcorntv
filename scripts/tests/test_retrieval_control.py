"""Exercise native control with real private files, original dispatch, relocation, wire and journal."""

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
from retrieval_client import ControlWireReceipt, PrivateClientSession
from retrieval_config import Refusal
from retrieval_control import (
    KEPT_COMMANDS,
    NativeControlAuthority,
    NativeTransferController,
)
from retrieval_dispatch import DispatchJournal
from retrieval_rate_grant import NativeRateGrantInspector
from source_pin_fixture import source_pin_fixture
from test_retrieval_promotion import Fixture as PromotionFixture


class Fixture(PromotionFixture):
    def __init__(self, base: Path) -> None:
        super().__init__(base)
        self.promoter.promote(self.binding, self.destination)
        self.authority = replace(self.authority, payload_writes_blocked=False)
        self.maximum_rate = 1000
        self.view_qualified = True
        self.command_allowed = True
        self.control_failure = ""
        self.skip_effect = False
        self.after_command: Callable[[], None] = lambda: None
        self.source, self.app_database = source_pin_fixture(
            self.root, self.binding, self.destination, lambda: self.now
        )
        self.native = self.fresh_native()

    def fresh_native(
        self, grants: NativeRateGrantInspector | None = None
    ) -> NativeTransferController:
        return NativeTransferController(
            self.root,
            lambda _binding, _destination: NativeControlAuthority(
                self.authority, self.view_qualified, self.maximum_rate
            ),
            lambda: "synthetic-password",
            lambda _binding, _destination, operation, _rate: (
                self.allowed and (operation is None or self.command_allowed)
            ),
            source=self.source,
            grants=grants,
            execute=self.exchange,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
            sleep=self.sleep,
        )

    def control_state(self, request: str) -> str | None:
        with closing(sqlite3.connect(self.root / "dispatch/state.sqlite3")) as db:
            row = db.execute(
                "SELECT state FROM controls WHERE request=?", (request,)
            ).fetchone()
        return None if row is None else str(row[0])

    def finished_commands(self, count: int) -> list[str]:
        """Record finished commands, oldest first, and return their identities."""
        requests = [str(uuid4()) for _ in range(count)]
        with closing(sqlite3.connect(self.root / "dispatch/state.sqlite3")) as db, db:
            db.executemany(
                "INSERT INTO controls(request,binding,destination,operation,rate,state) VALUES (?,?,?,'stop',NULL,'complete')",
                [
                    (request, self.binding.encode(), self.destination.encode())
                    for request in requests
                ],
            )
        return requests

    def history(self) -> list[str]:
        with closing(sqlite3.connect(self.root / "dispatch/state.sqlite3")) as db:
            rows = db.execute("SELECT request FROM controls ORDER BY rowid").fetchall()
        return [str(row[0]) for row in rows]

    def sent(self) -> int:
        return len([call for call in self.calls if call.startswith("control/")])

    def exchange(self, args: list[str], data: bytes, limit: int) -> bytes:
        paths = {"stop": "stop", "start": "start", "setDownloadLimit": "set_rate"}
        match = re.search(rb"/torrents/(stop|start|setDownloadLimit)\"", data)
        if match is None:
            return super().exchange(args, data, limit)
        operation = paths[match[1].decode()]
        self.calls.append("control/" + operation)
        with closing(sqlite3.connect(self.root / "dispatch/state.sqlite3")) as db:
            assert db.execute(
                "SELECT count(*) FROM controls WHERE state='started'"
            ).fetchone() == (1,)
        body = re.search(r'(?m)^data = "(.*)"$', data.decode())
        assert body is not None
        fields = urllib.parse.parse_qs(body[1])
        assert fields["hashes"] == [self.binding.reference]
        assert set(fields) == (
            {"hashes", "limit"} if operation == "set_rate" else {"hashes"}
        )
        if self.control_failure == "before":
            raise Refusal("synthetic_control_timeout")
        if not self.skip_effect:
            if operation == "set_rate":
                value = int(fields["limit"][0])
                self.info[0]["dl_limit"] = value
                self.properties["dl_limit"] = value
            else:
                self.info[0]["state"] = (
                    "downloading" if operation == "start" else "stoppedDL"
                )
        self.after_command()
        if self.control_failure == "after":
            raise Refusal("synthetic_control_timeout")
        return b"HTTP/1.1 200 OK\r\n\r\n"


def test_real_dispatch_relocation_and_native_rate_start_stop_are_journaled(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    rate_request, start_request, stop_request = (str(uuid4()) for _ in range(3))
    rate = h.native.apply(rate_request, h.binding, h.destination, "set_rate", 800)
    assert json.loads(rate)["info"][0]["dl_limit"] == 800
    assert h.control_state(rate_request) == "complete"
    start = h.native.apply(start_request, h.binding, h.destination, "start")
    assert json.loads(start)["info"][0]["state"] == "downloading"
    assert h.control_state(start_request) == "complete"
    h.info[0].update(downloaded=4, completed=4, progress=1.0)
    h.properties["total_downloaded"] = 4
    h.states = [2]
    observed = json.loads(h.native.observe(h.binding, h.destination))
    assert observed["pieceStates"] == [2]  # Telemetry only; no payload/hash-read claim.
    assert h.payload.stat().st_size == 0
    h.authority = replace(h.authority, vpn_ready=False)
    h.maximum_rate = 0
    stopped = json.loads(h.native.apply(stop_request, h.binding, h.destination, "stop"))
    assert stopped["info"][0]["state"] == "stoppedDL"
    assert stopped["authority"]["vpnReady"] is False
    assert h.control_state(stop_request) == "complete"
    before = len([call for call in h.calls if call.startswith("control/")])
    assert h.fresh_native().apply(
        start_request, h.binding, h.destination, "start"
    ) == h.native.observe(h.binding, h.destination)
    assert len([call for call in h.calls if call.startswith("control/")]) == before


@pytest.mark.parametrize("phase", ["before", "after"])
def test_unknown_control_blocks_replay_and_new_requests_across_restart(
    tmp_path: Path, phase: str
) -> None:
    h = Fixture(tmp_path)
    request = str(uuid4())
    h.control_failure = phase
    with pytest.raises(Refusal):
        h.native.apply(request, h.binding, h.destination, "start")
    assert h.control_state(request) == "started"
    h.control_failure = ""
    assert h.fresh_native().observe(h.binding, h.destination)
    assert h.control_state(request) == "started"
    for repeated in (request, str(uuid4())):
        native_control = h.fresh_native()
        with pytest.raises(Refusal, match="recovery_required"):
            native_control.apply(repeated, h.binding, h.destination, "start")
    assert h.calls.count("control/start") == 1
    journal = DispatchJournal(h.root, lambda _binding: True)
    with pytest.raises(Refusal, match="control_unsettled"):
        journal.dispatch(
            h.binding,
            lambda _dispatch: pytest.fail("must not write"),
            lambda: True,
            permit=lambda: True,
        )
    h.authority = replace(h.authority, payload_writes_blocked=True)
    with pytest.raises(Refusal, match="relocation_original_unconfirmed"):
        h.relocator.relocate(h.binding, h.destination)


def test_missing_foreground_state_settlement_stays_pending_with_bounded_poll(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    request = str(uuid4())
    h.skip_effect = True
    with pytest.raises(Refusal, match="readback_unconfirmed"):
        h.native.apply(request, h.binding, h.destination, "start")
    assert h.elapsed == pytest.approx(0.4)
    assert h.control_state(request) == "started"
    assert h.calls.count("control/start") == 1
    h.info[0]["state"] = "downloading"
    native_control = h.fresh_native()
    with pytest.raises(Refusal, match="recovery_required"):
        native_control.apply(request, h.binding, h.destination, "start")


@pytest.mark.parametrize(
    "change",
    [
        "view",
        "readonly",
        "credentials",
        "source",
        "rate",
        "expired",
        "permit",
        "install",
    ],
)
def test_independent_authority_rejection_happens_before_wire_or_intent(
    tmp_path: Path, change: str
) -> None:
    h = Fixture(tmp_path)
    request = str(uuid4())
    if change == "view":
        h.view_qualified = False
    elif change == "readonly":
        h.authority = replace(h.authority, payload_writes_blocked=True)
    elif change == "credentials":
        h.authority = replace(h.authority, credentials_current=False)
    elif change == "source":
        h.authority = replace(h.authority, source_policy_enforced=False)
    elif change == "rate":
        h.maximum_rate = -1
    elif change == "expired":
        h.now += 5001
    elif change == "permit":
        h.allowed = False
    else:
        h.authority = replace(
            h.authority, binding=replace(h.binding, client_id="d" * 64)
        )
    before = len(h.calls)
    with pytest.raises(Refusal):
        h.native.apply(request, h.binding, h.destination, "start")
    assert h.control_state(request) is None
    assert len(h.calls) == before


@pytest.mark.parametrize(
    "change",
    ["vpn", "policy", "unlimited", "over_limit", "sequential", "failed", "command"],
)
def test_start_requires_positive_current_rate_and_unwithdrawn_grant(
    tmp_path: Path, change: str
) -> None:
    h = Fixture(tmp_path)
    request = str(uuid4())
    if change == "vpn":
        h.authority = replace(h.authority, vpn_ready=False)
    elif change == "policy":
        h.authority = replace(h.authority, rate_policy_enforced=False)
    elif change == "unlimited":
        h.info[0]["dl_limit"] = h.properties["dl_limit"] = -1
    elif change == "over_limit":
        h.info[0]["dl_limit"] = h.properties["dl_limit"] = 1001
    elif change == "sequential":
        h.info[0]["seq_dl"] = False
    elif change == "failed":
        h.info[0]["state"] = "error"
    else:
        h.command_allowed = False
    with pytest.raises(Refusal, match="grant_unqualified"):
        h.native.apply(request, h.binding, h.destination, "start")
    assert h.control_state(request) is None
    assert "control/start" not in h.calls


def test_lost_authority_after_foreground_success_does_not_finalize_intent(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    request = str(uuid4())
    h.after_command = lambda: setattr(h, "view_qualified", False)
    with pytest.raises(Refusal):
        h.native.apply(request, h.binding, h.destination, "start")
    assert h.control_state(request) == "started"
    h.view_qualified = True
    native_control = h.fresh_native()
    with pytest.raises(Refusal, match="recovery_required"):
        native_control.apply(request, h.binding, h.destination, "start")


def test_retained_unused_permit_is_revoked_after_failed_wire(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    retained: list[Callable[[], bool]] = []

    def delayed(
        _client: PrivateClientSession,
        _operation: str,
        _reference: str,
        permit: Callable[[], bool],
        *,
        rate: int | None = None,
    ) -> ControlWireReceipt:
        retained.append(permit)
        raise Refusal("synthetic_delayed_control")

    monkeypatch.setattr(PrivateClientSession, "control", delayed)
    request = str(uuid4())
    with pytest.raises(Refusal):
        h.native.apply(request, h.binding, h.destination, "start")
    assert len(retained) == 1
    assert retained[0]() is False
    assert h.control_state(request) == "started"


@pytest.mark.parametrize(
    "change",
    ["path", "hash", "file", "layout", "piece", "progress", "moving", "foreign"],
)
def test_transfer_readback_rejects_foreign_or_malformed_job_without_intent(
    tmp_path: Path, change: str
) -> None:
    h = Fixture(tmp_path)
    request = str(uuid4())
    if change == "path":
        h.info[0]["save_path"] = "/data/" + str(uuid4())
    elif change == "hash":
        h.info[0]["infohash_v1"] = "d" * 40
    elif change == "file":
        h.files[0]["size"] = 5
    elif change == "layout":
        h.hashes = ["d" * 40]
    elif change == "piece":
        h.states = [3]
    elif change == "progress":
        h.info[0]["progress"] = 1.1
    elif change == "moving":
        h.info[0]["state"] = "moving"
    else:
        h.info.append(h.row("d" * 40, str(uuid4()), "payload"))
    with pytest.raises(Refusal):
        h.native.apply(request, h.binding, h.destination, "start")
    assert h.control_state(request) is None
    assert "control/start" not in h.calls


def test_completed_request_cannot_be_rebound_or_changed_to_another_rate(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    request = str(uuid4())
    h.native.apply(request, h.binding, h.destination, "set_rate", 800)
    with pytest.raises(Refusal, match="recovery_required"):
        h.native.apply(request, h.binding, h.destination, "set_rate", 900)
    assert h.calls.count("control/set_rate") == 1


def test_stopped_registration_path_still_refuses_running_or_progressed_jobs(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.native.apply(str(uuid4()), h.binding, h.destination, "start")
    h.authority = replace(h.authority, payload_writes_blocked=True)
    with pytest.raises(Refusal, match="registration_not_stopped"):
        h.relocator.relocate(h.binding, h.destination)
    h.info[0].update(state="stoppedDL", downloaded=4, completed=4, progress=1.0)
    h.properties["total_downloaded"] = 4
    h.states = [2]
    with pytest.raises(Refusal, match="registration_payload_progress"):
        h.relocator.relocate(h.binding, h.destination)


@pytest.mark.parametrize("denial", ["withdrawn", "reused"])
def test_withdrawn_or_reused_grant_cannot_be_forged_into_a_foreground_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, denial: str
) -> None:
    h = Fixture(tmp_path)
    retained: list[Callable[[], bool]] = []

    def denied(
        client: PrivateClientSession,
        operation: str,
        reference: str,
        permit: Callable[[], bool],
        *,
        rate: int | None = None,
    ) -> ControlWireReceipt:
        if denial == "withdrawn":
            h.command_allowed = False
        else:
            assert permit() is True
        retained.append(permit)
        assert permit() is False
        # A faulty boundary ignoring denial cannot acknowledge a withdrawn/reused grant.
        return ControlWireReceipt(client.container_id, "start", reference, rate, permit)

    monkeypatch.setattr(PrivateClientSession, "control", denied)
    request = str(uuid4())
    with pytest.raises(Refusal, match="control_wire_unconfirmed"):
        h.native.apply(request, h.binding, h.destination, "start")
    assert h.control_state(request) == "started"
    assert retained[0]() is False
    assert "control/start" not in h.calls


@pytest.mark.parametrize("kind", ["missing", "foreign-client", "foreign-generation"])
def test_native_writes_require_exact_completed_promotion(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    with closing(sqlite3.connect(h.root / "dispatch/state.sqlite3")) as db:
        if kind == "missing":
            db.execute("DELETE FROM promotions")
        elif kind == "foreign-client":
            db.execute("UPDATE promotions SET client=?", ("e" * 64,))
        else:
            db.execute("UPDATE promotions SET destination='foreign-generation'")
        db.commit()
    request = str(uuid4())
    with pytest.raises(Refusal, match="control_promotion_unqualified"):
        h.native.apply(request, h.binding, h.destination, "start")
    assert h.control_state(request) is None
    assert "control/start" not in h.calls


@pytest.mark.parametrize("value", [None, 0, -1, 1, 16384.0, 16385])
def test_upload_limit_drift_blocks_start_but_permits_stop(
    tmp_path: Path, value: object
) -> None:
    h = Fixture(tmp_path)
    h.properties["up_limit"] = value
    assert (
        json.loads(h.native.observe(h.binding, h.destination))["authority"][
            "ratePolicyEnforced"
        ]
        is False
    )
    with pytest.raises(Refusal, match="control_grant_unqualified"):
        h.native.apply(str(uuid4()), h.binding, h.destination, "start")
    assert "control/start" not in h.calls
    h.info[0]["state"] = "downloading"
    with pytest.raises(Refusal, match="control_supervision_withdrawn"):
        h.native.supervise(h.binding, h.destination)
    h.native.apply(str(uuid4()), h.binding, h.destination, "stop")
    assert h.calls.count("control/stop") == 1


def test_upload_limit_lost_after_start_never_confirms_command(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    request = str(uuid4())

    def lose_upload_limit() -> None:
        del h.info[0]["up_limit"]

    h.after_command = lose_upload_limit
    with pytest.raises(Refusal, match="control_readback_unconfirmed"):
        h.native.apply(request, h.binding, h.destination, "start")
    assert h.control_state(request) == "started"
    assert h.calls.count("control/start") == 1


# --- Command history (#614) --------------------------------------------------


def test_full_history_never_blocks_a_command(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    old = h.finished_commands(1024)
    rate, start, stop = (str(uuid4()) for _ in range(3))
    h.native.apply(rate, h.binding, h.destination, "set_rate", 800)
    assert h.history() == [*old[-KEPT_COMMANDS:], rate]
    h.native.apply(start, h.binding, h.destination, "start")
    h.native.apply(stop, h.binding, h.destination, "stop")
    kept = [*old[-(KEPT_COMMANDS - 2) :], rate, start, stop]
    assert h.history() == kept
    assert h.info[0]["state"] == "stoppedDL"
    sent = h.sent()
    h.native.apply(start, h.binding, h.destination, "start")
    assert h.sent() == sent
    assert h.history() == kept


@pytest.mark.parametrize("extra", [0, 1])
def test_history_keeps_the_last_finished_commands_and_the_new_one(
    tmp_path: Path, extra: int
) -> None:
    h = Fixture(tmp_path)
    old = h.finished_commands(KEPT_COMMANDS + extra)
    request = str(uuid4())
    h.native.apply(request, h.binding, h.destination, "stop")
    assert h.history() == [*old[extra:], request]


@pytest.mark.parametrize(
    ("case", "reason"),
    [("uncertain", "recovery_required"), ("grant", "grant_unqualified")],
)
def test_refused_command_removes_nothing_from_a_full_history(
    tmp_path: Path, case: str, reason: str
) -> None:
    h = Fixture(tmp_path)
    if case == "uncertain":
        h.control_failure = "after"
        with pytest.raises(Refusal):
            h.native.apply(str(uuid4()), h.binding, h.destination, "start")
        h.control_failure = ""
    else:
        h.command_allowed = False
    h.finished_commands(1024)
    before, sent = h.history(), h.sent()
    native_control = h.fresh_native()
    with pytest.raises(Refusal, match=reason):
        native_control.apply(str(uuid4()), h.binding, h.destination, "stop")
    assert h.history() == before
    assert h.sent() == sent


def test_removal_is_undone_when_the_new_command_is_not_recorded(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    old = h.finished_commands(1024)
    with closing(sqlite3.connect(h.root / "dispatch/state.sqlite3")) as db, db:
        db.execute(
            "CREATE TRIGGER refused BEFORE INSERT ON controls BEGIN SELECT RAISE(ABORT, 'synthetic'); END"
        )
    with pytest.raises(Refusal, match="control_state_unavailable"):
        h.native.apply(str(uuid4()), h.binding, h.destination, "stop")
    assert h.history() == old
    assert h.sent() == 0
    with closing(sqlite3.connect(h.root / "dispatch/state.sqlite3")) as db, db:
        db.execute("DROP TRIGGER refused")
    request = str(uuid4())
    h.fresh_native().apply(request, h.binding, h.destination, "stop")
    assert h.history() == [*old[-KEPT_COMMANDS:], request]
