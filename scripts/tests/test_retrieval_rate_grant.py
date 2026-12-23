"""Exercise actual finite grant rows, source descriptors and native control over synthetic IO."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from retrieval_config import Refusal
from retrieval_control import NativeControlAuthority, NativeTransferController
from retrieval_rate_grant import NativeRateGrantInspector
from test_retrieval_control import Fixture


def inspector(h: Fixture) -> NativeRateGrantInspector:
    return NativeRateGrantInspector(
        h.source, 1000, now=lambda: h.now, monotonic=lambda: h.elapsed
    )


def grant(
    h: Fixture, maximum: int = 500, wanted: int = 500, state: str = "pending"
) -> None:
    with closing(sqlite3.connect(h.app_database)) as db:
        target = db.execute(
            "SELECT target_id FROM preparation_attempts WHERE id=?",
            (h.binding.attempt_id,),
        ).fetchone()[0]
        epoch = db.execute("SELECT epoch FROM retrieval_cache_runtime").fetchone()[0]
        db.execute(
            "INSERT OR REPLACE INTO retrieval_rate_grants(generation_id,target_id,epoch,token,issued_at_ms,expires_at_ms,maximum_rate,wanted_rate,state) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                h.destination.generation_id,
                target,
                epoch,
                str(uuid4()),
                h.now,
                h.now + 30_000,
                maximum,
                wanted,
                state,
            ),
        )
        db.commit()


def change(h: Fixture, sql: str) -> None:
    with closing(sqlite3.connect(h.app_database)) as db:
        db.execute(sql)
        db.commit()


def native(h: Fixture, reader: NativeRateGrantInspector) -> NativeTransferController:
    return NativeTransferController(
        h.root,
        lambda _binding, _destination: NativeControlAuthority(
            replace(h.authority, observed_at_ms=h.now), h.view_qualified, h.maximum_rate
        ),
        lambda: "synthetic-password",
        lambda *_: h.allowed,
        source=h.source,
        grants=reader,
        execute=h.exchange,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
        sleep=h.sleep,
    )


def test_missing_and_expired_rows_grant_no_start_rate(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    reader = inspector(h)
    assert reader.observe_locked(h.binding, h.destination).maximum_rate == 0
    grant(h)
    assert reader.observe_locked(h.binding, h.destination).maximum_rate == 500
    h.now += 30_000
    assert reader.observe_locked(h.binding, h.destination).maximum_rate == 0


def test_actual_native_rate_start_and_supervision_require_a_current_finite_grant(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    reader = inspector(h)
    controller = native(h, reader)
    with pytest.raises(Refusal):
        controller.apply(str(uuid4()), h.binding, h.destination, "set_rate", 500)
    assert not any(call.startswith("control/") for call in h.calls)
    grant(h)
    controller.apply(str(uuid4()), h.binding, h.destination, "set_rate", 500)
    controller.apply(str(uuid4()), h.binding, h.destination, "start")
    assert h.calls.count("control/start") == 1
    controller.supervise(h.binding, h.destination)
    h.now += 30_000
    with pytest.raises(Refusal, match="supervision_withdrawn"):
        controller.supervise(h.binding, h.destination)
    controller.apply(str(uuid4()), h.binding, h.destination, "stop")
    assert h.calls.count("control/stop") == 1


def test_pending_reduction_retains_observed_cap_but_never_authorizes_old_rate_restart(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    reader = inspector(h)
    grant(h, maximum=500, wanted=100)
    h.info[0]["dl_limit"] = h.properties["dl_limit"] = 500
    assert reader.observe_locked(h.binding, h.destination).maximum_rate == 500
    controller = native(h, reader)
    with pytest.raises(Refusal, match="rate_grant_unqualified"):
        controller.apply(str(uuid4()), h.binding, h.destination, "start")
    controller.apply(str(uuid4()), h.binding, h.destination, "set_rate", 100)
    controller.apply(str(uuid4()), h.binding, h.destination, "start")
    assert h.calls.count("control/start") == 1


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE retrieval_rate_grants SET target_id='11111111-1111-4111-8111-111111111111'",
        "UPDATE retrieval_rate_grants SET token='invalid'",
        "UPDATE retrieval_rate_grants SET issued_at_ms=1000001,expires_at_ms=1030001",
        "UPDATE retrieval_rate_grants SET maximum_rate=1001,wanted_rate=1001",
        "UPDATE retrieval_rate_grants SET state='confirmed',maximum_rate=600",
        "DELETE FROM retrieval_cache_writers",
    ],
)
def test_invalid_or_foreign_grant_never_qualifies(tmp_path: Path, sql: str) -> None:
    h = Fixture(tmp_path)
    grant(h)
    change(h, sql)
    observer = inspector(h)
    with pytest.raises(Refusal):
        observer.observe_locked(h.binding, h.destination)


def restart(h: Fixture) -> None:
    """A new server epoch that has taken the generation back, with the earlier grant kept."""
    epoch = str(uuid4())
    change(h, f"UPDATE retrieval_cache_runtime SET epoch='{epoch}'")
    change(h, f"UPDATE retrieval_cache_generations SET reconciled_epoch='{epoch}'")


def ledger(h: Fixture) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(h.app_database)) as db:
        return db.execute("SELECT * FROM retrieval_rate_grants").fetchall()


@pytest.mark.parametrize("state", ["confirmed", "pending"])
def test_after_a_restart_the_running_transfer_can_only_be_stopped(
    tmp_path: Path, state: str
) -> None:
    h = Fixture(tmp_path)
    controller = native(h, inspector(h))
    grant(h, state=state)
    controller.apply(str(uuid4()), h.binding, h.destination, "set_rate", 500)
    controller.apply(str(uuid4()), h.binding, h.destination, "start")
    before = ledger(h)
    restart(h)
    # The one-second supervision must not withdraw the client before the stop arrives.
    controller.supervise(h.binding, h.destination)
    controller.observe(h.binding, h.destination)
    with pytest.raises(Refusal, match="rate_grant_unqualified"):
        controller.apply(str(uuid4()), h.binding, h.destination, "start")
    with pytest.raises(Refusal, match="rate_grant_unqualified"):
        controller.apply(str(uuid4()), h.binding, h.destination, "set_rate", 500)
    packet = controller.apply(str(uuid4()), h.binding, h.destination, "stop")
    assert json.loads(packet)["info"][0]["state"] == "stoppedDL"
    controller.supervise(h.binding, h.destination)
    with pytest.raises(Refusal, match="rate_grant_unqualified"):
        controller.apply(str(uuid4()), h.binding, h.destination, "start")
    assert [c for c in h.calls if c.startswith("control/")] == [
        "control/set_rate",
        "control/start",
        "control/stop",
    ]
    assert ledger(h) == before


def test_an_earlier_grant_ends_at_its_own_expiry(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    controller = native(h, inspector(h))
    grant(h, state="confirmed")
    controller.apply(str(uuid4()), h.binding, h.destination, "set_rate", 500)
    controller.apply(str(uuid4()), h.binding, h.destination, "start")
    restart(h)
    h.now += 29_999
    controller.supervise(h.binding, h.destination)
    h.now += 1
    with pytest.raises(Refusal, match="supervision_withdrawn"):
        controller.supervise(h.binding, h.destination)
    # Reading and stopping stay possible for the exact transfer.
    controller.observe(h.binding, h.destination)
    controller.apply(str(uuid4()), h.binding, h.destination, "stop")
    assert h.calls.count("control/stop") == 1


def test_a_generation_not_taken_back_after_a_restart_refuses_even_a_stop(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    controller = native(h, inspector(h))
    grant(h)
    change(h, f"UPDATE retrieval_cache_runtime SET epoch='{uuid4()}'")
    change(h, "UPDATE retrieval_cache_generations SET reconciled_epoch=NULL")
    with pytest.raises(Refusal):
        controller.supervise(h.binding, h.destination)
    with pytest.raises(Refusal):
        controller.apply(str(uuid4()), h.binding, h.destination, "stop")
    assert not any(call.startswith("control/") for call in h.calls)


def test_sum_of_grants_includes_expired_unconfirmed_bounds(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    grant(h, maximum=600, wanted=600)
    with closing(sqlite3.connect(h.app_database)) as db:
        row = db.execute("SELECT target_id,epoch FROM retrieval_rate_grants").fetchone()
        db.execute(
            "INSERT INTO retrieval_rate_grants(generation_id,target_id,epoch,token,issued_at_ms,expires_at_ms,maximum_rate,wanted_rate,state) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                str(uuid4()),
                row[0],
                row[1],
                str(uuid4()),
                h.now - 30_000,
                h.now,
                500,
                500,
                "pending",
            ),
        )
        db.commit()
    observer = inspector(h)
    with pytest.raises(Refusal, match="budget"):
        observer.observe_locked(h.binding, h.destination)


def test_no_live_pin_cannot_authorize_new_native_writes(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    grant(h)
    change(h, "DELETE FROM retrieval_cache_pins")
    reader = inspector(h)
    assert reader.observe_locked(h.binding, h.destination).maximum_rate == 500
    assert not reader.permits_locked(h.binding, h.destination, "set_rate", 500, 1)


def test_expiry_during_readback_prevents_a_native_start(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    grant(h)
    h.info[0]["dl_limit"] = h.properties["dl_limit"] = 500

    def expire(operation: str) -> None:
        if operation == "torrents/pieceStates":
            h.now += 30_000

    h.after_read = expire
    subject = native(h, inspector(h))
    identity = str(uuid4())
    with pytest.raises(Refusal):
        subject.apply(identity, h.binding, h.destination, "start")
    assert "control/start" not in h.calls
