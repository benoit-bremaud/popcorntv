"""Read Linux project quota limits; inspection never authorizes cache activation."""

from __future__ import annotations

import argparse
import ctypes
import errno
import fcntl
import json
import logging
import os
import platform
import struct
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

LOGGER = logging.getLogger("cache")
# Linux UAPI: asm-generic/x86_64 syscall tables, linux/fs.h and linux/quota.h.
QUOTACTL_FD = 443
GET_PROJECT_QUOTA = (0x800007 << 8) | 2
GET_FS_ATTRIBUTES = 0x801C581F
PROJECT_INHERIT = 0x200
ATTRIBUTES = struct.Struct("=5I8s")
GIB = 1024**3


class QuotaRefusal(RuntimeError):
    """Categorical inspection failure with no host path or raw kernel error."""


class QuotaLimitsDenied(QuotaRefusal):
    """The held directory proved project inheritance, but its limits remain unknown."""

    def __init__(self, directory: os.stat_result, project_id: int) -> None:
        super().__init__("quota_permission_required")
        self.device = directory.st_dev
        self.inode = directory.st_ino
        self.project_id = project_id


class _Quota(ctypes.Structure):
    _fields_ = [
        ("block_hard", ctypes.c_uint64),
        ("block_soft", ctypes.c_uint64),
        ("space", ctypes.c_uint64),
        ("inode_hard", ctypes.c_uint64),
        ("inode_soft", ctypes.c_uint64),
        ("inodes", ctypes.c_uint64),
        ("block_time", ctypes.c_uint64),
        ("inode_time", ctypes.c_uint64),
        ("valid", ctypes.c_uint32),
    ]


@dataclass(frozen=True)
class ProjectQuotaReading:
    """A descriptor-bound kernel reading, not a bind/mount/enforcement attestation."""

    device: int
    project_id: int
    hard_bytes: int
    soft_bytes: int
    used_bytes: int
    hard_inodes: int
    soft_inodes: int
    used_inodes: int
    inspection_only: Literal[True] = True


def _quantity(value: int) -> None:
    if type(value) is not int or value < 0 or value > 2**63 - 1:
        raise QuotaRefusal("quota_quantity_invalid")


def cache_quota_ceiling(volume_bytes: int, owner_bytes: int, outside_bytes: int) -> int:
    """Round reserve upward, preserving ADR-0044's 15% and #328's 2 GiB floor."""
    for value in (volume_bytes, owner_bytes, outside_bytes):
        _quantity(value)
    if volume_bytes == 0 or outside_bytes > volume_bytes:
        raise QuotaRefusal("quota_volume_invalid")
    reserve = max((volume_bytes * 15 + 99) // 100, 2 * GIB)
    return max(0, min(owner_bytes, volume_bytes - reserve - outside_bytes))


def check_quota_limits(
    reading: ProjectQuotaReading, ceiling_bytes: int, minimum_inodes: int
) -> None:
    """Reject unsafe limits; this does not prove enforcement, bind isolation or tag immutability."""
    for value in (
        ceiling_bytes,
        minimum_inodes,
        reading.hard_bytes,
        reading.soft_bytes,
        reading.used_bytes,
        reading.hard_inodes,
        reading.soft_inodes,
        reading.used_inodes,
    ):
        _quantity(value)
    if not 0 < reading.hard_bytes <= ceiling_bytes or reading.hard_inodes < max(
        1, minimum_inodes
    ):
        raise QuotaRefusal("quota_limits_unbounded_or_oversized")
    if reading.soft_bytes not in (0, reading.hard_bytes) or reading.soft_inodes not in (
        0,
        reading.hard_inodes,
    ):
        raise QuotaRefusal("quota_soft_limit_ambiguous")
    if (
        reading.used_bytes > reading.hard_bytes
        or reading.used_inodes > reading.hard_inodes
    ):
        raise QuotaRefusal("quota_already_exceeded")


def _open_directory(path: Path) -> int:
    if not path.is_absolute() or path == Path("/") or ".." in path.parts:
        raise QuotaRefusal("quota_root_invalid")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    current = os.open("/", flags)
    try:
        for component in path.parts[1:]:
            child = os.open(component, flags, dir_fd=current)
            os.close(current)
            current = child
        return current
    except OSError:
        os.close(current)
        raise


def _read_limits(fd: int, project_id: int) -> _Quota:
    if sys.platform != "linux" or platform.machine() not in {"x86_64", "aarch64"}:
        raise QuotaRefusal("quota_platform_unsupported")
    if ctypes.sizeof(_Quota) != 72 or _Quota.valid.offset != 64:
        raise QuotaRefusal("quota_abi_unsupported")
    library = ctypes.CDLL(None, use_errno=True)
    library.syscall.restype = ctypes.c_long
    result = _Quota()
    status = library.syscall(
        ctypes.c_long(QUOTACTL_FD),
        ctypes.c_int(fd),
        ctypes.c_uint(GET_PROJECT_QUOTA),
        ctypes.c_uint(project_id),
        ctypes.pointer(result),
    )
    if int(status) != 0:
        raise OSError(ctypes.get_errno(), "quota read failed")
    if int(result.valid) & 0xF != 0xF:
        raise QuotaRefusal("quota_fields_incomplete")
    return result


def inspect_project_quota(path: Path, project_id: int) -> ProjectQuotaReading:
    """Read GETXATTR and Q_GETQUOTA on one held directory; never issue a setter syscall."""
    if type(project_id) is not int or not 0 < project_id <= 0xFFFFFFFF:
        raise QuotaRefusal("quota_project_invalid")
    fd = -1
    try:
        fd = _open_directory(path)
        raw = fcntl.ioctl(fd, GET_FS_ATTRIBUTES, bytes(ATTRIBUTES.size))
        flags, _, _, observed, _, _ = ATTRIBUTES.unpack(raw)
        if observed != project_id or not flags & PROJECT_INHERIT:
            raise QuotaRefusal("quota_project_not_inherited")
        try:
            limits = _read_limits(fd, project_id)
        except OSError as error:
            if error.errno in {errno.EPERM, errno.EACCES}:
                raise QuotaLimitsDenied(os.fstat(fd), observed) from None
            raise
        return ProjectQuotaReading(
            device=os.fstat(fd).st_dev,
            project_id=observed,
            hard_bytes=int(limits.block_hard) * 1024,
            soft_bytes=int(limits.block_soft) * 1024,
            used_bytes=int(limits.space),
            hard_inodes=int(limits.inode_hard),
            soft_inodes=int(limits.inode_soft),
            used_inodes=int(limits.inodes),
        )
    except (OSError, struct.error) as error:
        if isinstance(error, OSError) and error.errno in {errno.EPERM, errno.EACCES}:
            raise QuotaRefusal("quota_permission_required") from None
        raise QuotaRefusal("quota_inspection_unavailable") from None
    finally:
        if fd >= 0:
            os.close(fd)


def main() -> int:
    """Emit inspection-only JSON; privileged mounted-volume qualification is operator-run."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_root", type=Path)
    parser.add_argument("--project-id", type=int, required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        reading = inspect_project_quota(args.project_root, args.project_id)
    except QuotaRefusal as error:
        LOGGER.error("cache.quota_inspection_refused reason=%s", error)
        return 1
    sys.stdout.write(json.dumps(asdict(reading)) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
