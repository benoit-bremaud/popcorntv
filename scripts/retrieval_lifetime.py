"""Consume native admission or withdraw one owned cgroup; never grant acquisition authority."""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal
from uuid import UUID

_ROOT_UID = 0
_LIMIT = 8192
_RECORD_DIRECTORY = "etc/popcorntv/retrieval-lifetime"
_CGROUP_DIRECTORY = "sys/fs/cgroup"
# One file, renamed once: the start or the closing wins, never both.
_ADMIT, _SPENT, _REVOKED = "admit.json", "spent.json", "revoked.json"
# Linux hides the namespaces of process 1 from uid 1000, so the root helper records them.
_HOST = "host-namespaces"
_NAMESPACES = ("mnt", "cgroup")


class LifetimeRefusal(RuntimeError):
    """Categorical failure without private paths or raw operating-system diagnostics."""


def generation_path(token: str) -> str:
    """Derive the only supported new systemd slice hierarchy from a canonical UUID4 token."""
    if not isinstance(token, str) or re.fullmatch(r"[0-9a-f]{32}", token) is None:
        raise LifetimeRefusal("lifetime_generation_invalid")
    if UUID(hex=token).version != 4:
        raise LifetimeRefusal("lifetime_generation_invalid")
    return f"/retrieval.slice/retrieval-writer.slice/retrieval-writer-{token}.slice"


@dataclass(frozen=True)
class LifetimeBinding:
    """Root-provisioned ownership, not a qualification certificate or app-supplied selector."""

    generation: str
    installation_id: str
    storage_id: str
    client_id: str
    boot_id: str
    device: str
    inode: str
    kind: str = "popcorntv-writer-withdrawal-v1"

    def encode(self) -> str:
        if any(
            re.fullmatch(r"[1-9][0-9]{0,19}", value) is None or int(value) >= 2**64
            for value in (self.device, self.inode)
        ):
            raise LifetimeRefusal("lifetime_record_invalid")
        return _encode(self, "popcorntv-writer-withdrawal-v1")

    def permit(self) -> EnginePermit:
        """The start permit of the same session, known before the writer group exists."""
        return EnginePermit(
            self.generation,
            self.installation_id,
            self.storage_id,
            self.client_id,
            self.boot_id,
        )


@dataclass(frozen=True)
class EnginePermit:
    """One engine start in one boot. The writer group is not named: it starts later."""

    generation: str
    installation_id: str
    storage_id: str
    client_id: str
    boot_id: str
    kind: str = "popcorntv-engine-permit-v1"

    def encode(self) -> str:
        return _encode(self, "popcorntv-engine-permit-v1")


def _encode(value: LifetimeBinding | EnginePermit, kind: str) -> str:
    generation_path(value.generation)
    if (
        value.kind != kind
        or re.fullmatch(r"[0-9a-f]{16}", value.installation_id) is None
        or re.fullmatch(r"[0-9a-f]{64}", value.client_id) is None
    ):
        raise LifetimeRefusal("lifetime_record_invalid")
    for item in (value.storage_id, value.boot_id):
        try:
            parsed = UUID(item)
            if str(parsed) != item or not parsed.int:
                raise ValueError
        except ValueError:
            raise LifetimeRefusal("lifetime_record_invalid") from None
    return json.dumps(asdict(value), sort_keys=True, separators=(",", ":")) + "\n"


def _owned(
    value: os.stat_result, *, directory: bool, device: int | None = None
) -> None:
    valid_type = (
        stat.S_ISDIR(value.st_mode) if directory else stat.S_ISREG(value.st_mode)
    )
    if (
        not valid_type
        or value.st_uid != _ROOT_UID
        or value.st_mode & 0o022
        or (not directory and value.st_nlink != 1)
        or (device is not None and value.st_dev != device)
    ):
        raise LifetimeRefusal("lifetime_object_invalid")


@contextmanager
def _directory(root: Path, relative: str) -> Iterator[int]:
    # Every component is fixed or derived from generation_path, never supplied as a CLI path.
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        _owned(os.fstat(fd), directory=True)
        for part in relative.split("/"):
            next_fd = os.open(
                part,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=fd,
            )
            os.close(fd)
            fd = next_fd
            _owned(os.fstat(fd), directory=True)
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _file(
    parent: int, name: str, *, write: bool = False, device: int | None = None
) -> Iterator[int]:
    flags = os.O_WRONLY if write else os.O_RDONLY
    fd = os.open(
        name, flags | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=parent
    )
    try:
        _owned(os.fstat(fd), directory=False, device=device)
        yield fd
    finally:
        os.close(fd)


def _read(parent: int, name: str, *, device: int | None = None) -> str:
    with _file(parent, name, device=device) as fd:
        raw = os.read(fd, _LIMIT + 1)
        if len(raw) > _LIMIT:
            raise LifetimeRefusal("lifetime_read_over_budget")
        try:
            return raw.decode("ascii")
        except UnicodeDecodeError:
            raise LifetimeRefusal("lifetime_record_invalid") from None


def _record(parent: int, token: str) -> LifetimeBinding:
    return _decode(_read(parent, token + ".json"), token, LifetimeBinding)


def _decode[Record: (LifetimeBinding, EnginePermit)](
    raw: str, token: str, record: type[Record]
) -> Record:
    try:
        value = json.loads(raw)
        if (
            not isinstance(value, dict)
            or set(value) != set(record.__dataclass_fields__)
            or any(not isinstance(item, str) for item in value.values())
        ):
            raise ValueError
        binding = record(**value)
        if binding.encode() != raw or binding.generation != token:
            raise ValueError
        return binding
    except (ValueError, TypeError, RecursionError):
        raise LifetimeRefusal("lifetime_record_invalid") from None


def _namespaces(process: Path) -> str:
    return "".join(os.readlink(process / "ns" / name) + "\n" for name in _NAMESPACES)


def _kernel_scope(
    root: Path, device: int, target: str, *, host: str | None = None
) -> str:
    """Require the host namespaces: read by root itself, or given from its own record."""
    proc = root / "proc"
    if _namespaces(proc / "self") != (
        _namespaces(proc / "1") if host is None else host
    ):
        raise LifetimeRefusal("lifetime_namespace_invalid")
    with (proc / "self/mountinfo").open("rb") as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise LifetimeRefusal("lifetime_mount_invalid")
    mountinfo = raw.decode("ascii")
    entries = []
    for line in mountinfo.splitlines():
        fields = line.split()
        if len(fields) >= 10 and fields[4] == "/sys/fs/cgroup":
            entries.append(fields)
    if len(entries) != 1:
        raise LifetimeRefusal("lifetime_mount_invalid")
    entry = entries[0]
    separator = entry.index("-")
    if (
        entry[3] != "/"
        or entry[separator + 1] != "cgroup2"
        or entry[2] != f"{os.major(device)}:{os.minor(device)}"
    ):
        raise LifetimeRefusal("lifetime_mount_invalid")
    with (proc / "self/cgroup").open("rb") as stream:
        own = stream.read(_LIMIT + 1).decode("ascii")
    if len(own) > _LIMIT:
        raise LifetimeRefusal("lifetime_read_over_budget")
    if not own.startswith("0::/") or own.count("\n") != 1:
        raise LifetimeRefusal("lifetime_namespace_invalid")
    own_path = own.removeprefix("0::").strip()
    if own_path == target or own_path.startswith(target + "/"):
        raise LifetimeRefusal("lifetime_helper_inside_target")
    with (proc / "sys/kernel/random/boot_id").open("rb") as stream:
        return stream.read(128).decode("ascii").strip()


def _empty(parent: int, device: int) -> bool:
    raw = _read(parent, "cgroup.events", device=device)
    rows = raw.splitlines()
    if len(rows) != 2 or set(rows) not in (
        {"populated 0", "frozen 0"},
        {"populated 0", "frozen 1"},
        {"populated 1", "frozen 0"},
        {"populated 1", "frozen 1"},
    ):
        raise LifetimeRefusal("lifetime_events_invalid")
    return "populated 0" in rows


def withdraw(
    token: str,
    *,
    _root: Path = Path("/"),
    _monotonic: Callable[[], float] = time.monotonic,
    _sleep: Callable[[float], None] = time.sleep,
) -> dict[str, object]:
    """One fixed kill and bounded empty-tree observation; no later-admission or retirement grant.

    Private filesystem/clock arguments support synthetic tests only; the CLI exposes none.
    The root-owned installed bundle and generation record must be independently provisioned.
    """
    _root_required()
    path = generation_path(token)
    try:
        with _directory(_root, _RECORD_DIRECTORY) as records:
            binding = _record(records, token)
        with _directory(_root, _CGROUP_DIRECTORY) as tree:
            device = os.fstat(tree).st_dev
            if _kernel_scope(_root, device, path) != binding.boot_id:
                raise LifetimeRefusal("lifetime_boot_changed")
        relative = _CGROUP_DIRECTORY + path
        with _directory(_root, relative) as parent:
            identity = os.fstat(parent)
            if (str(identity.st_dev), str(identity.st_ino)) != (
                binding.device,
                binding.inode,
            ):
                raise LifetimeRefusal("lifetime_parent_changed")
            if _read(parent, "cgroup.type", device=device) != "domain\n":
                raise LifetimeRefusal("lifetime_domain_required")
            # Refuse malformed observations before the one irreversible operation.
            _empty(parent, device)
            with _file(parent, "cgroup.kill", write=True, device=device) as kill:
                if os.write(kill, b"1") != 1:
                    raise LifetimeRefusal("lifetime_write_uncertain")
            deadline = _monotonic() + 5.0
            while not _empty(parent, device):
                if _monotonic() >= deadline:
                    raise LifetimeRefusal("lifetime_withdrawal_timeout")
                _sleep(0.05)
            with _directory(_root, relative) as current:
                found = os.fstat(current)
                if (found.st_dev, found.st_ino) != (identity.st_dev, identity.st_ino):
                    raise LifetimeRefusal("lifetime_parent_changed")
            if _kernel_scope(_root, device, path) != binding.boot_id:
                raise LifetimeRefusal("lifetime_boot_changed")
        return {
            "generation": token,
            "populated": False,
            "runtime_authorized": False,
            "cache_retirement_authorized": False,
        }
    except (OSError, ValueError, UnicodeError, IndexError):
        raise LifetimeRefusal("lifetime_kernel_or_record_unavailable") from None


def _exists(parent: int, name: str) -> bool:
    try:
        os.stat(name, dir_fd=parent, follow_symlinks=False)
        return True
    except FileNotFoundError:
        return False


def _create(parent: int, name: str, content: bytes) -> None:
    """Create one public root file, never replacing another."""
    fd = os.open(
        name,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o644,
        dir_fd=parent,
    )
    try:
        os.fchmod(fd, 0o644)
        if os.write(fd, content) != len(content):
            raise LifetimeRefusal("lifetime_write_uncertain")
        os.fsync(fd)
    finally:
        os.close(fd)
    os.fsync(parent)


def _refuse_used(latch: int) -> None:
    for name, code in ((_SPENT, "spent"), (_REVOKED, "revoked")):
        if _exists(latch, name):
            raise LifetimeRefusal("lifetime_admission_" + code)


def _latch(token: str) -> str:
    generation_path(token)
    return "run/retrieval-native-" + token


def _root_required() -> None:
    if os.getuid() != 0 or os.geteuid() != 0:
        raise LifetimeRefusal("lifetime_root_required")


@contextmanager
def exact_modes() -> Iterator[None]:
    """The umask of the owner's shell must not decide who can enter a new folder."""
    mask = os.umask(0)
    try:
        yield
    finally:
        os.umask(mask)


def issue_permit(permit: EnginePermit, *, _root: Path = Path("/")) -> None:
    """Allow one engine start. The generation is issued once: nothing here is ever replaced."""
    _root_required()
    content = permit.encode().encode("ascii")
    name = _latch(permit.generation).removeprefix("run/")
    try:
        with (
            _directory(_root, "run") as run,
            _directory(_root, _CGROUP_DIRECTORY) as tree,
        ):
            scope = _kernel_scope(
                _root, os.fstat(tree).st_dev, generation_path(permit.generation)
            )
            if scope != permit.boot_id:
                raise LifetimeRefusal("lifetime_boot_changed")
            try:
                # Root owns the folder and it holds no secret: the engine only reads it.
                with exact_modes():
                    os.mkdir(name, mode=0o755, dir_fd=run)
            except FileExistsError:
                raise LifetimeRefusal("lifetime_admission_exists") from None
            with _directory(_root, _latch(permit.generation)) as latch:
                _create(latch, _ADMIT, content)
            os.fsync(run)
    except OSError:
        raise LifetimeRefusal("lifetime_kernel_or_record_unavailable") from None


def consume_admission(token: str, *, _root: Path = Path("/")) -> dict[str, object]:
    """Spend the start permit by renaming it; uncertainty never restores admission.

    `revoke_admission` renames the same file, so only one of the two can win.
    This permits only the native service's initial start check, not client start or acquisition.
    The writer group does not exist yet: it can start only after this service.
    Private filesystem substitution exists solely for synthetic tests. No rearm operation exists.
    """
    _root_required()
    path = generation_path(token)
    try:
        with (
            _directory(_root, _latch(token)) as latch,
            _directory(_root, _CGROUP_DIRECTORY) as tree,
        ):
            _refuse_used(latch)
            try:
                permit = _decode(_read(latch, _ADMIT), token, EnginePermit)
                device = os.fstat(tree).st_dev
                if _kernel_scope(_root, device, path) != permit.boot_id:
                    raise LifetimeRefusal("lifetime_boot_changed")
                os.rename(_ADMIT, _SPENT, src_dir_fd=latch, dst_dir_fd=latch)
            except FileNotFoundError:
                # Another start or a closing renamed it first.
                _refuse_used(latch)
                raise
            # Never undo the rename, including fsync/readback/namespace failures.
            os.fsync(latch)
            if _decode(_read(latch, _SPENT), token, EnginePermit) != permit:
                raise LifetimeRefusal("lifetime_admission_mismatch")
            if _kernel_scope(_root, device, path) != permit.boot_id:
                raise LifetimeRefusal("lifetime_boot_changed")
            _create(latch, _HOST, _namespaces(_root / "proc/1").encode("ascii"))
        return {
            "generation": token,
            "admission_consumed": True,
            "runtime_authorized": False,
            "cache_retirement_authorized": False,
        }
    except (OSError, ValueError, UnicodeError, IndexError):
        raise LifetimeRefusal("lifetime_kernel_or_record_unavailable") from None


def revoke_admission(
    token: str, *, _root: Path = Path("/")
) -> Literal["revoked", "spent", "absent"]:
    """Prevent a start that has not happened yet, whatever the permit contains.

    `spent` means that the engine may have started. `absent` is normal after a reboot, but proves
    nothing about the engine: the caller must also prove that its unit is inactive, without a job.
    """
    _root_required()
    relative = _latch(token)
    try:
        with _directory(_root, relative) as latch:
            try:
                # Look for a used permit first: a start may rename the fresh one at any moment.
                used = _exists(latch, _SPENT) or _exists(latch, _REVOKED)
                if used and _exists(latch, _ADMIT):
                    _refuse_used(latch)
                os.rename(_ADMIT, _REVOKED, src_dir_fd=latch, dst_dir_fd=latch)
            except FileNotFoundError:
                if _exists(latch, _SPENT):
                    return "spent"
                if not _exists(latch, _REVOKED):
                    return "absent"
            os.fsync(latch)
            return "revoked"
    except FileNotFoundError:
        return "absent"
    except OSError:
        raise LifetimeRefusal("lifetime_kernel_or_record_unavailable") from None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    operations = parser.add_mutually_exclusive_group()
    operations.add_argument("--withdraw", metavar="GENERATION")
    operations.add_argument("--consume-admission", metavar="GENERATION")
    args = parser.parse_args()
    try:
        result = (
            withdraw(args.withdraw)
            if args.withdraw is not None
            else consume_admission(args.consume_admission)
            if args.consume_admission is not None
            else {
                "operation": "plan",
                "runtime_authorized": False,
                "requires": "root-owned installed bundle, exact record and qualified external admission",
            }
        )
        print(json.dumps(result, sort_keys=True))
        return 0
    except LifetimeRefusal as error:
        print(json.dumps({"refused": str(error)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
