"""Exercise durable writer retirement with real private SQLite/files and synthetic kernel/Docker."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import local_retrieval as runtime
import pytest
from retrieval_config import Refusal
from retrieval_dispatch import DispatchJournal, initialize_dispatch_journal
from retrieval_view import GuardedClientProfile
from retrieval_writer import WriterAnchor, WriterExitObservation, WriterLifecycle
from test_retrieval_view import Fixture as ViewFixture


class Fixture:
    """Reuse actual profile validation; substitute only Docker, kernel metadata and clocks."""

    def __init__(self, base: Path) -> None:
        self.view = ViewFixture(base)
        self.root, self.client = self.view.root, self.view.binding.client_id
        self.cgroups = base / "cgroups"
        self.cgroups.mkdir()
        self.path = (
            "/pctv-writer-" + self.view.binding.installation_id + "-" + str(uuid4())
        )
        self.parent = self.cgroups / self.path.removeprefix("/")
        self.parent.mkdir(mode=0o755)
        (self.parent / "cgroup.type").write_text("domain\n")
        self.events(False)
        self.boot = self.view.proc / "sys/kernel/random/boot_id"
        self.boot.parent.mkdir(parents=True)
        self.boot.write_text(str(uuid4()) + "\n")
        self.view.client_state.update(
            Status="created", Running=False, Pid=0, StartedAt="0001-01-01T00:00:00Z"
        )
        self.view.client["RestartCount"] = 0
        self.view.client["ExecIDs"] = []
        self.view.client_host.update(
            CgroupParent=self.path,
            CgroupnsMode="private",
            RestartPolicy={"Name": "no", "MaximumRetryCount": 0},
        )
        self.daemon = {"ID": "test-daemon", "ServerVersion": "synthetic-1"}
        self.allowed = True
        self.now, self.elapsed = 1_000_000, 0.0
        self.calls: list[list[str]] = []
        self.inspections = 0
        self.stop_failure = ""
        self.live_child = False
        self.on_inspect: Callable[[int], None] = lambda _count: None
        self.after_stop: Callable[[], None] = lambda: None
        initialize_dispatch_journal(self.root, lambda: True)
        self.service = self.fresh_service()

    def fresh_service(
        self, guarded_profile: GuardedClientProfile | None = None
    ) -> WriterLifecycle:
        return WriterLifecycle(
            self.root,
            lambda client: self.allowed and client == self.client,
            execute=self.exchange,
            proc=self.view.proc,
            cgroups=self.cgroups,
            descriptor_stat=self.kernel_stat,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
            sleep=self.sleep,
            guarded_profile=guarded_profile,
        )

    def kernel_stat(self, fd: int) -> os.stat_result:
        raw = os.fstat(fd)
        # A temporary ordinary directory substitutes for a root-owned cgroupfs directory.
        return os.stat_result(
            (
                raw.st_mode,
                raw.st_ino,
                raw.st_dev,
                raw.st_nlink,
                0,
                raw.st_gid,
                raw.st_size,
                raw.st_atime,
                raw.st_mtime,
                raw.st_ctime,
            )
        )

    def sleep(self, seconds: float) -> None:
        self.elapsed += seconds

    def events(self, populated: bool) -> None:
        (self.parent / "cgroup.events").write_text(
            f"populated {int(populated)}\nfrozen 0\n"
        )

    def running(self, *, record_settled: bool = True) -> None:
        self.view.client_state.update(
            Status="running", Running=True, Pid=101, StartedAt="2026-12-09T01:00:00Z"
        )
        (self.view.proc / "101/cgroup").write_text(
            "0::" + self.path + "/docker-" + self.client + ".scope\n"
        )
        self.events(True)
        if record_settled and self.state() is not None:
            with closing(sqlite3.connect(self.database)) as db:
                db.execute(
                    "UPDATE writer_fences SET state='running',launch_state='settled',launch_pid=101,launch_ticks=42 WHERE client=?",
                    (self.client,),
                )
                db.commit()

    @property
    def database(self) -> Path:
        return self.root / "dispatch/state.sqlite3"

    def state(self) -> str | None:
        with closing(sqlite3.connect(self.database)) as db:
            row = db.execute(
                "SELECT state FROM writer_fences WHERE client=?", (self.client,)
            ).fetchone()
        value: object = row[0] if row is not None else None
        if value is not None and not isinstance(value, str):
            pytest.fail("Unexpected fixture state type")
        return value

    def pending(self) -> None:
        with closing(sqlite3.connect(self.database)) as db:
            db.execute(
                "INSERT INTO dispatches(attempt,binding,state) VALUES (?,?,'started')",
                (self.view.binding.attempt_id, self.view.binding.encode()),
            )
            db.commit()

    def exchange(self, args: list[str], data: bytes, limit: int) -> bytes:
        assert data == b""
        assert limit == 1024 * 1024
        self.calls.append(args)
        if args[:2] == ["docker", "info"]:
            assert args == ["docker", "info", "--format", "{{json .}}"]
            return json.dumps(self.daemon).encode()
        if args[0] == "findmnt":
            assert args == [
                "findmnt",
                "--json",
                "--target",
                str(self.parent),
                "--output",
                "TARGET,FSTYPE,FSROOT,MAJ:MIN",
            ]
            dev = self.parent.stat().st_dev
            return json.dumps(
                {
                    "filesystems": [
                        {
                            "target": str(self.cgroups),
                            "fstype": "cgroup2",
                            "fsroot": "/",
                            "maj:min": f"{os.major(dev)}:{os.minor(dev)}",
                        }
                    ]
                }
            ).encode()
        if args[:2] == ["docker", "inspect"]:
            assert args == ["docker", "inspect", self.client]
            self.inspections += 1
            self.on_inspect(self.inspections)
            return json.dumps([self.view.client]).encode()
        assert args == ["docker", "stop", "--time", "5", self.client]
        # A separate connection must observe intent before any external mutation.
        assert self.state() == "fencing"
        if self.stop_failure == "before":
            raise Refusal("synthetic_stop_timeout")
        self.view.client_state.update(Status="exited", Running=False, Pid=0)
        self.events(self.live_child)
        self.after_stop()
        if self.stop_failure == "after":
            raise Refusal("synthetic_stop_timeout")
        return b"CLI receipt is not exit evidence\n"

    def prepare(self) -> WriterAnchor:
        return self.service.prepare(self.client, self.path, self.path)

    def fence(self) -> WriterExitObservation:
        return self.service.fence(self.client)


def test_durable_birth_and_retirement_never_clear_pending_registration(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    anchor = h.prepare()
    assert h.state() == "prepared"
    assert h.service.pending() == anchor
    assert json.loads(anchor.encode())["client_id"] == h.client
    h.service = (
        h.fresh_service()
    )  # A new controller loads the committed birth identity.
    h.running()
    h.pending()
    proof = h.fence()
    assert proof.anchor == anchor
    assert proof.observed_at_ms == h.now
    assert h.state() == "fenced"
    assert h.service.pending() is None
    journal = DispatchJournal(h.root, lambda _binding: True)
    assert journal.pending() == h.view.binding
    assert journal.receipt(h.view.binding) is None
    stops = [args for args in h.calls if args[:2] == ["docker", "stop"]]
    assert len(stops) == 1
    assert h.fence() == proof
    assert h.service.observe(h.client) == proof
    with runtime.locked(h.root):
        assert h.service.observe_locked(h.client) == proof
    assert len([args for args in h.calls if args[:2] == ["docker", "stop"]]) == 1


@pytest.mark.parametrize(
    "kind",
    [
        "running",
        "old-start-time",
        "restart-count",
        "populated",
        "wrong-parent",
        "restart-policy",
        "cgroup-namespace",
    ],
)
def test_birth_requires_never_started_empty_confined_identity(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    if kind == "running":
        h.running()
    elif kind == "old-start-time":
        h.view.client_state["StartedAt"] = "2026-12-09T01:00:00Z"
    elif kind == "restart-count":
        h.view.client["RestartCount"] = 1
    elif kind == "populated":
        h.events(True)
    elif kind == "wrong-parent":
        h.view.client_host["CgroupParent"] = "/unrelated"
    elif kind == "restart-policy":
        h.view.client_host["RestartPolicy"] = {"Name": "always", "MaximumRetryCount": 0}
    else:
        h.view.client_host["CgroupnsMode"] = "host"
    with pytest.raises(Refusal):
        h.prepare()
    assert h.state() is None
    assert not any(args[:2] == ["docker", "stop"] for args in h.calls)


def test_untracked_client_is_never_adopted_for_retirement(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.running()
    with pytest.raises(Refusal, match="writer_untracked"):
        h.fence()
    assert h.calls == []


def test_restart_discovery_retains_old_anchor_even_after_boot_change(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    anchor = h.prepare()
    h.boot.write_text(str(uuid4()))
    h.service = h.fresh_service()
    before = len(h.calls)
    assert h.service.pending() == anchor
    assert len(h.calls) == before
    with pytest.raises(Refusal, match="writer_boot_changed"):
        h.fence()
    assert h.state() == "prepared"


@pytest.mark.parametrize("when", ["before", "after"])
def test_uncertain_stop_retains_intent_and_recovery_only_targets_the_same_id(
    tmp_path: Path, when: str
) -> None:
    h = Fixture(tmp_path)
    h.prepare()
    h.running()
    h.pending()
    h.stop_failure = when
    with pytest.raises(Refusal, match="synthetic_stop_timeout"):
        h.fence()
    assert h.state() == "fencing"
    with pytest.raises(Refusal, match="writer_exit_unconfirmed"):
        h.service.observe(h.client)
    h.service = h.fresh_service()
    h.stop_failure = ""
    assert h.fence().anchor.client_id == h.client
    assert len([args for args in h.calls if args[:2] == ["docker", "stop"]]) == (
        2 if when == "before" else 1
    )
    assert DispatchJournal(h.root, lambda _binding: True).pending() == h.view.binding


def test_stopped_container_with_live_descendant_never_acknowledges_exit(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.prepare()
    h.running()
    h.live_child = True
    with pytest.raises(Refusal, match="writer_exit_unconfirmed"):
        h.fence()
    assert h.state() == "fencing"
    h.events(False)
    assert h.fence().anchor.client_id == h.client


@pytest.mark.parametrize(
    "kind",
    [
        "missing-parent",
        "replacement-parent",
        "changed-boot",
        "late-exec",
        "permission",
        "deadline",
    ],
)
def test_missing_changed_or_unsettled_evidence_keeps_fencing_intent(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    h.prepare()
    h.running()

    def change() -> None:
        if kind == "missing-parent":
            for path in h.parent.iterdir():
                path.unlink()
            h.parent.rmdir()
        elif kind == "replacement-parent":
            h.parent.rename(h.parent.with_name("retained-old-parent"))
            h.parent.mkdir(mode=0o755)
            (h.parent / "cgroup.type").write_text("domain\n")
            h.events(False)
        elif kind == "changed-boot":
            h.boot.write_text(str(uuid4()))
        elif kind == "late-exec":
            h.view.client["ExecIDs"] = ["unsettled"]
        elif kind == "permission":
            h.allowed = False
        else:
            h.elapsed = 15

    h.after_stop = change
    with pytest.raises(Refusal):
        h.fence()
    assert h.state() == "fencing"


def test_permission_is_rechecked_after_pre_stop_inspection(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.prepare()
    h.running()
    start = h.inspections

    def revoke(count: int) -> None:
        if count == start + 2:
            h.allowed = False

    h.on_inspect = revoke
    with pytest.raises(Refusal, match="writer_permission_unavailable"):
        h.fence()
    assert h.state() == "fencing"
    assert not any(args[:2] == ["docker", "stop"] for args in h.calls)


def test_changed_running_membership_refuses_before_stop(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.prepare()
    h.running()
    (h.view.proc / "101/cgroup").write_text(
        "0::/unrelated/docker-" + h.client + ".scope\n"
    )
    with pytest.raises(Refusal, match="writer_container_confinement"):
        h.fence()
    assert h.state() == "running"
    assert not any(args[:2] == ["docker", "stop"] for args in h.calls)


@pytest.mark.parametrize(
    "text",
    [
        "populated 0\npopulated 0\nfrozen 0",
        "populated 0",
        "populated 0\nfrozen 1",
        "populated 2\nfrozen 0",
    ],
)
def test_malformed_or_frozen_parent_is_not_empty_evidence(
    tmp_path: Path, text: str
) -> None:
    h = Fixture(tmp_path)
    (h.parent / "cgroup.events").write_text(text)
    with pytest.raises(Refusal, match="writer_events_invalid"):
        h.prepare()
    assert h.state() is None


def test_pending_dispatch_blocks_birth_preparation(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.prepare()
    h.pending()
    with pytest.raises(Refusal, match="writer_history_unsettled"):
        h.prepare()
    assert h.state() == "prepared"


def test_pending_transfer_control_blocks_otherwise_admissible_writer_birth(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    with closing(sqlite3.connect(h.database)) as db:
        db.execute(
            "INSERT INTO controls(request,binding,destination,operation,state) VALUES (?,?,?,'start','started')",
            (str(uuid4()), h.view.binding.encode(), "{}"),
        )
        db.commit()
    with pytest.raises(Refusal, match="writer_history_unsettled"):
        h.prepare()
    assert h.state() is None
    assert h.calls == []


@pytest.mark.parametrize("state", ["prepared", "fencing"])
def test_another_unsettled_writer_blocks_an_otherwise_admissible_birth(
    tmp_path: Path, state: str
) -> None:
    h = Fixture(tmp_path)
    h.prepare()
    old_client = h.client
    with closing(sqlite3.connect(h.database)) as db:
        db.execute(
            "UPDATE writer_fences SET state=? WHERE client=?", (state, old_client)
        )
        db.commit()
        assert db.execute("SELECT 1 FROM dispatches").fetchone() is None
    h.client = "e" * 64
    h.view.client["Id"] = h.client
    h.path = "/pctv-writer-" + h.view.binding.installation_id + "-" + str(uuid4())
    h.parent = h.cgroups / h.path.removeprefix("/")
    h.parent.mkdir(mode=0o755)
    (h.parent / "cgroup.type").write_text("domain\n")
    h.events(False)
    h.view.client_host["CgroupParent"] = h.path
    before = len(h.calls)
    with pytest.raises(Refusal, match="writer_history_unsettled"):
        h.prepare()
    assert h.state() is None
    assert len(h.calls) == before
    with closing(sqlite3.connect(h.database)) as db:
        assert db.execute(
            "SELECT state FROM writer_fences WHERE client=?", (old_client,)
        ).fetchone() == (state,)


def test_changed_history_cas_refuses_before_stop(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.prepare()
    h.running()
    start = h.inspections

    def race(count: int) -> None:
        if count == start + 1:
            with closing(sqlite3.connect(h.database)) as db:
                db.execute(
                    "UPDATE writer_fences SET state='fenced' WHERE client=?",
                    (h.client,),
                )
                db.commit()

    h.on_inspect = race
    with pytest.raises(Refusal, match="writer_history_conflict"):
        h.fence()
    assert not any(args[:2] == ["docker", "stop"] for args in h.calls)


def test_existing_history_without_writer_schema_is_not_upgraded_implicitly(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    with closing(sqlite3.connect(h.database)) as db:
        db.execute("DROP TABLE writer_fences")
        db.commit()
    with pytest.raises(Refusal, match="writer_state_unavailable"):
        h.prepare()
    with closing(sqlite3.connect(h.database)) as db:
        assert (
            db.execute(
                "SELECT name FROM sqlite_master WHERE name='writer_fences'"
            ).fetchone()
            is None
        )


@pytest.mark.parametrize("kind", ["directory", "dangling-link"])
def test_legacy_start_cannot_bypass_private_controller_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    root = tmp_path / "retrieval"
    root.mkdir()
    if kind == "directory":
        (root / "dispatch").mkdir()
    else:
        (root / "dispatch").symlink_to(tmp_path / "missing")

    def forbidden(_identity: str) -> list[dict[str, object]]:
        pytest.fail("Legacy startup must refuse before container discovery or mutation")

    monkeypatch.setattr(runtime, "inspect_owned", forbidden)
    with pytest.raises(Refusal, match="tracked_controller_lifecycle_required"):
        runtime.start(root, "a" * 16)


@pytest.mark.parametrize("operation", ["start", "status"])
def test_legacy_entry_point_refuses_before_preflight_or_automatic_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    h = Fixture(tmp_path)

    def forbidden(*_args: object, **_kwargs: object) -> dict[str, object]:
        pytest.fail("Tracked clients must not enter legacy preflight or cleanup")

    monkeypatch.setattr(runtime, "installation", forbidden)
    monkeypatch.setattr(runtime, "stop", forbidden)
    with pytest.raises(Refusal, match="tracked_controller_lifecycle_required"):
        runtime.lifecycle(operation, h.root)


def test_guarded_writer_rejects_mutable_profile_before_native_io(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    before = len(h.calls)
    profile = GuardedClientProfile("client:latest", "1" * 64)
    with pytest.raises(Refusal, match="view_guard_profile_invalid"):
        h.fresh_service(profile)
    assert len(h.calls) == before
