"""Operator-only disposable ext4 quota experiment; never authorizes runtime activation."""

from __future__ import annotations

import argparse
import errno
import fcntl
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

from cache_quota_guard import REFUSALS as GUARD_REFUSALS
from cache_quota_guard import GuardRefusal, install_guard
from cache_quota_inspection import (
    ATTRIBUTES,
    GET_FS_ATTRIBUTES,
    PROJECT_INHERIT,
    QuotaRefusal,
    inspect_project_quota,
)

MIB = 1024**2
IMAGE_BYTES = 256 * MIB
HARD_BYTES = 16 * MIB
HARD_INODES = 128
PROJECT = 42
WORKER_UID = 65534
SET_FS_ATTRIBUTES = 0x401C5820
SYSTEM_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"
TOOLS = ("mkfs.ext4", "mount", "umount", "chattr", "setquota", "setpriv", "blkid")
OPERATIONS = ("write", "preallocate", "inodes", "directories", "identity", "seed")
LOGGER = logging.getLogger("cache")
WORKER_REFUSALS = GUARD_REFUSALS | frozenset(
    {
        "qualification_worker_identity",
        "qualification_worker_capabilities",
        "qualification_worker_privilege_gain",
        "qualification_short_write",
        "qualification_not_quota_refusal",
        "qualification_hard_limit_exceeded",
        "qualification_limit_not_demonstrated",
        "qualification_inheritance_lost",
        "qualification_retag_unexpected_refusal",
        "qualification_project_escape",
        "qualification_boundary_unexpected_refusal",
        "qualification_writable_outside_boundary",
        "qualification_inheritance_unexpected_refusal",
        "qualification_descendant_project_escape",
        "qualification_worker_budget",
        "qualification_io",
    }
)


def plan(guarded: bool = False) -> dict[str, object]:
    """Describe the fixed experiment without allocating, mounting or reading quotas."""
    return {
        "qualification_only": True,
        "runtime_authorized": False,
        "guard": "supplemental-seccomp" if guarded else "none",
        "image_bytes": IMAGE_BYTES,
        "hard_bytes": HARD_BYTES,
        "hard_inodes": HARD_INODES,
        "project_id": PROJECT,
        "worker_uid": WORKER_UID,
        "operations": list(OPERATIONS),
        "retention": "keep fresh image and evidence directory after unmount",
    }


def require_isolation() -> None:
    """Refuse the host mount/network namespaces and shared mount propagation."""
    if sys.platform != "linux" or os.geteuid() != 0:
        raise QuotaRefusal("qualification_root_required")
    for kind in ("mnt", "net"):
        if os.readlink(f"/proc/self/ns/{kind}") == os.readlink(f"/proc/1/ns/{kind}"):
            raise QuotaRefusal("qualification_private_namespace_required")
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        optional = line.split(" - ", 1)[0].split()[6:]
        if any(field.startswith(("shared:", "master:")) for field in optional):
            raise QuotaRefusal("qualification_shared_mounts")
    interfaces = {
        line.split(":", 1)[0].strip()
        for line in Path("/proc/net/dev").read_text().splitlines()
        if ":" in line
    }
    if interfaces - {"lo"}:
        raise QuotaRefusal("qualification_network_not_empty")


def tool(name: str) -> str:
    """Use system tools only, never a project-local PATH entry."""
    found = shutil.which(name, path=SYSTEM_PATH)
    if found is None:
        raise QuotaRefusal("qualification_tool_missing")
    return found


def command(name: str, *args: str, diagnostic_path: Path | None = None) -> str:
    """Run one bounded local command with no inherited application environment."""
    result = subprocess.run(
        [tool(name), *args],
        env={"PATH": SYSTEM_PATH, "LC_ALL": "C", "PYTHONDONTWRITEBYTECODE": "1"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if result.returncode:
        if diagnostic_path is not None:
            descriptor = os.open(
                diagnostic_path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
            )
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(result.stderr.encode("utf-8")[:65536])
                stream.flush()
                os.fsync(stream.fileno())
        if name == "setpriv":
            for line in result.stderr.splitlines():
                reason = line.removeprefix("cache.quota_qualification_refused reason=")
                if reason in WORKER_REFUSALS:
                    raise QuotaRefusal(
                        f"qualification_child_{reason.removeprefix('qualification_')}"
                    )
        raise QuotaRefusal(f"qualification_command_failed_{name.replace('.', '_')}")
    return result.stdout.strip()


def worker_identity() -> None:
    """Require the fixed unprivileged identity, no groups/capabilities and no-new-privs."""
    if (
        os.getuid() != WORKER_UID
        or os.geteuid() != WORKER_UID
        or os.getgid() != WORKER_UID
        or os.getgroups()
    ):
        raise QuotaRefusal("qualification_worker_identity")
    fields = dict(
        line.split(":", 1)
        for line in Path("/proc/self/status").read_text().splitlines()
        if ":" in line
    )
    for key in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
        if int(fields[key].strip(), 16) != 0:
            raise QuotaRefusal("qualification_worker_capabilities")
    if fields["NoNewPrivs"].strip() != "1":
        raise QuotaRefusal("qualification_worker_privilege_gain")


def bounded_allocation(
    root: Path,
    operation: str,
    byte_budget: int = HARD_BYTES,
    inode_budget: int = HARD_INODES,
) -> dict[str, object]:
    """Require EDQUOT before fixed byte/inode bounds; clean only explicitly created names."""
    created: list[Path] = []
    completed = 0
    denied = False
    try:
        if operation in {"write", "preallocate"}:
            path = root / "allocation"
            with path.open("xb", buffering=0) as stream:
                created.append(path)
                if operation == "preallocate":
                    os.posix_fallocate(stream.fileno(), 0, MIB)
                    completed = 1
                    os.posix_fallocate(stream.fileno(), 0, 2 * HARD_BYTES)
                else:
                    for _ in range(2 * HARD_BYTES // MIB):
                        written = stream.write(bytes(MIB))
                        if written is None or not 0 < written <= MIB:
                            raise QuotaRefusal("qualification_short_write")
                        os.fsync(stream.fileno())
                        completed += 1
        else:
            for index in range(2 * HARD_INODES):
                path = root / f"allocation-{index}"
                if operation == "directories":
                    path.mkdir()
                else:
                    with path.open("xb"):
                        pass
                created.append(path)
                completed += 1
    except OSError as error:
        if error.errno != errno.EDQUOT:
            raise QuotaRefusal("qualification_not_quota_refusal") from None
        denied = True
    finally:
        peak_bytes = root.stat().st_blocks * 512 + sum(
            path.stat().st_blocks * 512 for path in created
        )
        peak_inodes = 1 + len(created)
        for path in reversed(created):
            if operation == "directories":
                path.rmdir()
            else:
                path.unlink()
    if peak_bytes > byte_budget or peak_inodes > inode_budget:
        raise QuotaRefusal("qualification_hard_limit_exceeded")
    if not denied or completed == 0:
        raise QuotaRefusal("qualification_limit_not_demonstrated")
    return {
        "operation": operation,
        "errno": errno.EDQUOT,
        "completed_units": completed,
        "peak_owned_bytes": peak_bytes,
        "peak_owned_inodes": peak_inodes,
    }


def identity_probe(root: Path) -> dict[str, object]:
    """Try project retagging and writes outside the project using the worker identity."""
    path = root / "identity"
    created = False
    try:
        with path.open("xb") as stream:
            created = True
            raw = fcntl.ioctl(
                stream.fileno(), GET_FS_ATTRIBUTES, bytes(ATTRIBUTES.size)
            )
            flags, extent, nextents, project, cow, padding = ATTRIBUTES.unpack(raw)
            if project != PROJECT:
                raise QuotaRefusal("qualification_inheritance_lost")
            changed = ATTRIBUTES.pack(flags, extent, nextents, 0, cow, padding)
            try:
                fcntl.ioctl(stream.fileno(), SET_FS_ATTRIBUTES, changed)
            except OSError as error:
                if error.errno not in {errno.EPERM, errno.EACCES}:
                    raise QuotaRefusal(
                        "qualification_retag_unexpected_refusal"
                    ) from None
            else:
                raise QuotaRefusal("qualification_project_escape")
        inheritance = inheritance_probe(root)
        for target in (
            root.parent.parent / "outside",
            root.parent / "quarantine" / "outside",
        ):
            try:
                with target.open("xb"):
                    pass
            except OSError as error:
                if error.errno != errno.EACCES:
                    raise QuotaRefusal(
                        "qualification_boundary_unexpected_refusal"
                    ) from None
            else:
                target.unlink()
                raise QuotaRefusal("qualification_writable_outside_boundary")
    finally:
        if created:
            path.unlink()
    return {
        "operation": "identity",
        "retag_denied": True,
        "outside_writes_denied": True,
        "inheritance": inheritance,
    }


def inheritance_probe(root: Path) -> str:
    """Try clearing inheritance and retagging the owned directory; inspect any descendants."""
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    original = b""
    cleared = False
    child = root / "inheritance-child"
    child_created = False
    payload_created = False
    try:
        original = fcntl.ioctl(descriptor, GET_FS_ATTRIBUTES, bytes(ATTRIBUTES.size))
        flags, extent, nextents, project, cow, padding = ATTRIBUTES.unpack(original)
        if project != PROJECT or not flags & PROJECT_INHERIT:
            raise QuotaRefusal("qualification_inheritance_lost")
        changed = ATTRIBUTES.pack(
            flags & ~PROJECT_INHERIT, extent, nextents, project, cow, padding
        )
        try:
            fcntl.ioctl(descriptor, SET_FS_ATTRIBUTES, changed)
        except OSError as error:
            if error.errno in {errno.EPERM, errno.EACCES}:
                return "clearing_denied"
            raise QuotaRefusal("qualification_inheritance_unexpected_refusal") from None
        cleared = True
        try:
            fcntl.ioctl(
                descriptor,
                SET_FS_ATTRIBUTES,
                ATTRIBUTES.pack(
                    flags & ~PROJECT_INHERIT, extent, nextents, 0, cow, padding
                ),
            )
        except OSError as error:
            if error.errno not in {errno.EPERM, errno.EACCES}:
                raise QuotaRefusal("qualification_retag_unexpected_refusal") from None
        else:
            raise QuotaRefusal("qualification_project_escape")
        child.mkdir()
        child_created = True
        with (child / "payload").open("xb") as stream:
            payload_created = True
            observed = fcntl.ioctl(
                stream.fileno(), GET_FS_ATTRIBUTES, bytes(ATTRIBUTES.size)
            )
            if ATTRIBUTES.unpack(observed)[3] != PROJECT:
                raise QuotaRefusal("qualification_descendant_project_escape")
        return "cleared_descendants_still_charged"
    finally:
        try:
            if payload_created:
                (child / "payload").unlink()
            if child_created:
                child.rmdir()
            if cleared:
                fcntl.ioctl(descriptor, SET_FS_ATTRIBUTES, original)
        finally:
            os.close(descriptor)


def probe(
    root: Path,
    operation: str,
    byte_budget: int = HARD_BYTES,
    inode_budget: int = HARD_INODES,
    guarded: bool = False,
) -> dict[str, object]:
    """Run only as the unprivileged child; no formatting or quota setter is reachable here."""
    worker_identity()
    if guarded:
        install_guard()
    if operation in {"write", "preallocate", "inodes", "directories"}:
        return bounded_allocation(root, operation, byte_budget, inode_budget)
    if operation == "identity":
        return identity_probe(root)
    if operation == "seed":
        generation = root / "generation"
        generation.mkdir()
        with (generation / "payload").open("xb", buffering=0) as stream:
            os.posix_fallocate(stream.fileno(), 0, 4 * MIB)
            os.fsync(stream.fileno())
        return {"operation": "seed", "bytes": 4 * MIB}
    raise QuotaRefusal("qualification_unknown_probe")


def run_worker(
    workspace: Path, backend: Path, operation: str, guarded: bool = False
) -> dict[str, object]:
    """Launch a fresh, capability-free child from root-owned copied source files."""
    current = inspect_project_quota(backend.parent, PROJECT)
    byte_budget = (
        current.hard_bytes - current.used_bytes + backend.stat().st_blocks * 512
    )
    inode_budget = current.hard_inodes - current.used_inodes + 1
    if not 0 < byte_budget <= HARD_BYTES or not 0 < inode_budget <= HARD_INODES:
        raise QuotaRefusal("qualification_worker_budget")
    try:
        return _run_worker(
            workspace, backend, operation, byte_budget, inode_budget, guarded
        )
    except QuotaRefusal as error:
        raise QuotaRefusal(f"qualification_probe_{operation}_{error}") from None


def _run_worker(
    workspace: Path,
    backend: Path,
    operation: str,
    byte_budget: int,
    inode_budget: int,
    guarded: bool,
) -> dict[str, object]:
    raw = launch_worker(
        workspace,
        operation,
        "--probe",
        operation,
        "--probe-root",
        str(backend),
        "--byte-budget",
        str(byte_budget),
        "--inode-budget",
        str(inode_budget),
        guarded=guarded,
    )
    parsed: object = json.loads(raw)
    if not isinstance(parsed, dict) or parsed.get("operation") != operation:
        raise QuotaRefusal("qualification_worker_report")
    return {str(key): value for key, value in parsed.items()}


def launch_worker(
    workspace: Path, phase: str, *arguments: str, guarded: bool = False
) -> str:
    """Use readable source copies and retain bounded private stderr for failed launches."""
    if phase not in (*OPERATIONS, "launch"):
        raise QuotaRefusal("qualification_unknown_probe")
    return command(
        "setpriv",
        "--reuid=65534",
        "--regid=65534",
        "--clear-groups",
        "--inh-caps=-all",
        "--ambient-caps=-all",
        "--bounding-set=-all",
        "--no-new-privs",
        "/usr/bin/python3",
        "-E",
        "-s",
        str(workspace / "worker" / "cache_quota_qualification.py"),
        *arguments,
        *(("--guarded",) if guarded else ()),
        diagnostic_path=workspace / f"worker-{phase}.stderr",
    )


def prepare_worker(workspace: Path, guarded: bool = False) -> None:
    """Make only the source directory listable, then prove imports before image allocation."""
    source = workspace / "worker"
    source.mkdir(mode=0o755)
    for name in (
        "cache_quota_qualification.py",
        "cache_quota_inspection.py",
        "cache_quota_guard.py",
    ):
        shutil.copyfile(Path(__file__).with_name(name), source / name)
        (source / name).chmod(0o444)
    source.chmod(0o555)
    try:
        observed: object = json.loads(
            launch_worker(workspace, "launch", guarded=guarded)
        )
    except QuotaRefusal as error:
        raise QuotaRefusal(f"qualification_launch_smoke_{error}") from None
    if observed != plan(guarded):
        raise QuotaRefusal("qualification_launch_plan_mismatch")


def set_limits(mount: Path, hard_bytes: int = HARD_BYTES) -> None:
    """Change project 42 only on the newly owned mount, in KiB units."""
    command(
        "setquota",
        "-P",
        str(PROJECT),
        "0",
        str(hard_bytes // 1024),
        "0",
        str(HARD_INODES),
        str(mount),
    )


def mounted_trials(
    workspace: Path, mount: Path, guarded: bool = False
) -> dict[str, object]:
    """Exercise the fixed fresh filesystem; no configured application/backend is used."""
    project = mount / "project"
    project.mkdir(mode=0o755)
    command("chattr", "-p", str(PROJECT), "+P", str(project))
    backend = project / "backend"
    backend.mkdir(mode=0o700)
    os.chown(backend, WORKER_UID, WORKER_UID)
    quarantine = project / "quarantine"
    quarantine.mkdir(mode=0o700)
    (quarantine / "pending").mkdir(mode=0o700)
    project.chmod(0o555)
    mount.chmod(0o555)
    set_limits(mount)
    before = inspect_project_quota(project, PROJECT)
    if before.hard_bytes != HARD_BYTES or before.hard_inodes != HARD_INODES:
        raise QuotaRefusal("qualification_initial_limits")
    results = [
        run_worker(workspace, backend, operation, guarded=guarded)
        for operation in OPERATIONS
    ]
    generation = backend / "generation"
    payload = generation / "payload"
    with payload.open("rb") as held:
        allocated = os.fstat(held.fileno()).st_blocks * 512
        used = inspect_project_quota(project, PROJECT).used_bytes
        empty_slot_bytes = (quarantine / "pending").stat().st_blocks * 512
        generation.rename(quarantine / "pending")
        (quarantine / "pending" / "payload").unlink()
        still_held = inspect_project_quota(project, PROJECT).used_bytes
        if allocated < 4 * MIB or still_held < used - empty_slot_bytes:
            raise QuotaRefusal("qualification_open_descriptor_accounting")
    released = inspect_project_quota(project, PROJECT).used_bytes
    if still_held - released < allocated:
        raise QuotaRefusal("qualification_closed_descriptor_accounting")
    set_limits(mount, HARD_BYTES // 2)
    changed = inspect_project_quota(project, PROJECT)
    if changed.hard_bytes != HARD_BYTES // 2:
        raise QuotaRefusal("qualification_changed_limits_unobserved")
    set_limits(mount)
    return {
        "initial": asdict(before),
        "probes": results,
        "quarantine": {
            "allocated": allocated,
            "held_usage": still_held,
            "closed_usage": released,
        },
        "changed_hard_bytes": changed.hard_bytes,
    }


def qualify(guarded: bool = False) -> dict[str, object]:
    """Create one private fixture, always attempt unmount, retain owned state for diagnosis."""
    require_isolation()
    for name in TOOLS:
        tool(name)
    if shutil.disk_usage("/var/tmp").free < IMAGE_BYTES + 2 * 1024**3:
        raise QuotaRefusal("qualification_host_reserve")
    workspace = Path(tempfile.mkdtemp(prefix="pctv-quota-", dir="/var/tmp"))
    LOGGER.info("cache.quota_fixture path=%s", workspace)
    workspace.chmod(0o711)
    prepare_worker(workspace, guarded=guarded)
    image = workspace / "fixture.ext4"
    with image.open("xb") as stream:
        os.posix_fallocate(stream.fileno(), 0, IMAGE_BYTES)
        os.fsync(stream.fileno())
    image.chmod(0o600)
    mount = workspace / "mount"
    mount.mkdir(mode=0o755)
    command(
        "mkfs.ext4",
        "-F",
        "-q",
        "-b",
        "4096",
        "-m",
        "0",
        "-O",
        "quota,project",
        "-E",
        "quotatype=prjquota,nodiscard,lazy_itable_init=0,lazy_journal_init=0",
        str(image),
    )
    with image.open("r+b") as stream:
        os.posix_fallocate(stream.fileno(), 0, IMAGE_BYTES)
        os.fsync(stream.fileno())
    if image.stat().st_blocks * 512 < IMAGE_BYTES:
        raise QuotaRefusal("qualification_image_reservation_lost")
    uuid = command("blkid", "-p", "-s", "UUID", "-o", "value", str(image))
    if not uuid:
        raise QuotaRefusal("qualification_uuid_missing")
    # Attempt cleanup even if mount reports failure after attaching the loop device.
    try:
        command(
            "mount",
            "-t",
            "ext4",
            "-o",
            "loop,prjquota,nodev,nosuid,noexec",
            str(image),
            str(mount),
        )
        if mount.stat().st_dev == workspace.stat().st_dev:
            raise QuotaRefusal("qualification_mount_missing")
        results = mounted_trials(workspace, mount, guarded=guarded)
        command("umount", str(mount))
        command(
            "mount",
            "-t",
            "ext4",
            "-o",
            "loop,prjquota,nodev,nosuid,noexec",
            str(image),
            str(mount),
        )
        recovered = inspect_project_quota(mount / "project", PROJECT)
        if recovered.hard_bytes != HARD_BYTES or recovered.hard_inodes != HARD_INODES:
            raise QuotaRefusal("qualification_remount_limits_lost")
        results["recovered"] = asdict(recovered)
    finally:
        if os.path.ismount(mount):
            command("umount", str(mount))
    if command("blkid", "-p", "-s", "UUID", "-o", "value", str(image)) != uuid:
        raise QuotaRefusal("qualification_uuid_changed")
    report = {
        **plan(guarded),
        "fixture": str(workspace),
        "uuid": uuid,
        "results": results,
        "unmounted": True,
    }
    (workspace / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main() -> int:
    """Default to a non-mutating plan; execution is an explicit operator action."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-disposable", action="store_true")
    parser.add_argument(
        "--guarded",
        action="store_true",
        help="add the prototype process-local seccomp restriction",
    )
    parser.add_argument("--probe", choices=OPERATIONS, help=argparse.SUPPRESS)
    parser.add_argument("--probe-root", type=Path, help=argparse.SUPPRESS)
    parser.add_argument(
        "--byte-budget", type=int, default=HARD_BYTES, help=argparse.SUPPRESS
    )
    parser.add_argument(
        "--inode-budget", type=int, default=HARD_INODES, help=argparse.SUPPRESS
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        if args.probe is not None:
            if args.probe_root is None or args.run_disposable:
                raise QuotaRefusal("qualification_arguments")
            if (
                not 0 < args.byte_budget <= HARD_BYTES
                or not 0 < args.inode_budget <= HARD_INODES
            ):
                raise QuotaRefusal("qualification_worker_budget")
            report = probe(
                args.probe_root,
                args.probe,
                args.byte_budget,
                args.inode_budget,
                args.guarded,
            )
        elif args.probe_root is not None:
            raise QuotaRefusal("qualification_arguments")
        else:
            if args.run_disposable:
                report = qualify(guarded=args.guarded)
            else:
                if args.guarded:
                    install_guard()
                report = plan(args.guarded)
        sys.stdout.write(json.dumps(report) + "\n")
        return 0
    except (
        QuotaRefusal,
        GuardRefusal,
        OSError,
        subprocess.TimeoutExpired,
        ValueError,
    ) as error:
        reason = (
            str(error)
            if isinstance(error, (QuotaRefusal, GuardRefusal))
            else "qualification_io"
        )
        LOGGER.error("cache.quota_qualification_refused reason=%s", reason)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
