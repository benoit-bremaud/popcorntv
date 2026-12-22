"""Exercise object tombstones with real lifecycle/private SQLite and doubled daemon/kernel edges."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import local_retrieval as runtime
import pytest
from retrieval_config import Refusal
from retrieval_dispatch import DispatchJournal
from retrieval_removal import WriterDaemonIdentity
from retrieval_writer import WriterAnchor, WriterObjectRetiredObservation
from test_retrieval_launch import Fixture as LaunchFixture


class Fixture(LaunchFixture):
    """The actual journal/retirement code consumes synthetic foreground results and events."""

    def __init__(self, base: Path) -> None:
        self.present = True
        self.remove_failure = ""
        self.remove_allowed = True
        self.destroy_events: list[dict[str, object]] = []
        self.event_override: str | None = None
        self.after_remove: Callable[[], None] = lambda: None
        self.on_remove_permit: Callable[[], None] = lambda: None
        super().__init__(base)

    def removal(self) -> tuple[object, ...]:
        with closing(sqlite3.connect(self.database)) as db:
            row = db.execute(
                "SELECT state,removal_requested_ns,removal_daemon_id,removal_daemon_version,removal_evidence,removal_event_ns,removal_fingerprint FROM writer_fences WHERE client=?",
                (self.client,),
            ).fetchone()
        assert row is not None
        return tuple(row)

    def destroy(self) -> dict[str, object]:
        requested: object = self.removal()[1]
        assert type(requested) is int
        stamp = requested + 123
        return {
            "Type": "container",
            "Action": "destroy",
            "scope": "local",
            "time": stamp // 1_000_000_000,
            "timeNano": stamp,
            "Actor": {
                "ID": self.client,
                "Attributes": {
                    "org.popcorntv.retrieval": self.anchor.installation_id,
                    "com.docker.compose.project": "pctv-retrieval-"
                    + self.anchor.installation_id,
                    "com.docker.compose.service": "client",
                    "name": "pctv-retrieval-" + self.anchor.installation_id + "-client",
                    "image": self.anchor.client_image,
                },
            },
        }

    def exchange(self, args: list[str], data: bytes, limit: int) -> bytes:
        if args[:2] == ["docker", "inspect"] and not self.present:
            self.calls.append(args)
            raise Refusal("synthetic_no_such_container")
        if args[:2] == ["docker", "events"]:
            self.calls.append(args)
            assert args[2] == "--since"
            assert "--until" in args
            assert args[-2:] == ["--format", "{{json .}}"]
            assert "type=container" in args
            assert "event=destroy" in args
            assert "container=" + self.client in args
            assert data == b""
            assert limit == 1024 * 1024
            return (
                self.event_override
                if self.event_override is not None
                else "\n".join(json.dumps(event) for event in self.destroy_events)
            ).encode()
        if args[:2] != ["docker", "rm"]:
            return super().exchange(args, data, limit)
        assert args == [
            "docker",
            "rm",
            self.client,
        ]  # No force, volume deletion or mutable name.
        assert data == b""
        assert limit == 1024 * 1024
        self.calls.append(args)
        assert self.removal()[0] == "retiring"
        assert type(self.removal()[1]) is int
        if not self.present:
            raise Refusal("synthetic_no_such_container")
        if self.view.client_state["Running"]:
            raise Refusal("synthetic_running_conflict")
        if self.remove_failure == "before":
            raise Refusal("synthetic_remove_unknown")
        self.present = False
        self.destroy_events.append(self.destroy())
        self.after_remove()
        if self.remove_failure == "after":
            raise Refusal("synthetic_remove_unknown")
        return b"Foreground removal complete\n"

    def permit_remove(self, anchor: WriterAnchor, daemon: WriterDaemonIdentity) -> bool:
        assert anchor == self.anchor
        assert daemon.identifier == self.daemon["ID"]
        assert daemon.version == self.daemon["ServerVersion"]
        self.on_remove_permit()
        return self.remove_allowed

    def retire(self) -> WriterObjectRetiredObservation:
        return self.service.retire_object(self.client, permit_remove=self.permit_remove)

    def uncertain(self) -> None:
        self.start_failure = "after"
        with pytest.raises(Refusal, match="synthetic_start_timeout"):
            self.launch()
        assert self.record()[0:2] == ("fencing", "uncertain")


def test_foreground_retirement_closes_uncertain_launch_but_not_registration(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.uncertain()
    h.pending()
    keep = h.root / "transfer/downloads/keep"
    keep.write_bytes(b"retained data")
    result = h.retire()
    assert result.anchor == h.anchor
    assert result.evidence.kind == "foreground"
    assert h.record()[0:2] == ("retired", "uncertain")
    assert keep.read_bytes() == b"retained data"
    assert h.settings.exists()
    assert h.count("rm") == 1
    assert not h.present
    assert h.service.pending() is None
    assert DispatchJournal(h.root, lambda _binding: True).pending() == h.view.binding
    with pytest.raises(Refusal, match="writer_launch_unsettled"):
        h.launch()


def test_retired_reobservation_uses_durable_evidence_without_inspect_or_mutation(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    result = h.retire()
    h.destroy_events.clear()  # Event retention is not needed after the positive receipt committed.
    h.service = h.fresh_service()
    before = len(h.calls)
    assert h.service.observe_retired(h.client, permit_remove=h.permit_remove) == result
    with runtime.locked(h.root):
        assert (
            h.service.observe_retired_locked(h.client, permit_remove=h.permit_remove)
            == result
        )
    assert h.retire() == result
    assert all(
        args[:2]
        not in (
            ["docker", "inspect"],
            ["docker", "rm"],
            ["docker", "stop"],
            ["docker", "events"],
        )
        for args in h.calls[before:]
    )


def test_lost_remove_reply_recovers_from_matching_positive_event_without_repeat_remove(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.uncertain()
    h.remove_failure = "after"
    with pytest.raises(Refusal, match="synthetic_remove_unknown"):
        h.retire()
    assert h.removal()[0] == "retiring"
    assert not h.present
    h.service = h.fresh_service()
    result = h.retire()
    assert result.evidence.kind == "event"
    assert result.evidence.event_ns is not None
    assert h.count("rm") == 1
    assert h.record()[0:2] == ("retired", "uncertain")


def test_failed_remove_before_effect_can_retry_only_the_same_existing_object(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.remove_failure = "before"
    with pytest.raises(Refusal):
        h.retire()
    requested = h.removal()[1]
    h.remove_failure = ""
    assert h.retire().evidence.kind == "foreground"
    assert h.removal()[1] == requested
    assert h.count("rm") == 2
    assert all(
        args == ["docker", "rm", h.client]
        for args in h.calls
        if args[:2] == ["docker", "rm"]
    )


def test_missing_object_and_missing_event_never_become_success(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.remove_failure = "after"
    with pytest.raises(Refusal):
        h.retire()
    h.destroy_events.clear()
    with pytest.raises(Refusal, match="synthetic_no_such_container"):
        h.retire()
    assert h.removal()[0] == "retiring"
    assert h.count("rm") == 1


def test_late_start_winning_before_nonforce_remove_leaves_intent_unresolved(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.start_failure = "before"
    with pytest.raises(Refusal, match="synthetic_start_timeout"):
        h.launch()
    original = h.exchange

    def race(args: list[str], data: bytes, limit: int) -> bytes:
        if args[:2] == ["docker", "rm"]:
            h.running(record_settled=False)
        return original(args, data, limit)

    h.service = type(h.service)(
        h.root,
        lambda _client: True,
        execute=race,
        proc=h.view.proc,
        cgroups=h.cgroups,
        descriptor_stat=h.kernel_stat,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
        sleep=h.sleep,
    )
    with pytest.raises(Refusal, match="synthetic_running_conflict"):
        h.retire()
    assert h.removal()[0] == "retiring"
    assert h.present


@pytest.mark.parametrize(
    "kind", ["foreign-event", "old-event", "future-event", "duplicate-events"]
)
def test_bad_event_cannot_recover_unknown_removal(tmp_path: Path, kind: str) -> None:
    h = Fixture(tmp_path)
    h.remove_failure = "after"
    with pytest.raises(Refusal):
        h.retire()
    event = h.destroy_events[0]
    if kind == "foreign-event":
        event["Actor"] = {"ID": "e" * 64}
    elif kind == "old-event":
        requested = h.removal()[1]
        assert type(requested) is int
        event["timeNano"] = requested - 1
        event["time"] = (requested - 1) // 1_000_000_000
    elif kind == "future-event":
        event["timeNano"] = (h.now + 2) * 1_000_000
    else:
        h.destroy_events.append(dict(event))
    with pytest.raises(Refusal):
        h.retire()
    assert h.removal()[0] == "retiring"
    assert h.count("rm") == 1


@pytest.mark.parametrize(
    "kind", ["live-child", "replaced-parent", "new-boot", "daemon-version"]
)
def test_changed_post_removal_scope_never_publishes_retirement(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)

    def change() -> None:
        if kind == "live-child":
            h.events(True)
        elif kind == "replaced-parent":
            h.parent.rename(h.parent.with_name("retained-parent"))
            h.parent.mkdir(mode=0o755)
            (h.parent / "cgroup.type").write_text("domain\n")
            h.events(False)
        elif kind == "new-boot":
            h.boot.write_text(str(uuid4()))
        else:
            h.daemon["ServerVersion"] = "synthetic-2"

    h.after_remove = change
    with pytest.raises(Refusal):
        h.retire()
    assert h.removal()[0] == "retiring"
    assert h.count("rm") == 1
    if kind == "live-child":
        h.events(False)
        assert h.retire().evidence.kind == "event"
        assert h.count("rm") == 1


def test_removal_requires_its_separate_current_permission(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.remove_allowed = False
    with pytest.raises(Refusal, match="writer_removal_unqualified"):
        h.retire()
    assert h.state() == "prepared"
    assert h.count("rm") == h.count("stop") == 0


def test_changed_daemon_is_not_adopted_for_retirement(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.daemon["ID"] = "other-daemon"
    with pytest.raises(Refusal, match="writer_daemon_changed"):
        h.retire()
    assert h.count("rm") == h.count("stop") == 0


def test_birth_image_remains_withdrawable_after_a_reviewed_pin_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    image = h.anchor.client_image
    monkeypatch.setattr(
        runtime, "native_retrieval_images", lambda: {"client": "sha256:" + "d" * 64}
    )
    assert h.retire().anchor.client_image == image


def test_retirement_evidence_corruption_refuses_reobservation(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.retire()
    with closing(sqlite3.connect(h.database)) as db:
        db.execute(
            "UPDATE writer_fences SET removal_fingerprint=? WHERE client=?",
            ("a" * 64, h.client),
        )
        db.commit()
    with pytest.raises(Refusal, match="writer_removal_history_invalid"):
        h.service.observe_retired(h.client, permit_remove=h.permit_remove)
