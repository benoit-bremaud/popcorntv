"""Exercise real dispatch/relocation/promotion journals and wire over synthetic boundaries."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import local_retrieval as runtime
import pytest
from retrieval_config import Refusal
from retrieval_control import NativeControlAuthority, NativeTransferController
from retrieval_promotion import MountPromotionController, PromotionAuthority
from retrieval_source_pin import SourcePinInspector
from retrieval_view import (
    GuardedClientProfile,
    RegistrationViewInspector,
    RegistrationViewObservation,
    WritableViewObservation,
)
from retrieval_writer import WriterAnchor, WriterLifecycle
from test_retrieval_relocation import Fixture as RelocationFixture
from test_retrieval_view import Fixture as ViewFixture
from test_retrieval_view import guarded_fixture, writable_inspector


class Fixture(RelocationFixture):
    """Keep source parsing, stopped inventory, SQLite and helper wire real; model local policy/view IO."""

    def __init__(self, base: Path) -> None:
        super().__init__(base)
        self.relocator.relocate(self.binding, self.destination)
        profile = GuardedClientProfile("sha256:" + "1" * 64, "2" * 64)
        parent = "/pctv-writer-" + self.binding.installation_id + "-" + str(uuid4())
        anchor = WriterAnchor(
            self.binding.installation_id,
            self.binding.client_id,
            self.binding.storage_id,
            parent,
            parent,
            str(uuid4()),
            "synthetic-daemon",
            profile.image_id,
            1,
            2,
            self.root.stat().st_dev,
            self.root.stat().st_ino,
        )
        self.proof = PromotionAuthority(
            self.now, profile, 101, anchor, True, True, True, True
        )
        info = (self.root / "transfer/downloads").stat()
        self.before = RegistrationViewObservation(
            self.binding,
            self.now,
            "f" * 64,
            101,
            42,
            "mnt:[101]",
            2,
            info.st_dev,
            info.st_ino,
            201,
            43,
        )
        self.mounted = False
        self.helper_failure = ""
        self.deny_after_intent = False
        self.after_helper: Callable[[], None] = lambda: None
        self.after_writable: Callable[[], None] = lambda: None
        self.helpers: list[tuple[list[str], bytes]] = []
        self.readonly_calls = 0
        with closing(sqlite3.connect(self.root / "dispatch/state.sqlite3")) as db:
            db.execute(
                "INSERT INTO writer_fences(client,parent,anchor,state,launch_state,launch_pid,launch_ticks) VALUES (?,?,?,'running','settled',101,42)",
                (self.binding.client_id, parent, anchor.encode()),
            )
            db.commit()
        self.promoter = self.fresh_promoter()

    def promotion_state(self) -> str | None:
        with closing(sqlite3.connect(self.root / "dispatch/state.sqlite3")) as db:
            row = db.execute(
                "SELECT state FROM promotions WHERE client=?", (self.binding.client_id,)
            ).fetchone()
        return None if row is None else str(row[0])

    def fresh_promoter(
        self, source: SourcePinInspector | None = None
    ) -> MountPromotionController:
        return MountPromotionController(
            self.root,
            lambda _binding, _destination: replace(self.proof, observed_at_ms=self.now),
            self.readonly_view,
            self.writable_view,
            self.controller,
            lambda _binding, _destination: (
                self.allowed
                and not (self.deny_after_intent and self.promotion_state() == "started")
            ),
            source=source,
            execute=self.helper_exchange,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )

    def readonly_view(self, _binding: object) -> RegistrationViewObservation:
        self.readonly_calls += 1
        if self.mounted:
            raise Refusal("view_payload_not_private_readonly")
        return replace(self.before, observed_at_ms=self.now)

    def writable_view(self, _binding: object) -> WritableViewObservation:
        if not self.mounted:
            raise Refusal("view_payload_not_private_writable")
        old = self.before
        result = WritableViewObservation(
            old.binding,
            self.now,
            old.gateway_id,
            old.client_pid,
            old.client_start_ticks,
            old.mount_namespace,
            old.payload_mount_id,
            old.device,
            old.inode,
            old.gateway_pid,
            old.gateway_start_ticks,
            self.proof.profile.fingerprint(),
        )
        self.after_writable()
        return result

    def helper_exchange(self, args: list[str], data: bytes, limit: int) -> bytes:
        assert (
            self.promotion_state() == "started"
        )  # Fresh connection sees intent before effect.
        assert args == [
            "docker",
            "exec",
            "--privileged",
            "--user",
            "0:0",
            "-i",
            self.binding.client_id,
            "/usr/local/bin/client-view-promote",
        ]
        assert limit == 4096
        grant: dict[str, object] = json.loads(data)
        assert grant == {
            "device": str(self.before.device),
            "inode": str(self.before.inode),
            "issuedAtMs": self.now,
            "mountId": 2,
            "mountNamespace": "mnt:[101]",
            "networkNamespace": self.binding.namespace_id,
            "projectId": 101,
            "uid": 1000,
            "validUntilMs": self.now + 5000,
            "version": 1,
        }
        self.helpers.append((args, data))
        if self.helper_failure == "before":
            raise Refusal("synthetic_helper_uncertain")
        self.mounted = self.helper_failure != "no-effect"
        grant["writable"] = True
        raw = json.dumps(grant, separators=(",", ":")).encode()
        self.after_helper()
        if self.helper_failure == "after":
            raise Refusal("synthetic_helper_uncertain")
        if self.helper_failure == "invalid-receipt":
            return raw + b"\n"
        if self.helper_failure == "expired":
            self.now += 5000
        return raw


def test_promotion_fences_before_exec_and_lookup_never_replays(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    result = h.promoter.promote(h.binding, h.destination)
    assert isinstance(result, WritableViewObservation)
    assert result.binding == h.binding
    assert h.promotion_state() == "complete"
    assert len(h.helpers) == 1
    h.now += 50
    assert h.fresh_promoter().promote(h.binding, h.destination).observed_at_ms == h.now
    assert len(h.helpers) == 1
    assert h.readonly_calls == 1
    assert (
        h.payload.read_bytes() == b""
    )  # A mount transition does not create payload evidence.


@pytest.mark.parametrize(
    "failure", ["before", "after", "invalid-receipt", "no-effect", "expired"]
)
def test_unknown_effect_never_replays_or_adopts_after_restart(
    tmp_path: Path, failure: str
) -> None:
    h = Fixture(tmp_path)
    h.helper_failure = failure
    with pytest.raises(Refusal):
        h.promoter.promote(h.binding, h.destination)
    assert h.promotion_state() == "started"
    assert len(h.helpers) == 1
    h.helper_failure = ""
    h.mounted = True  # Matching telemetry cannot resolve the unknown foreground effect.
    promoter = h.fresh_promoter()
    with pytest.raises(Refusal, match="promotion_recovery_required"):
        promoter.promote(h.binding, h.destination)
    assert len(h.helpers) == 1


@pytest.mark.parametrize(
    "field",
    [
        "source_and_pin_qualified",
        "physical_quota_qualified",
        "all_writers_guarded",
        "network_policy_qualified",
    ],
)
@pytest.mark.parametrize("when", ["before", "after"])
def test_each_independent_gate_is_required_before_and_after_effect(
    tmp_path: Path, field: str, when: str
) -> None:
    h = Fixture(tmp_path)

    def withdraw() -> None:
        h.proof = replace(
            h.proof,
            source_and_pin_qualified=False
            if field == "source_and_pin_qualified"
            else h.proof.source_and_pin_qualified,
            physical_quota_qualified=False
            if field == "physical_quota_qualified"
            else h.proof.physical_quota_qualified,
            all_writers_guarded=False
            if field == "all_writers_guarded"
            else h.proof.all_writers_guarded,
            network_policy_qualified=False
            if field == "network_policy_qualified"
            else h.proof.network_policy_qualified,
        )

    if when == "before":
        withdraw()
    else:
        h.after_helper = withdraw
    with pytest.raises(Refusal, match="promotion_authority_unqualified"):
        h.promoter.promote(h.binding, h.destination)
    assert h.promotion_state() == (None if when == "before" else "started")
    assert len(h.helpers) == (0 if when == "before" else 1)


def test_permission_withdrawn_after_intent_keeps_unknown_fence_without_exec(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.deny_after_intent = True
    with pytest.raises(Refusal, match="promotion_wire_denied"):
        h.promoter.promote(h.binding, h.destination)
    assert h.promotion_state() == "started"
    assert not h.helpers


@pytest.mark.parametrize(
    "kind",
    [
        "running",
        "downloaded",
        "missing-relocation",
        "writer-not-running",
        "writer-pid",
        "wrong-view-device",
        "wrong-project",
        "wrong-image",
        "foreign-pin",
    ],
)
def test_original_source_writer_and_policy_must_match_before_intent(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    if kind == "running":
        h.info[0]["state"] = "downloading"
    elif kind == "downloaded":
        h.info[0]["downloaded"] = 1
    elif kind in ("missing-relocation", "writer-not-running", "writer-pid"):
        with closing(sqlite3.connect(h.root / "dispatch/state.sqlite3")) as db:
            if kind == "missing-relocation":
                db.execute("DELETE FROM relocations")
            elif kind == "writer-not-running":
                db.execute("UPDATE writer_fences SET state='fencing'")
            else:
                db.execute("UPDATE writer_fences SET launch_pid=102")
            db.commit()
    elif kind == "wrong-view-device":
        h.before = replace(h.before, device=h.before.device + 1)
    elif kind == "wrong-project":
        h.proof = replace(h.proof, project_id=0)
    elif kind == "wrong-image":
        h.proof = replace(
            h.proof, profile=GuardedClientProfile("sha256:" + "3" * 64, "2" * 64)
        )
    else:
        h.proof = replace(
            h.proof, writer=replace(h.proof.writer, storage_id=str(uuid4()))
        )
    with pytest.raises(Refusal):
        h.promoter.promote(h.binding, h.destination)
    assert h.promotion_state() is None
    assert not h.helpers


@pytest.mark.parametrize("kind", ["gate", "mount", "pid", "policy", "deadline"])
def test_post_effect_drift_keeps_intent_unresolved(tmp_path: Path, kind: str) -> None:
    h = Fixture(tmp_path)

    def change() -> None:
        if kind == "gate":
            h.proof = replace(h.proof, physical_quota_qualified=False)
        elif kind == "mount":
            h.before = replace(h.before, payload_mount_id=3)
        elif kind == "pid":
            h.before = replace(h.before, client_start_ticks=43)
        elif kind == "policy":
            h.proof = replace(h.proof, project_id=102)
        else:
            h.elapsed = 30

    h.after_helper = change
    with pytest.raises(Refusal):
        h.promoter.promote(h.binding, h.destination)
    assert h.promotion_state() == "started"
    assert len(h.helpers) == 1


def test_pending_promotion_blocks_other_native_writes_and_writer_birth(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.helper_failure = "before"
    with pytest.raises(Refusal):
        h.promoter.promote(h.binding, h.destination)
    before_calls = list(h.calls)
    with pytest.raises(Refusal, match="dispatch_promotion_unsettled"):
        h.journal.receipt(h.binding)
    with pytest.raises(Refusal, match="relocation_promotion_unsettled"):
        h.relocator.relocate(h.binding, h.destination)
    control = NativeTransferController(
        h.root,
        lambda _binding, _destination: NativeControlAuthority(
            replace(h.authority, payload_writes_blocked=False), True, 1000
        ),
        lambda: "synthetic-password",
        lambda *_args: True,
        execute=h.exchange,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
    )
    with pytest.raises(Refusal, match="control_promotion_unsettled"):
        control.apply(str(uuid4()), h.binding, h.destination, "start")

    def forbidden(_args: list[str], _data: bytes, _limit: int) -> bytes:
        pytest.fail("pending promotion reached Docker/kernel writer IO")

    writer = WriterLifecycle(h.root, lambda _client: True, execute=forbidden)
    parent = h.proof.writer.cgroup_parent
    with pytest.raises(Refusal, match="writer_history_unsettled"):
        writer.prepare(h.binding.client_id, parent, parent)
    assert h.calls == before_calls
    assert len(h.helpers) == 1
    observed: dict[str, object] = json.loads(control.observe(h.binding, h.destination))
    assert isinstance(observed["info"], list)
    assert h.promotion_state() == "started"
    assert len(h.helpers) == 1


def test_completed_lookup_binds_generation_and_original_process_incarnation(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.promoter.promote(h.binding, h.destination)
    h.before = replace(h.before, mount_namespace="mnt:[9999]")
    promoter = h.fresh_promoter()
    with pytest.raises(Refusal, match="promotion_readback_changed"):
        promoter.promote(h.binding, h.destination)
    promoter = h.fresh_promoter()
    changed = replace(h.destination, generation_id=str(uuid4()))
    with pytest.raises(Refusal):
        promoter.promote(h.binding, changed)
    assert len(h.helpers) == 1


def test_old_journal_is_preserved_and_refused_without_implicit_migration(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    with closing(sqlite3.connect(h.root / "dispatch/state.sqlite3")) as db:
        db.execute("DROP TABLE promotions")
        db.commit()
    with pytest.raises(Refusal, match="promotion_state_unavailable"):
        h.promoter.promote(h.binding, h.destination)
    with closing(sqlite3.connect(h.root / "dispatch/state.sqlite3")) as db:
        assert (
            db.execute(
                "SELECT name FROM sqlite_master WHERE name='promotions'"
            ).fetchone()
            is None
        )
        assert db.execute("SELECT state FROM relocations").fetchone() == ("complete",)
    assert not h.helpers


def test_promotion_composes_actual_bounded_readonly_and_writable_inspectors(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    base = tmp_path / "view-boundaries"
    base.mkdir()
    v = ViewFixture(base)
    previous_root = v.root
    v.root, v.binding = h.root, h.binding
    for path in (
        h.root / "downloads",
        h.root / "config",
        h.root / runtime.CLIENT_PROFILE,
    ):
        path.mkdir(mode=0o700)
    v.host_mount.update(target=str(h.root.parent), uuid=h.binding.storage_id)
    v.view_info = (h.root / "transfer/downloads").stat()
    project = runtime.PROJECT_PREFIX + h.binding.installation_id
    for role, config, container, mounts in (
        ("client", v.client_config, v.client, v.client_mounts),
        ("gluetun", v.gateway_config, v.gateway, v.gateway_mounts),
    ):
        labels = config["Labels"]
        assert isinstance(labels, dict)
        labels.update(
            {
                runtime.OWNER_LABEL: h.binding.installation_id,
                runtime.PROJECT_LABEL: project,
            }
        )
        container["Name"] = "/" + project + "-" + role
        for mount in mounts:
            source = mount["Source"]
            assert isinstance(source, str)
            mount["Source"] = source.replace(str(previous_root), str(h.root), 1)
    profile = guarded_fixture(v, writable=False)
    readonly = RegistrationViewInspector(
        h.root,
        execute=v.exchange,
        proc=v.proc,
        filesystem=lambda _path: os.statvfs_result(
            (4096, 4096, 1024 * 1024, 0, 0, 0, 0, 0, 0, 255)
        ),
        view_stat=v.view_stat,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
        guarded_profile=profile,
    )
    writable = writable_inspector(v, profile)

    def effect() -> None:
        (v.proc / "101/mountinfo").write_text(
            v.root_mount + v.data_mount.replace(" ro,", " rw,")
        )

    h.after_helper = effect
    promoter = MountPromotionController(
        h.root,
        lambda _binding, _destination: h.proof,
        readonly.observe_locked,
        writable.observe_locked,
        h.controller,
        lambda _binding, _destination: True,
        execute=h.helper_exchange,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
    )
    result = promoter.promote(h.binding, h.destination)
    assert result.gateway_start_ticks == 42
    assert result.payload_mount_id == 2
    assert h.promotion_state() == "complete"
    assert len(h.helpers) == 1
    assert all(
        args[0] == "findmnt" or args[:2] == ["docker", "inspect"] for args in v.calls
    )


def test_promotion_history_budget_refuses_before_new_intent_or_exec(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    with closing(sqlite3.connect(h.root / "dispatch/state.sqlite3")) as db:
        db.executemany(
            "INSERT INTO promotions VALUES (?,?,?,?,?,?,'complete')",
            [
                (
                    f"{index:064x}",
                    h.binding.encode(),
                    h.destination.encode(),
                    "retained-policy",
                    "retained-origin",
                    "retained-grant",
                )
                for index in range(1024)
            ],
        )
        db.commit()
    with pytest.raises(Refusal, match="promotion_history_budget"):
        h.promoter.promote(h.binding, h.destination)
    assert h.promotion_state() is None
    assert not h.helpers
