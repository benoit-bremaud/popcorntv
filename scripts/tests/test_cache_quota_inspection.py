"""Exercise quota inspection with disposable directories and a synthetic kernel boundary."""

from __future__ import annotations

import ctypes
import errno
import fcntl
import json
import os
import platform
import sys
from dataclasses import replace
from pathlib import Path

import cache_quota_inspection as quota
import pytest


def reading() -> quota.ProjectQuotaReading:
    return quota.ProjectQuotaReading(1, 42, 4096, 0, 1024, 100, 0, 2)


@pytest.mark.parametrize(
    ("volume", "owner", "outside", "expected"),
    [
        (100 * quota.GIB, 100 * quota.GIB, 0, 85 * quota.GIB),
        (100 * quota.GIB, 30 * quota.GIB, 0, 30 * quota.GIB),
        (10 * quota.GIB, 10 * quota.GIB, quota.GIB, 7 * quota.GIB),
        (quota.GIB, quota.GIB, 0, 0),
        (20 * quota.GIB + 1, 30 * quota.GIB, 0, 17 * quota.GIB),
        (100 * quota.GIB, 100 * quota.GIB, 90 * quota.GIB, 0),
    ],
)
def test_ceiling(volume: int, owner: int, outside: int, expected: int) -> None:
    assert quota.cache_quota_ceiling(volume, owner, outside) == expected


@pytest.mark.parametrize(
    "values", [(0, 1, 0), (1, 1, 2), (-1, 1, 0), (1, 2**63, 0), (True, 1, 0)]
)
def test_invalid_ceiling(values: tuple[int, int, int]) -> None:
    with pytest.raises(quota.QuotaRefusal):
        quota.cache_quota_ceiling(*values)


@pytest.mark.parametrize("soft", [False, True])
def test_finite_limits(soft: bool) -> None:
    sample = reading()
    if soft:
        sample = replace(sample, soft_bytes=4096, soft_inodes=100)
    quota.check_quota_limits(sample, 4096, 100)


@pytest.mark.parametrize(
    "sample",
    [
        replace(reading(), hard_bytes=0),
        replace(reading(), hard_bytes=4097),
        replace(reading(), hard_inodes=0),
        replace(reading(), hard_inodes=99),
        replace(reading(), soft_bytes=1024),
        replace(reading(), soft_inodes=10),
        replace(reading(), used_bytes=4097),
        replace(reading(), used_inodes=101),
        replace(reading(), used_bytes=-1),
    ],
)
def test_unsafe_limits(sample: quota.ProjectQuotaReading) -> None:
    with pytest.raises(quota.QuotaRefusal):
        quota.check_quota_limits(sample, 4096, 100)


def attributes(project: int = 42, flags: int = quota.PROJECT_INHERIT) -> bytes:
    return quota.ATTRIBUTES.pack(flags, 0, 0, project, 0, bytes(8))


def test_bound_read_and_units(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []

    def ioctl(fd: int, operation: int, buffer: bytes) -> bytes:
        assert operation == quota.GET_FS_ATTRIBUTES
        assert len(buffer) == 28
        assert os.fstat(fd).st_ino == tmp_path.stat().st_ino
        seen.append(fd)
        return attributes()

    def limits(fd: int, project: int) -> quota._Quota:
        assert fd == seen[0]
        assert project == 42
        os.fstat(fd)
        return quota._Quota(4, 4, 2049, 100, 100, 3, 0, 0, 15)

    monkeypatch.setattr(fcntl, "ioctl", ioctl)
    monkeypatch.setattr(quota, "_read_limits", limits)
    result = quota.inspect_project_quota(tmp_path, 42)
    assert result == quota.ProjectQuotaReading(
        tmp_path.stat().st_dev, 42, 4096, 4096, 2049, 100, 100, 3
    )
    with pytest.raises(OSError):
        os.fstat(seen[0])


@pytest.mark.parametrize("raw", [attributes(43), attributes(flags=0), b"short"])
def test_untrusted_attributes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: bytes
) -> None:
    monkeypatch.setattr(fcntl, "ioctl", lambda *_: raw)
    with pytest.raises(quota.QuotaRefusal):
        quota.inspect_project_quota(tmp_path, 42)


@pytest.mark.parametrize("project", [0, -1, 2**32, True])
def test_invalid_project(tmp_path: Path, project: int) -> None:
    with pytest.raises(quota.QuotaRefusal, match="quota_project_invalid"):
        quota.inspect_project_quota(tmp_path, project)


@pytest.mark.parametrize("path", [Path("/"), Path("relative"), Path("/tmp/../other")])
def test_invalid_root(path: Path) -> None:
    with pytest.raises(quota.QuotaRefusal, match="quota_root_invalid"):
        quota.inspect_project_quota(path, 42)


def test_symlink_component(tmp_path: Path) -> None:
    (tmp_path / "actual").mkdir()
    (tmp_path / "alias").symlink_to(tmp_path / "actual", target_is_directory=True)
    with pytest.raises(quota.QuotaRefusal, match="quota_inspection_unavailable"):
        quota.inspect_project_quota(tmp_path / "alias", 42)


@pytest.mark.parametrize("error", [errno.EPERM, errno.EACCES, errno.EOPNOTSUPP])
def test_kernel_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: int
) -> None:
    def denied(*args: object) -> bytes:
        raise OSError(error, "private host details")

    monkeypatch.setattr(fcntl, "ioctl", denied)
    reason = (
        "quota_permission_required"
        if error in {errno.EPERM, errno.EACCES}
        else "quota_inspection_unavailable"
    )
    with pytest.raises(quota.QuotaRefusal, match=f"^{reason}$"):
        quota.inspect_project_quota(tmp_path, 42)


def test_kernel_refusal_before_attributes_carries_no_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(*args: object) -> bytes:
        raise OSError(errno.EACCES, "private host details")

    monkeypatch.setattr(fcntl, "ioctl", denied)
    with pytest.raises(quota.QuotaRefusal) as caught:
        quota.inspect_project_quota(tmp_path, 42)
    assert not isinstance(caught.value, quota.QuotaLimitsDenied)


@pytest.mark.parametrize("error", [errno.EPERM, errno.EACCES])
def test_denied_limits_after_inheritance_keep_the_held_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: int
) -> None:
    monkeypatch.setattr(fcntl, "ioctl", lambda *_: attributes())

    def denied(fd: int, project: int) -> quota._Quota:
        raise OSError(error, "private host details")

    monkeypatch.setattr(quota, "_read_limits", denied)
    with pytest.raises(
        quota.QuotaLimitsDenied, match="^quota_permission_required$"
    ) as caught:
        quota.inspect_project_quota(tmp_path, 42)
    held = tmp_path.stat()
    assert (caught.value.device, caught.value.inode) == (held.st_dev, held.st_ino)
    assert caught.value.project_id == 42
    assert isinstance(caught.value, quota.QuotaRefusal)
    assert "private" not in repr(caught.value)
    assert caught.value.__cause__ is None


@pytest.mark.parametrize("raw", [attributes(43), attributes(flags=0)])
def test_denied_limits_never_vouch_for_an_uninherited_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: bytes
) -> None:
    monkeypatch.setattr(fcntl, "ioctl", lambda *_: raw)

    def unreachable(fd: int, project: int) -> quota._Quota:
        raise AssertionError

    monkeypatch.setattr(quota, "_read_limits", unreachable)
    with pytest.raises(
        quota.QuotaRefusal, match="quota_project_not_inherited"
    ) as caught:
        quota.inspect_project_quota(tmp_path, 42)
    assert not isinstance(caught.value, quota.QuotaLimitsDenied)


def test_other_limit_errors_stay_unavailable_without_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fcntl, "ioctl", lambda *_: attributes())

    def failing(fd: int, project: int) -> quota._Quota:
        raise OSError(errno.EOPNOTSUPP, "private host details")

    monkeypatch.setattr(quota, "_read_limits", failing)
    with pytest.raises(
        quota.QuotaRefusal, match="^quota_inspection_unavailable$"
    ) as caught:
        quota.inspect_project_quota(tmp_path, 42)
    assert not isinstance(caught.value, quota.QuotaLimitsDenied)


@pytest.mark.parametrize(("status", "valid"), [(0, 15), (0, 7), (-1, 15)])
def test_read_only_syscall(
    monkeypatch: pytest.MonkeyPatch, status: int, valid: int
) -> None:
    class Syscall:
        restype: object = None

        def __call__(
            self,
            number: ctypes.c_long,
            fd: ctypes.c_int,
            command: ctypes.c_uint,
            project: ctypes.c_uint,
            result: ctypes.c_void_p,
        ) -> int:
            assert (number.value, fd.value, command.value, project.value) == (
                443,
                12,
                0x80000702,
                42,
            )
            target = ctypes.cast(result, ctypes.POINTER(quota._Quota)).contents
            target.valid = valid
            target.block_hard = 4
            ctypes.set_errno(errno.EPERM)
            return status

    class Library:
        syscall = Syscall()

    def library(name: object, *, use_errno: bool) -> Library:
        assert name is None
        assert use_errno
        return Library()

    monkeypatch.setattr(ctypes, "CDLL", library)
    monkeypatch.setattr(platform, "machine", lambda: "aarch64")
    if status:
        with pytest.raises(OSError) as caught:
            quota._read_limits(12, 42)
        assert caught.value.errno == errno.EPERM
    elif valid != 15:
        with pytest.raises(quota.QuotaRefusal, match="quota_fields_incomplete"):
            quota._read_limits(12, 42)
    else:
        assert quota._read_limits(12, 42).block_hard == 4


def test_unknown_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(platform, "machine", lambda: "unknown")
    with pytest.raises(quota.QuotaRefusal, match="quota_platform_unsupported"):
        quota._read_limits(12, 42)


def test_unknown_abi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(platform, "machine", lambda: "aarch64")
    monkeypatch.setattr(ctypes, "sizeof", lambda _: 64)
    with pytest.raises(quota.QuotaRefusal, match="quota_abi_unsupported"):
        quota._read_limits(12, 42)


def test_cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(sys, "argv", ["inspect", "/private/root", "--project-id", "42"])
    monkeypatch.setattr(quota, "inspect_project_quota", lambda *_: reading())
    assert quota.main() == 0
    assert json.loads(capsys.readouterr().out)["inspection_only"] is True

    def refused(*args: object) -> quota.ProjectQuotaReading:
        raise quota.QuotaRefusal("quota_permission_required")

    monkeypatch.setattr(quota, "inspect_project_quota", refused)
    assert quota.main() == 1
    assert capsys.readouterr().out == ""
    assert "quota_permission_required" in caplog.text
    assert "/private/root" not in caplog.text
