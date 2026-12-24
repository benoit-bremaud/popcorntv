"""Check the project quota command with the kernel, the mount and root rights replaced."""

from __future__ import annotations

import ctypes
import fcntl
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import limit_retrieval_storage as limiter
import pytest
from cache_quota_inspection import (
    ATTRIBUTES,
    GET_FS_ATTRIBUTES,
    PROJECT_INHERIT,
    ProjectQuotaReading,
    QuotaRefusal,
)
from retrieval_config import GIB, Refusal, Storage

LIMIT = 17 * GIB - 256 * 1024**2
UUID = "11111111-1111-4111-8111-111111111111"


class Kernel:
    """Project attributes by inode, one project quota and one volume, without a real quota."""

    def __init__(self) -> None:
        self.attributes: dict[int, tuple[int, int]] = {}
        self.hard = (0, 0)
        self.used = 4096
        self.volume = SimpleNamespace(
            f_blocks=5 * GIB, f_bfree=5 * GIB - 1024, f_frsize=4, f_files=1000
        )

    def ioctl(self, descriptor: int, request: int, raw: bytes) -> bytes:
        inode = os.fstat(descriptor).st_ino
        if request == GET_FS_ATTRIBUTES:
            flags, project = self.attributes.get(inode, (0, 0))
            return ATTRIBUTES.pack(flags, 0, 0, project, 0, bytes(8))
        assert request == limiter.SET_FS_ATTRIBUTES
        flags, _, _, project, _, _ = ATTRIBUTES.unpack(raw)
        self.attributes[inode] = (flags, project)
        return raw

    def limit(self, root: Path, hard_bytes: int, hard_inodes: int) -> None:
        assert root.name == "retrieval"
        self.hard = (hard_bytes, hard_inodes)

    def inspect(self, root: Path, project: int) -> ProjectQuotaReading:
        assert self.attributes[root.stat().st_ino] == (PROJECT_INHERIT, project)
        size, inodes = self.hard
        return ProjectQuotaReading(
            root.stat().st_dev, project, size, size, self.used, inodes, inodes, 3
        )


@pytest.fixture
def kernel(monkeypatch: pytest.MonkeyPatch) -> Kernel:
    fake = Kernel()
    monkeypatch.setattr(fcntl, "ioctl", fake.ioctl)
    return fake


@pytest.fixture
def mount(tmp_path: Path, kernel: Kernel, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "retrieval/config").mkdir(parents=True)
    (tmp_path / "retrieval/password").write_text("synthetic")
    (tmp_path / "retrieval/config/client.conf").write_text("synthetic")
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(os, "sync", lambda: None)
    monkeypatch.setattr(os, "statvfs", lambda path: kernel.volume)
    monkeypatch.setattr(limiter, "_set_limits", kernel.limit)
    monkeypatch.setattr(limiter, "inspect_project_quota", kernel.inspect)
    monkeypatch.setattr(limiter, "project_quota_enforced", lambda text, device: True)
    monkeypatch.setattr(
        limiter,
        "identity_storage",
        lambda path: Storage(path, "/dev/loop9", UUID, 20 * GIB, 20 * GIB),
    )
    return tmp_path


def test_the_whole_installation_gets_the_project_and_finite_limits(
    mount: Path, kernel: Kernel
) -> None:
    record = limiter.limit_storage(mount)

    root = mount / "retrieval"
    for folder in (root, root / "config"):
        assert kernel.attributes[folder.stat().st_ino] == (PROJECT_INHERIT, 42)
    for file in (root / "password", root / "config/client.conf"):
        assert kernel.attributes[file.stat().st_ino] == (0, 42)
    # 15 % of 20 GiB and the margin stay free; the 4096 bytes used are all inside the project.
    assert record["hardBytes"] == LIMIT
    assert record["hardInodes"] == 850
    assert record["projectId"] == 42
    assert record["filesystemUuid"] == UUID
    assert record["device"] == root.stat().st_dev
    assert record["kernelRelease"] == os.uname().release


def test_space_used_outside_the_installation_lowers_the_limit(
    mount: Path, kernel: Kernel
) -> None:
    kernel.volume.f_bfree -= 1025
    # 4100 more bytes outside: the limit is a whole number of KiB, rounded down.
    assert limiter.limit_storage(mount)["hardBytes"] == LIMIT - 5120


def test_running_again_keeps_the_limits_whatever_was_stored_since(
    mount: Path, kernel: Kernel
) -> None:
    first = limiter.limit_storage(mount)
    kernel.used = 9 * GIB
    kernel.volume.f_bfree -= 2 * GIB
    kernel.volume.f_files = 10
    second = limiter.limit_storage(mount)
    assert (second["hardBytes"], second["hardInodes"]) == (
        first["hardBytes"],
        first["hardInodes"],
    )
    assert second["usedBytes"] == 9 * GIB


def test_limits_set_by_hand_above_the_ceiling_are_refused(
    mount: Path, kernel: Kernel
) -> None:
    kernel.hard = (17 * GIB + 1024, 850)
    with pytest.raises(QuotaRefusal, match="quota_limits_unbounded_or_oversized"):
        limiter.limit_storage(mount)
    assert kernel.hard == (17 * GIB + 1024, 850)


def test_half_set_limits_are_refused_not_replaced(mount: Path, kernel: Kernel) -> None:
    kernel.hard = (GIB, 0)
    with pytest.raises(QuotaRefusal, match="quota_limits_unbounded_or_oversized"):
        limiter.limit_storage(mount)
    assert kernel.hard == (GIB, 0)


def test_an_interrupted_assignment_is_finished_by_running_again(
    mount: Path, kernel: Kernel
) -> None:
    root = mount / "retrieval"
    kernel.attributes[root.stat().st_ino] = (PROJECT_INHERIT, 42)
    limiter.limit_storage(mount)
    assert kernel.attributes[(root / "password").stat().st_ino] == (0, 42)


def test_an_entry_of_another_project_is_left_alone(mount: Path, kernel: Kernel) -> None:
    foreign = (mount / "retrieval/password").stat().st_ino
    kernel.attributes[foreign] = (0, 7)
    with pytest.raises(Refusal, match="storage_quota_foreign_project"):
        limiter.limit_storage(mount)
    assert kernel.attributes[foreign] == (0, 7)
    assert kernel.hard == (0, 0)


@pytest.mark.parametrize("kind", ["link", "link_to_folder", "pipe"])
def test_a_link_or_a_pipe_is_refused_and_not_followed(
    mount: Path, kernel: Kernel, tmp_path_factory: pytest.TempPathFactory, kind: str
) -> None:
    outside = tmp_path_factory.mktemp("outside")
    (outside / "film").write_text("library")
    entry = mount / "retrieval/config/entry"
    if kind == "pipe":
        os.mkfifo(entry)
    else:
        entry.symlink_to(outside / "film" if kind == "link" else outside)
    with pytest.raises(Refusal, match="storage_quota_unexpected_entry"):
        limiter.limit_storage(mount)
    assert outside.stat().st_ino not in kernel.attributes
    assert (outside / "film").stat().st_ino not in kernel.attributes
    assert kernel.hard == (0, 0)


def test_another_volume_mounted_on_the_installation_is_refused(
    mount: Path, kernel: Kernel, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = Path.stat

    def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        info = original(path, follow_symlinks=follow_symlinks)
        if path != mount:
            return info
        return os.stat_result((*info[:2], info.st_dev + 1, *info[3:]))

    monkeypatch.setattr(Path, "stat", stat)
    with pytest.raises(Refusal, match="storage_quota_unexpected_entry"):
        limiter.limit_storage(mount)
    assert kernel.attributes == {}
    assert kernel.hard == (0, 0)


def test_a_socket_left_by_a_client_is_skipped(mount: Path, kernel: Kernel) -> None:
    entry = mount / "retrieval/config/left"
    os.mknod(entry, 0o600 | stat.S_IFSOCK)
    assert limiter.limit_storage(mount)["hardBytes"] == LIMIT
    assert entry.stat().st_ino not in kernel.attributes


@pytest.mark.parametrize("where", ["outside", "inside"])
def test_a_volume_without_room_gets_no_limit_and_can_be_retried(
    mount: Path, kernel: Kernel, where: str
) -> None:
    free = kernel.volume.f_bfree
    kernel.volume.f_bfree = GIB // 4
    if where == "inside":
        kernel.used = 4 * (kernel.volume.f_blocks - kernel.volume.f_bfree)
    with pytest.raises(Refusal, match="storage_quota_no_room"):
        limiter.limit_storage(mount)
    assert kernel.hard == (0, 0)
    kernel.volume.f_bfree, kernel.used = free, 4096
    assert limiter.limit_storage(mount)["hardBytes"] == LIMIT


def test_an_installation_that_still_changes_is_refused(
    mount: Path, kernel: Kernel, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = limiter.assign_project

    def busy(root: Path, device: int) -> int:
        changed = original(root, device)
        (root / f"late-{changed}").write_text("written meanwhile")
        return changed

    monkeypatch.setattr(limiter, "assign_project", busy)
    with pytest.raises(Refusal, match="storage_quota_installation_busy"):
        limiter.limit_storage(mount)
    assert kernel.hard == (0, 0)


def test_an_unreadable_folder_is_not_skipped(
    mount: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed = mount / "retrieval/config"
    original = os.open

    def refuse(
        path: str | Path, flags: int, mode: int = 0o777, *, dir_fd: int | None = None
    ) -> int:
        if path == closed.name:
            raise PermissionError
        return original(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", refuse)
    with pytest.raises(PermissionError):
        limiter.assign_project(mount / "retrieval", mount.stat().st_dev)


def test_without_root_rights_nothing_is_read_or_changed(
    mount: Path, kernel: Kernel, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    with pytest.raises(Refusal, match="root_operator_required"):
        limiter.limit_storage(mount)
    assert kernel.attributes == {}


def test_a_volume_mounted_without_limits_is_refused(
    mount: Path, kernel: Kernel, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(limiter, "project_quota_enforced", lambda text, device: False)
    with pytest.raises(Refusal, match="storage_project_quota_not_enforced"):
        limiter.limit_storage(mount)
    assert kernel.attributes == {}


@pytest.mark.parametrize("linked", [False, True])
def test_a_missing_or_linked_installation_is_refused(
    mount: Path, kernel: Kernel, linked: bool
) -> None:
    (mount / "retrieval").rename(mount / "elsewhere")
    if linked:
        (mount / "retrieval").symlink_to(mount / "elsewhere")
    with pytest.raises(Refusal, match="installation_missing"):
        limiter.limit_storage(mount)
    assert kernel.attributes == {}


@pytest.mark.parametrize(
    ("options", "enforced"),
    [
        ("rw,prjquota", True),
        ("rw", False),
        ("rw,noprjquota", False),
        ("rw,usrquota", False),
    ],
)
def test_only_the_option_of_this_filesystem_counts(
    options: str, enforced: bool
) -> None:
    mountinfo = (
        "30 1 8:1 / / rw - ext4 /dev/sda1 rw,prjquota\n"
        "31 30 7:9 / /mnt/films rw,nosuid,nodev,noexec shared:5 - ext4 /dev/loop9 "
        f"{options}\n"
    )
    assert limiter.project_quota_enforced(mountinfo, os.makedev(7, 9)) is enforced
    assert limiter.project_quota_enforced(mountinfo, os.makedev(7, 8)) is False


@pytest.mark.parametrize("status", [0, -1])
def test_the_limits_reach_the_kernel_as_hard_and_soft_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    calls: list[tuple[object, ...]] = []

    class Syscall:
        restype: object = None

        def __call__(self, *args: object) -> int:
            calls.append(args)
            return status

    monkeypatch.setattr(
        ctypes, "CDLL", lambda name, use_errno: SimpleNamespace(syscall=Syscall())
    )
    if status:
        with pytest.raises(OSError, match="quota write failed"):
            limiter._set_limits(tmp_path, 8192, 5)
    else:
        limiter._set_limits(tmp_path, 8192, 5)
    [(number, _, command, project, limits)] = calls
    assert isinstance(number, ctypes.c_long)
    assert number.value == 443
    assert isinstance(command, ctypes.c_uint)
    assert command.value == 0x80000802
    assert isinstance(project, ctypes.c_uint)
    assert project.value == 42
    assert isinstance(limits, bytes)
    assert len(limits) == 72
    assert limiter.QUOTA_LIMITS.unpack(limits) == (8, 8, 0, 5, 5, 0, 0, 0, 5)


def test_the_command_prints_one_json_line(
    mount: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["limit_retrieval_storage.py", str(mount)])
    assert limiter.main() == 0
    [line] = capsys.readouterr().out.splitlines()
    assert json.loads(line)["hardBytes"] == LIMIT


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (Refusal("installation_missing"), "installation_missing"),
        (QuotaRefusal("quota_permission_required"), "quota_permission_required"),
        (OSError("/private/path"), "storage_quota_io"),
    ],
)
def test_a_refusal_is_categorical_and_prints_no_value(
    mount: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    error: Exception,
    reason: str,
) -> None:
    def refuse(path: Path) -> dict[str, object]:
        raise error

    monkeypatch.setattr(limiter, "limit_storage", refuse)
    monkeypatch.setattr("sys.argv", ["limit_retrieval_storage.py", str(mount)])
    assert limiter.main() == 1
    assert capsys.readouterr().out == ""
    assert caplog.messages == [f"retrieval.refused reason={reason}"]
