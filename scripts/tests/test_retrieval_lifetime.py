"""Exercise the fixed root role with temporary files, never host cgroups or privileged actions."""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
import retrieval_lifetime as lifetime
from retrieval_config import Refusal
from retrieval_writer import _parent_names


class Fixture:
    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = base
        self.token = uuid4().hex
        self.path = lifetime.generation_path(self.token)
        self.parent = base / ("sys/fs/cgroup" + self.path)
        self.parent.mkdir(parents=True)
        self.record_dir = base / "etc/popcorntv/retrieval-lifetime"
        self.record_dir.mkdir(parents=True)
        self.record = self.record_dir / (self.token + ".json")
        self.boot = str(uuid4())
        self.binding = lifetime.LifetimeBinding(
            self.token,
            "a" * 16,
            str(uuid4()),
            "b" * 64,
            self.boot,
            str(self.parent.stat().st_dev),
            str(self.parent.stat().st_ino),
        )
        self.record.write_text(self.binding.encode())
        (self.parent / "cgroup.type").write_text("domain\n")
        (self.parent / "cgroup.kill").write_bytes(b"")
        self.events(True)
        proc = base / "proc"
        for pid in ("1", "self"):
            (proc / pid / "ns").mkdir(parents=True)
            for namespace in ("mnt", "cgroup"):
                (proc / pid / "ns" / namespace).symlink_to(namespace + ":[42]")
        device = self.parent.stat().st_dev
        (proc / "self/mountinfo").write_text(
            f"22 1 {os.major(device)}:{os.minor(device)} / /sys/fs/cgroup rw - cgroup2 cgroup rw\n"
        )
        (proc / "self/cgroup").write_text("0::/system.slice/retrieval-native.service\n")
        boot_file = proc / "sys/kernel/random/boot_id"
        boot_file.parent.mkdir(parents=True)
        boot_file.write_text(self.boot + "\n")
        for entry in base.rglob("*"):
            if not entry.is_symlink():
                entry.chmod(0o755 if entry.is_dir() else 0o644)
        self.elapsed = 0.0
        self.drains = True
        # Substitute root ownership/identity on this synthetic tree only. No chmod/chown/sudo.
        monkeypatch.setattr(lifetime, "_ROOT_UID", os.getuid())
        monkeypatch.setattr(os, "getuid", lambda: 0)
        monkeypatch.setattr(os, "geteuid", lambda: 0)

    def events(self, populated: bool) -> None:
        (self.parent / "cgroup.events").write_text(
            f"populated {int(populated)}\nfrozen 0\n"
        )

    def sleep(self, interval: float) -> None:
        self.elapsed += interval
        if self.drains:
            self.events(False)

    def run(self) -> dict[str, object]:
        return lifetime.withdraw(
            self.token,
            _root=self.root,
            _monotonic=lambda: self.elapsed,
            _sleep=self.sleep,
        )

    def untouched(self) -> None:
        assert (self.parent / "cgroup.kill").read_bytes() == b""


def test_exact_tree_withdrawal_is_observation_not_authorization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = Fixture(tmp_path, monkeypatch)
    before = fixture.record.read_bytes()
    assert fixture.run() == {
        "generation": fixture.token,
        "populated": False,
        "runtime_authorized": False,
        "cache_retirement_authorized": False,
    }
    assert (fixture.parent / "cgroup.kill").read_bytes() == b"1"
    assert fixture.record.read_bytes() == before
    assert fixture.elapsed == 0.05


@pytest.mark.parametrize("real,effective", [(1000, 0), (0, 1000), (1000, 1000)])
def test_root_required_before_any_filesystem_access(
    monkeypatch: pytest.MonkeyPatch, real: int, effective: int
) -> None:
    monkeypatch.setattr(os, "getuid", lambda: real)
    monkeypatch.setattr(os, "geteuid", lambda: effective)
    with pytest.raises(lifetime.LifetimeRefusal, match="root_required"):
        lifetime.withdraw(uuid4().hex, _root=Path("/nonexistent"))


@pytest.mark.parametrize(
    "token", ["../bad", "a" * 32, str(uuid4()), uuid4().hex.upper(), "", "0" * 32]
)
def test_generation_rejects_aliases_and_non_uuid4(token: str) -> None:
    with pytest.raises(lifetime.LifetimeRefusal, match="generation_invalid"):
        lifetime.generation_path(token)


@pytest.mark.parametrize(
    "change",
    [
        "boot",
        "inode",
        "device",
        "kind",
        "client",
        "storage",
        "generation",
        "extra",
        "duplicate",
        "noncanonical",
        "oversized",
        "missing",
        "symlink",
        "hardlink",
        "writable",
    ],
)
def test_record_refusals_precede_kernel_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    fixture = Fixture(tmp_path, monkeypatch)
    value = json.loads(fixture.record.read_text())
    changes = {
        "boot": ("boot_id", str(uuid4())),
        "inode": ("inode", "1"),
        "device": ("device", "1"),
        "kind": ("kind", "fixture"),
        "client": ("client_id", "bad"),
        "storage": ("storage_id", "bad"),
        "generation": ("generation", uuid4().hex),
        "extra": ("unexpected", "value"),
    }
    if change in changes:
        key, val = changes[change]
        value[key] = val
        fixture.record.write_text(
            json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n"
        )
    elif change == "duplicate":
        fixture.record.write_text(
            fixture.binding.encode().rstrip()[:-1]
            + ',"kind":"popcorntv-writer-withdrawal-v1"}\n'
        )
    elif change == "noncanonical":
        fixture.record.write_text(json.dumps(value))
    elif change == "oversized":
        fixture.record.write_text("x" * 8193)
    elif change == "missing":
        fixture.record.unlink()
    elif change == "symlink":
        target = tmp_path / "other.json"
        fixture.record.rename(target)
        fixture.record.symlink_to(target)
    elif change == "hardlink":
        os.link(fixture.record, tmp_path / "alias.json")
    else:
        fixture.record.chmod(0o666)
    with pytest.raises(lifetime.LifetimeRefusal):
        fixture.run()
    fixture.untouched()


@pytest.mark.parametrize(
    "change",
    [
        "domain",
        "events",
        "namespace",
        "mount",
        "self",
        "parent-mode",
        "parent-link",
        "kill-link",
        "kill-fifo",
        "missing-kill",
    ],
)
def test_kernel_refusals_precede_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    fixture = Fixture(tmp_path, monkeypatch)
    if change == "domain":
        (fixture.parent / "cgroup.type").write_text("threaded\n")
    elif change == "events":
        (fixture.parent / "cgroup.events").write_text("populated 0\npopulated 0\n")
    elif change == "namespace":
        target = tmp_path / "proc/1/ns/mnt"
        target.unlink()
        target.symlink_to("mnt:[99]")
    elif change == "mount":
        (tmp_path / "proc/self/mountinfo").write_text(
            "22 1 0:999 / /sys/fs/cgroup rw - cgroup2 cgroup rw\n"
        )
    elif change == "self":
        (tmp_path / "proc/self/cgroup").write_text("0::" + fixture.path + "/child\n")
    elif change == "parent-mode":
        fixture.parent.chmod(0o777)
    elif change == "parent-link":
        other = fixture.parent.with_name("other")
        fixture.parent.rename(other)
        fixture.parent.symlink_to(other, target_is_directory=True)
    else:
        kill = fixture.parent / "cgroup.kill"
        kill.unlink()
        if change == "kill-link":
            victim = tmp_path / "victim"
            victim.write_bytes(b"safe")
            kill.symlink_to(victim)
        elif change == "kill-fifo":
            os.mkfifo(kill)
    with pytest.raises(lifetime.LifetimeRefusal):
        fixture.run()
    if change not in ("kill-link", "kill-fifo", "missing-kill"):
        fixture.untouched()
    if change == "kill-link":
        assert (tmp_path / "victim").read_bytes() == b"safe"


def test_nonempty_tree_times_out_after_one_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = Fixture(tmp_path, monkeypatch)
    fixture.drains = False
    with pytest.raises(lifetime.LifetimeRefusal, match="withdrawal_timeout"):
        fixture.run()
    assert 5 <= fixture.elapsed < 5.1
    assert (fixture.parent / "cgroup.kill").read_bytes() == b"1"


def test_parent_replacement_after_kill_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = Fixture(tmp_path, monkeypatch)

    def replace_parent(_interval: float) -> None:
        old = fixture.parent.with_name("old")
        fixture.parent.rename(old)
        fixture.parent.mkdir(mode=0o755)
        (old / "cgroup.events").write_text("populated 0\nfrozen 0\n")

    with pytest.raises(lifetime.LifetimeRefusal, match="parent_changed"):
        lifetime.withdraw(
            fixture.token, _root=tmp_path, _monotonic=lambda: 0.0, _sleep=replace_parent
        )


def test_short_write_is_uncertain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = Fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(os, "write", lambda _fd, _raw: 0)
    with pytest.raises(lifetime.LifetimeRefusal, match="write_uncertain"):
        fixture.run()


def test_default_cli_is_readonly_plan(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["retrieval_lifetime.py"])
    assert lifetime.main() == 0
    assert json.loads(capsys.readouterr().out)["operation"] == "plan"


def test_cli_refusal_is_categorical(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["retrieval_lifetime.py", "--withdraw", "bad"])
    monkeypatch.setattr(os, "getuid", lambda: 1000)
    assert lifetime.main() == 1
    assert json.loads(capsys.readouterr().out) == {"refused": "lifetime_root_required"}


def test_new_writer_names_bind_exact_systemd_hierarchy() -> None:
    token = uuid4().hex
    name = f"retrieval-writer-{token}.slice"
    path = lifetime.generation_path(token)
    assert len(name) <= 64
    _parent_names("a" * 16, name, path)
    for parent, target in [
        (name, "/other/" + name),
        (name, path + "/child"),
        (name[:-6], path),
    ]:
        with pytest.raises(Refusal, match="writer_anchor_invalid"):
            _parent_names("a" * 16, parent, target)


def test_binding_rejects_noncanonical_numbers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = Fixture(tmp_path, monkeypatch)
    for value in ("01", "0", "-1", str(2**64)):
        changed = replace(fixture.binding, inode=value)
        with pytest.raises(lifetime.LifetimeRefusal, match="record_invalid"):
            changed.encode()


@pytest.mark.parametrize(
    "change,reason",
    [
        ("wrong-owner", "object_invalid"),
        ("ancestor-writable", "object_invalid"),
        ("non-ascii-record", "record_invalid"),
        ("record-not-object", "record_invalid"),
        ("record-wrong-type", "record_invalid"),
        ("zero-storage", "record_invalid"),
        ("mount-missing", "mount_invalid"),
        ("mount-duplicate", "mount_invalid"),
        ("mount-subtree", "mount_invalid"),
        ("mount-legacy", "mount_invalid"),
        ("mount-oversized", "mount_invalid"),
        ("cgroup-malformed", "namespace_invalid"),
        ("cgroup-oversized", "read_over_budget"),
        ("parent-missing", "kernel_or_record_unavailable"),
    ],
)
def test_invalid_trust_boundaries_are_categorical_before_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    reason: str,
) -> None:
    fixture = Fixture(tmp_path, monkeypatch)
    mount = tmp_path / "proc/self/mountinfo"
    own = tmp_path / "proc/self/cgroup"
    if change == "wrong-owner":
        monkeypatch.setattr(lifetime, "_ROOT_UID", 12345)
    elif change == "ancestor-writable":
        fixture.record_dir.parent.chmod(0o777)
    elif change == "non-ascii-record":
        fixture.record.write_bytes(b"\xff")
    elif change == "record-not-object":
        fixture.record.write_text("[]\n")
    elif change == "record-wrong-type":
        value = json.loads(fixture.record.read_text())
        value["inode"] = 1
        fixture.record.write_text(json.dumps(value))
    elif change == "zero-storage":
        fixture.record.write_text(
            fixture.binding.encode().replace(
                fixture.binding.storage_id, "00000000-0000-0000-0000-000000000000"
            )
        )
    elif change == "mount-missing":
        mount.write_text("")
    elif change == "mount-duplicate":
        mount.write_text(mount.read_text() * 2)
    elif change == "mount-subtree":
        mount.write_text(mount.read_text().replace(" / /sys/", " /subtree /sys/"))
    elif change == "mount-legacy":
        mount.write_text(mount.read_text().replace("cgroup2", "cgroup"))
    elif change == "mount-oversized":
        mount.write_text("x" * (1024 * 1024 + 1))
    elif change == "cgroup-malformed":
        own.write_text("0::/\n1:name=legacy:/\n")
    elif change == "cgroup-oversized":
        own.write_text("0::/" + "x" * 8192 + "\n")
    else:
        fixture.parent.rename(fixture.parent.with_name("gone"))
    with pytest.raises(lifetime.LifetimeRefusal, match=reason):
        fixture.run()
    if change != "parent-missing":
        fixture.untouched()


def test_empty_initial_group_still_gets_one_kill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = Fixture(tmp_path, monkeypatch)
    fixture.events(False)
    assert fixture.run()["populated"] is False
    assert fixture.elapsed == 0
    assert (fixture.parent / "cgroup.kill").read_bytes() == b"1"


def test_boot_change_after_kill_never_grants_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = Fixture(tmp_path, monkeypatch)

    def drain_and_change_boot(interval: float) -> None:
        fixture.sleep(interval)
        (tmp_path / "proc/sys/kernel/random/boot_id").write_text(str(uuid4()) + "\n")

    with pytest.raises(lifetime.LifetimeRefusal, match="boot_changed"):
        lifetime.withdraw(
            fixture.token,
            _root=tmp_path,
            _monotonic=lambda: fixture.elapsed,
            _sleep=drain_and_change_boot,
        )
    assert (fixture.parent / "cgroup.kill").read_bytes() == b"1"


class AdmissionFixture(Fixture):
    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(base, monkeypatch)
        self.latch = base / ("run/retrieval-native-" + self.token)
        self.latch.mkdir(parents=True, mode=0o755)
        self.latch.parent.chmod(0o755)
        self.permit = self.latch / "admit.json"
        self.permit.write_text(self.binding.permit().encode())
        self.permit.chmod(0o644)

    def consume(self) -> dict[str, object]:
        return lifetime.consume_admission(self.token, _root=self.root)

    def revoke(self) -> str:
        return lifetime.revoke_admission(self.token, _root=self.root)


def test_admission_is_single_use_and_retains_original_owner_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)
    original = fixture.permit.read_bytes()
    assert fixture.consume() == {
        "generation": fixture.token,
        "admission_consumed": True,
        "runtime_authorized": False,
        "cache_retirement_authorized": False,
    }
    assert (fixture.latch / "spent.json").read_bytes() == original
    assert not fixture.permit.exists()
    fixture.untouched()
    with pytest.raises(lifetime.LifetimeRefusal, match="admission_spent"):
        fixture.consume()


def test_concurrent_admission_has_exactly_one_winner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)

    def attempt(_number: int) -> str:
        try:
            fixture.consume()
            return "consumed"
        except lifetime.LifetimeRefusal as error:
            return str(error)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(attempt, range(16)))
    assert results.count("consumed") == 1
    assert results.count("lifetime_admission_spent") == 15
    fixture.untouched()


@pytest.mark.parametrize("real,effective", [(1000, 0), (0, 1000)])
def test_admission_requires_real_and_effective_root_before_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real: int, effective: int
) -> None:
    monkeypatch.setattr(os, "getuid", lambda: real)
    monkeypatch.setattr(os, "geteuid", lambda: effective)
    with pytest.raises(lifetime.LifetimeRefusal, match="root_required"):
        lifetime.consume_admission(uuid4().hex, _root=tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("name", ["spent", "revoked"])
@pytest.mark.parametrize("kind", ["directory", "file", "symlink", "fifo"])
def test_any_preexisting_marker_is_final_not_repaired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, name: str
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)
    marker = fixture.latch / (name + ".json")
    if kind == "directory":
        marker.mkdir()
    elif kind == "file":
        marker.write_text("retained")
    elif kind == "symlink":
        marker.symlink_to(tmp_path / "absent")
    else:
        os.mkfifo(marker)
    for use in (fixture.consume, fixture.revoke):
        with pytest.raises(lifetime.LifetimeRefusal, match="admission_" + name):
            use()
    assert marker.exists() or marker.is_symlink()
    assert fixture.permit.exists()
    fixture.untouched()


@pytest.mark.parametrize(
    "change",
    [
        "absent",
        "wrong-generation",
        "noncanonical",
        "symlink",
        "hardlink",
        "writable",
        "writable-parent",
        "stale-boot",
    ],
)
def test_admission_refuses_bad_permit_without_consuming(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)
    if change == "absent":
        fixture.permit.unlink()
    elif change == "wrong-generation":
        fixture.permit.write_text(
            replace(fixture.binding.permit(), generation=uuid4().hex).encode()
        )
    elif change == "noncanonical":
        fixture.permit.write_text(fixture.permit.read_text().rstrip())
    elif change == "symlink":
        fixture.permit.unlink()
        fixture.permit.symlink_to(fixture.record)
    elif change == "hardlink":
        os.link(fixture.permit, tmp_path / "alias")
    elif change == "writable":
        fixture.permit.chmod(0o666)
    elif change == "writable-parent":
        fixture.latch.chmod(0o777)
    else:
        (tmp_path / "proc/sys/kernel/random/boot_id").write_text(str(uuid4()) + "\n")
    with pytest.raises(lifetime.LifetimeRefusal):
        fixture.consume()
    assert not (fixture.latch / "spent.json").exists()
    fixture.untouched()


def test_fsync_failure_keeps_admission_spent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)

    def fail(_fd: int) -> None:
        raise OSError("synthetic fsync failure")

    monkeypatch.setattr(os, "fsync", fail)
    with pytest.raises(lifetime.LifetimeRefusal, match="kernel_or_record_unavailable"):
        fixture.consume()
    assert (fixture.latch / "spent.json").exists()
    with pytest.raises(lifetime.LifetimeRefusal, match="admission_spent"):
        fixture.consume()
    fixture.untouched()


@pytest.mark.parametrize("change", ["permit", "boot"])
def test_readback_failure_keeps_admission_spent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)
    fsync = os.fsync

    def mutate(fd: int) -> None:
        fsync(fd)
        if change == "boot":
            (tmp_path / "proc/sys/kernel/random/boot_id").write_text(
                str(uuid4()) + "\n"
            )
        else:
            (fixture.latch / "spent.json").write_text(
                replace(fixture.binding.permit(), client_id="c" * 64).encode()
            )

    monkeypatch.setattr(os, "fsync", mutate)
    with pytest.raises(
        lifetime.LifetimeRefusal, match="admission_mismatch|boot_changed"
    ):
        fixture.consume()
    assert (fixture.latch / "spent.json").exists()
    fixture.untouched()


def test_native_admission_does_not_need_future_dependent_slice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)
    fixture.parent.rename(fixture.parent.with_name("not-created-yet"))
    fixture.record.unlink()
    assert fixture.consume()["runtime_authorized"] is False
    assert not fixture.parent.exists()


def test_native_admission_does_not_adopt_or_stop_existing_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)
    fixture.events(True)
    assert fixture.consume()["runtime_authorized"] is False
    assert "populated 1" in (fixture.parent / "cgroup.events").read_text()
    fixture.untouched()


def test_a_revoked_permit_never_starts_the_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)
    # Closing must work even if the permit cannot be read any more.
    fixture.permit.write_text("damaged")
    assert fixture.revoke() == "revoked"
    with pytest.raises(lifetime.LifetimeRefusal, match="admission_revoked"):
        fixture.consume()
    assert fixture.revoke() == "revoked"
    fixture.untouched()


def test_revocation_reports_a_start_or_a_lost_permit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)
    fixture.consume()
    assert fixture.revoke() == "spent"
    (fixture.latch / "spent.json").unlink()
    assert fixture.revoke() == "absent"
    (fixture.latch / "host-namespaces").unlink()
    fixture.latch.rmdir()
    assert fixture.revoke() == "absent"


@pytest.mark.parametrize("checks", [1, 2])
def test_a_start_between_two_checks_of_a_revocation_is_reported_as_spent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checks: int
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)
    genuine = lifetime._exists
    calls: list[str] = []

    def exists(parent: int, name: str) -> bool:
        found = genuine(parent, name)
        calls.append(name)
        if len(calls) == checks:
            (fixture.latch / lifetime._ADMIT).rename(fixture.latch / lifetime._SPENT)
        return found

    monkeypatch.setattr(lifetime, "_exists", exists)
    assert fixture.revoke() == "spent"


@pytest.mark.parametrize("_round", range(20))
def test_start_and_revocation_have_one_winner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _round: int
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)

    def start() -> str:
        try:
            fixture.consume()
            return "started"
        except lifetime.LifetimeRefusal as error:
            return str(error)

    with ThreadPoolExecutor(max_workers=2) as pool:
        started, revoked = pool.submit(start), pool.submit(fixture.revoke)
    assert (started.result(), revoked.result()) in {
        ("started", "spent"),
        ("lifetime_admission_revoked", "revoked"),
    }


def test_an_uncertain_revocation_is_refused_then_confirmed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)

    def fail(_fd: int) -> None:
        raise OSError("synthetic fsync failure")

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", fail)
        with pytest.raises(lifetime.LifetimeRefusal, match="unavailable"):
            fixture.revoke()
    assert fixture.revoke() == "revoked"


def test_an_issued_permit_is_read_by_the_engine_and_never_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)
    fixture.permit.unlink()
    fixture.latch.rmdir()
    permit = fixture.binding.permit()
    mask = os.umask(0o077)
    try:
        lifetime.issue_permit(permit, _root=tmp_path)
        assert os.umask(0o077) == 0o077
    finally:
        os.umask(mask)
    assert fixture.permit.read_text() == permit.encode()
    assert fixture.permit.stat().st_mode & 0o777 == 0o644
    assert fixture.latch.stat().st_mode & 0o777 == 0o755
    assert fixture.consume()["admission_consumed"] is True
    with pytest.raises(lifetime.LifetimeRefusal, match="admission_exists"):
        lifetime.issue_permit(permit, _root=tmp_path)
    assert not fixture.permit.exists()


@pytest.mark.parametrize("kind", ["boot", "client", "write"])
def test_a_wrong_permit_is_never_issued(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)
    fixture.permit.unlink()
    fixture.latch.rmdir()
    permit = fixture.binding.permit()
    if kind == "boot":
        permit = replace(permit, boot_id=str(uuid4()))
    elif kind == "client":
        permit = replace(permit, client_id="c")
    else:
        monkeypatch.setattr(os, "write", lambda _fd, _data: 1)
    with pytest.raises(lifetime.LifetimeRefusal):
        lifetime.issue_permit(permit, _root=tmp_path)
    if kind == "write":
        with pytest.raises(lifetime.LifetimeRefusal):
            fixture.consume()
    else:
        assert not fixture.latch.exists()


def test_permit_changes_require_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)
    permit = fixture.binding.permit()
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    with pytest.raises(lifetime.LifetimeRefusal, match="root_required"):
        fixture.revoke()
    with pytest.raises(lifetime.LifetimeRefusal, match="root_required"):
        lifetime.issue_permit(permit, _root=tmp_path)
    assert fixture.permit.exists()


def test_admission_cli_returns_categorical_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)
    consume = lifetime.consume_admission
    monkeypatch.setattr(
        lifetime, "consume_admission", lambda token: consume(token, _root=tmp_path)
    )
    monkeypatch.setattr(
        "sys.argv", ["retrieval_lifetime.py", "--consume-admission", fixture.token]
    )
    assert lifetime.main() == 0
    assert json.loads(capsys.readouterr().out)["admission_consumed"] is True
    assert lifetime.main() == 1
    assert json.loads(capsys.readouterr().out) == {
        "refused": "lifetime_admission_spent"
    }


def test_admission_records_the_namespaces_the_engine_cannot_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)
    fixture.consume()
    record = fixture.latch / "host-namespaces"
    assert record.read_text() == "mnt:[42]\ncgroup:[42]\n"
    assert record.stat().st_mode & 0o777 == 0o644


def test_a_refused_admission_records_no_namespace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = AdmissionFixture(tmp_path, monkeypatch)
    target = tmp_path / "proc/1/ns/mnt"
    target.unlink()
    target.symlink_to("mnt:[99]")
    with pytest.raises(lifetime.LifetimeRefusal, match="namespace_invalid"):
        fixture.consume()
    assert not (fixture.latch / "host-namespaces").exists()


@pytest.mark.skipif(os.getuid() == 0, reason="root reads every namespace")
def test_the_real_kernel_hides_process_one_but_accepts_the_record() -> None:
    """The fake tree of the other tests is readable everywhere; the real one is not."""
    device = Path("/sys/fs/cgroup").stat().st_dev
    with pytest.raises(PermissionError):
        lifetime._kernel_scope(Path("/"), device, "/other.slice")
    own = lifetime._namespaces(Path("/proc/self"))
    assert (
        lifetime._kernel_scope(Path("/"), device, "/other.slice", host=own)
        == Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    )
    with pytest.raises(lifetime.LifetimeRefusal, match="namespace_invalid"):
        lifetime._kernel_scope(
            Path("/"), device, "/other.slice", host="mnt:[1]\ncgroup:[1]\n"
        )
