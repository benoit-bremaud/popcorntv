"""Put a retrieval installation under one hard project quota, then print the measured values.

Owner-run as root, once, after the installation is initialized and before its first session.
It never formats, mounts, deletes or starts anything. Running it again keeps the limits.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__":
    # `-I` keeps the script directory off sys.path; add only this one.
    sys.path.insert(0, str(Path(__file__).absolute().parent))

import argparse
import ctypes
import fcntl
import json
import logging
import os
import stat
import struct

from cache_quota_inspection import (
    ATTRIBUTES,
    GET_FS_ATTRIBUTES,
    PROJECT_INHERIT,
    QUOTACTL_FD,
    ProjectQuotaReading,
    QuotaRefusal,
    cache_quota_ceiling,
    check_quota_limits,
    inspect_project_quota,
)
from local_retrieval import identity_storage
from retrieval_config import MAX_STORAGE, Refusal

LOGGER = logging.getLogger("retrieval")
PROJECT_ID = 42
# Linux UAPI: linux/fs.h FS_IOC_FSSETXATTR and linux/quota.h QCMD(Q_SETQUOTA, PRJQUOTA).
SET_FS_ATTRIBUTES = 0x401C5820
SET_PROJECT_QUOTA = 0x80000802
# struct if_dqblk, then the validity mask of its two limit pairs (QIF_LIMITS).
QUOTA_LIMITS = struct.Struct("=8QI4x")
LIMITS_VALID = 5
# The engine reads the quota, then the volume. A download running between the two must not look
# like space used outside the project.
MEASURE_MARGIN = 256 * 1024**2


def project_quota_enforced(mountinfo: str, device: int) -> bool:
    """Tell whether the filesystem was mounted with project limits, not usage counts only."""
    wanted = f"{os.major(device)}:{os.minor(device)}"
    for line in mountinfo.splitlines():
        mounted, _, filesystem = line.partition(" - ")
        if mounted.split()[2] == wanted:
            return "prjquota" in filesystem.split()[2].split(",")
    return False


def _assign(descriptor: int, device: int) -> bool:
    """Give one open file or folder the project; tell whether it changed."""
    info = os.fstat(descriptor)
    folder = stat.S_ISDIR(info.st_mode)
    if info.st_dev != device or not (folder or stat.S_ISREG(info.st_mode)):
        raise Refusal("storage_quota_unexpected_entry")
    raw = fcntl.ioctl(descriptor, GET_FS_ATTRIBUTES, bytes(ATTRIBUTES.size))
    flags, extent, extents, project, cow, padding = ATTRIBUTES.unpack(raw)
    if project not in (0, PROJECT_ID):
        raise Refusal("storage_quota_foreign_project")
    wanted = flags | PROJECT_INHERIT if folder else flags
    if (flags, project) == (wanted, PROJECT_ID):
        return False
    fcntl.ioctl(
        descriptor,
        SET_FS_ATTRIBUTES,
        ATTRIBUTES.pack(wanted, extent, extents, PROJECT_ID, cow, padding),
    )
    return True


def assign_project(root: Path, device: int) -> int:
    """Give the whole installation the project, without following a link; count the changes."""
    changed = 0

    def refuse(error: OSError) -> None:
        raise error

    # The parent folder comes first: whatever is created in it afterwards inherits the project.
    for _, folders, files, parent in os.fwalk(
        root, onerror=refuse, follow_symlinks=False
    ):
        changed += _assign(parent, device)
        for name in folders + files:
            info = os.stat(name, dir_fd=parent, follow_symlinks=False)
            # A socket cannot be opened and holds no data; a client may leave one behind.
            if stat.S_ISDIR(info.st_mode) or stat.S_ISSOCK(info.st_mode):
                continue
            if not stat.S_ISREG(info.st_mode):
                raise Refusal("storage_quota_unexpected_entry")
            descriptor = os.open(
                name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
            )
            try:
                changed += _assign(descriptor, device)
            finally:
                os.close(descriptor)
    return changed


def _set_limits(root: Path, hard_bytes: int, hard_inodes: int) -> None:
    blocks = hard_bytes // 1024
    limits = QUOTA_LIMITS.pack(
        blocks, blocks, 0, hard_inodes, hard_inodes, 0, 0, 0, LIMITS_VALID
    )
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        library = ctypes.CDLL(None, use_errno=True)
        library.syscall.restype = ctypes.c_long
        status = library.syscall(
            ctypes.c_long(QUOTACTL_FD),
            ctypes.c_int(descriptor),
            ctypes.c_uint(SET_PROJECT_QUOTA),
            ctypes.c_uint(PROJECT_ID),
            limits,
        )
        if status != 0:
            raise OSError(ctypes.get_errno(), "quota write failed")
    finally:
        os.close(descriptor)


def limit_storage(mount: Path) -> dict[str, object]:
    """Assign the project, set the limits when there are none, and return what the kernel reads.

    The byte limit leaves the larger of 15 % and 2 GiB of the volume free (ADR-0048), and
    what already lies outside the installation, and a small margin. The inode limit leaves
    15 % free.
    """
    if os.geteuid() != 0:
        raise Refusal("root_operator_required")
    verified = identity_storage(mount)
    device = mount.stat().st_dev
    mountinfo = Path("/proc/self/mountinfo").read_text(encoding="utf-8")
    if not project_quota_enforced(mountinfo, device):
        raise Refusal("storage_project_quota_not_enforced")
    root = mount / "retrieval"
    if not root.is_dir() or root.is_symlink():
        raise Refusal("installation_missing")
    assign_project(root, device)
    # An entry created during the first pass, in a folder not reached yet, shows up here.
    if assign_project(root, device):
        raise Refusal("storage_quota_installation_busy")
    os.sync()
    reading = inspect_project_quota(root, PROJECT_ID)
    volume = os.statvfs(mount)
    if (reading.hard_bytes, reading.hard_inodes) == (0, 0):
        used = (volume.f_blocks - volume.f_bfree) * volume.f_frsize
        ceiling = cache_quota_ceiling(
            verified.capacity, MAX_STORAGE, max(0, used - reading.used_bytes)
        )
        hard_bytes = (ceiling - MEASURE_MARGIN) // 1024 * 1024
        if hard_bytes < max(1024, reading.used_bytes):
            raise Refusal("storage_quota_no_room")
        _set_limits(root, hard_bytes, volume.f_files * 85 // 100)
        reading = inspect_project_quota(root, PROJECT_ID)
    check_quota_limits(
        reading, cache_quota_ceiling(verified.capacity, MAX_STORAGE, 0), 1
    )
    return _record(reading, verified.uuid)


def _record(reading: ProjectQuotaReading, uuid: str) -> dict[str, object]:
    """Name the values as the owner's qualification record does; this is not that record."""
    return {
        "device": reading.device,
        "filesystemUuid": uuid,
        "hardBytes": reading.hard_bytes,
        "hardInodes": reading.hard_inodes,
        "kernelRelease": os.uname().release,
        "projectId": reading.project_id,
        "usedBytes": reading.used_bytes,
    }


def main() -> int:
    """Print one JSON line, or one categorical refusal."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mount", type=Path)
    args = parser.parse_args()
    try:
        record = limit_storage(args.mount)
    except (Refusal, QuotaRefusal) as error:
        reason = str(error)
    except OSError:
        reason = "storage_quota_io"
    else:
        sys.stdout.write(json.dumps(record, sort_keys=True) + "\n")
        return 0
    # The traceback is deliberately not logged: diagnostics stay categorical.
    LOGGER.error("retrieval.refused reason=%s", reason)
    return 1


if __name__ == "__main__":
    sys.exit(main())
