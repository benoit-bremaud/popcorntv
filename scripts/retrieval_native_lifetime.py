"""Measure current writer containment without granting runtime or retirement authority."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import retrieval_lifetime as lifetime
from retrieval_client import Executor, bounded_exchange
from retrieval_config import Refusal
from retrieval_service import LifetimeServicePackage, build_lifetime_service_package
from retrieval_writer import WriterIncarnation

_ROOT = Path("/")


def _sole_client(parent: int, device: int, path: str, client: WriterIncarnation) -> int:
    """Count processes, not threads. Helpers must have exited at this boundary."""
    leaf = "docker-" + client.anchor.client_id + ".scope"

    def processes(fd: int) -> bytes:
        # A partial proc listing must never look like the complete singleton set.
        with (
            lifetime._file(fd, "cgroup.procs", device=device) as handle,
            os.fdopen(handle, "rb", closefd=False) as stream,
        ):
            return stream.read(8193)

    def descendants(fd: int) -> list[str]:
        rows = lifetime._read(fd, "cgroup.stat", device=device).splitlines()
        return [row for row in rows if row.split()[:1] == ["nr_descendants"]]

    if descendants(parent) != ["nr_descendants 1"] or processes(parent):
        raise ValueError
    with lifetime._directory(
        _ROOT, lifetime._CGROUP_DIRECTORY + path + "/" + leaf
    ) as scope:
        info = os.fstat(scope)
        if (
            info.st_dev != device
            or descendants(scope) != ["nr_descendants 0"]
            or lifetime._read(scope, "cgroup.type", device=device) != "domain\n"
            or processes(scope) != f"{client.pid}\n".encode()
        ):
            raise ValueError
        proc = _ROOT / "proc" / str(client.pid)
        with (proc / "cgroup").open("rb") as stream:
            if stream.read(8193) != f"0::{path}/{leaf}\n".encode():
                raise ValueError
        with (proc / "stat").open("rb") as stream:
            raw = stream.read(8193)
        if (
            len(raw) > 8192
            or not raw.startswith(f"{client.pid} (".encode())
            or b") " not in raw
            or raw.rsplit(b") ", 1)[1].split()[19] != str(client.start_ticks).encode()
        ):
            raise ValueError
        return info.st_ino


def _empty_group(parent: int, device: int) -> int:
    """Before the launch, the writer group exists with no process and no child group."""
    rows = lifetime._read(parent, "cgroup.stat", device=device).splitlines()
    if [row for row in rows if row.split()[:1] == ["nr_descendants"]] != [
        "nr_descendants 0"
    ] or lifetime._read(parent, "cgroup.procs", device=device):
        raise ValueError
    return 0


def _scope(
    owner: lifetime.LifetimeBinding, path: str, client: WriterIncarnation | None
) -> tuple[int, int, int, int]:
    token = owner.generation
    with (
        lifetime._directory(_ROOT, lifetime._RECORD_DIRECTORY) as records,
        lifetime._directory(_ROOT, "run/retrieval-native-" + token) as latch,
        lifetime._directory(_ROOT, lifetime._CGROUP_DIRECTORY) as tree,
        lifetime._directory(_ROOT, lifetime._CGROUP_DIRECTORY + path) as writer,
    ):
        with lifetime._file(latch, lifetime._SPENT) as spent:
            marker = os.fstat(spent)
        device = os.fstat(tree).st_dev
        info = os.fstat(writer)
        with (_ROOT / "proc/self/cgroup").open("rb") as stream:
            own = stream.read(8193)
        if (
            own != f"0::/system.slice/retrieval-native-{token}.service\n".encode()
            or lifetime._record(records, token) != owner
            or lifetime._decode(
                lifetime._read(latch, lifetime._SPENT), token, lifetime.EnginePermit
            )
            != owner.permit()
            or stat.S_IMODE(marker.st_mode) != 0o644
            or lifetime._kernel_scope(
                _ROOT, device, path, host=lifetime._read(latch, lifetime._HOST)
            )
            != owner.boot_id
            or (info.st_dev, info.st_ino) != (device, int(owner.inode))
            or str(device) != owner.device
            or lifetime._read(writer, "cgroup.type", device=device) != "domain\n"
            or sorted(
                lifetime._read(writer, "cgroup.events", device=device).splitlines()
            )
            != ["frozen 0", "populated 0" if client is None else "populated 1"]
        ):
            raise ValueError
        return (
            marker.st_dev,
            marker.st_ino,
            marker.st_ctime_ns,
            _empty_group(writer, device)
            if client is None
            else _sole_client(writer, device, path, client),
        )


def _artifacts(package: LifetimeServicePackage) -> None:
    for artifact in package["files"]:
        parent, name = artifact["path"].rsplit("/", 1)
        with (
            lifetime._directory(_ROOT, parent) as directory,
            lifetime._file(directory, name) as fd,
        ):
            expected = artifact["content"].encode()
            if (
                stat.S_IMODE(os.fstat(fd).st_mode) != int(artifact["mode"], 8)
                or os.read(fd, len(expected) + 1) != expected
            ):
                raise ValueError


def _loaded(
    execute: Executor, unit: str, expected: dict[str, str], *, after: str | None = None
) -> None:
    fields = {
        "Id": unit,
        "LoadState": "loaded",
        "ActiveState": "active",
        "NeedDaemonReload": "no",
        "FragmentPath": "/etc/systemd/system/" + unit,
        **expected,
    }
    names = list(fields)
    if after:
        names.append("After")
    raw = execute(
        [
            "/usr/bin/env",
            "-i",
            "LC_ALL=C",
            "/usr/bin/systemctl",
            "--system",
            "--no-pager",
            "show",
            "--all",
            "--property=" + ",".join(names),
            unit,
        ],
        b"",
        16384,
    )
    rows = raw.decode("ascii").splitlines()
    actual = dict(line.split("=", 1) for line in rows)
    if (
        len(rows) != len(names)
        or (after and after not in actual.pop("After").split())
        or actual != fields
    ):
        raise ValueError


def _measure(
    package: LifetimeServicePackage,
    owner: lifetime.LifetimeBinding,
    client: WriterIncarnation | None,
    execute: Executor,
) -> str:
    """Compare the group, the installed files and both loaded units, then the group again."""
    path, native = package["writer_path"], package["native_unit"]
    before = _scope(owner, path, client)
    _artifacts(package)
    _loaded(
        execute,
        native,
        {
            "MainPID": str(os.getpid()),
            "ControlGroup": "/system.slice/" + native,
            "SubState": "running",
            "User": "1000",
            "Group": "1000",
            "KillMode": "control-group",
            "Restart": "no",
            "DropInPaths": "/etc/systemd/system/" + native + ".d/10-lifetime.conf",
        },
    )
    _loaded(
        execute,
        package["writer_parent"],
        {"ControlGroup": path, "BindsTo": native, "DropInPaths": ""},
        after=native,
    )
    _artifacts(package)
    if before != _scope(owner, path, client):
        raise ValueError
    return package["package_digest"]


_UNMEASURED = (
    OSError,
    ValueError,
    KeyError,
    IndexError,
    lifetime.LifetimeRefusal,
    Refusal,
)


def observe_launch_boundary(
    generation: str, *, execute: Executor = bounded_exchange
) -> str:
    """Return the measured package digest while the writer group is still empty."""
    try:
        package = build_lifetime_service_package(generation)
        with lifetime._directory(_ROOT, lifetime._RECORD_DIRECTORY) as records:
            owner = lifetime._record(records, generation)
        return _measure(package, owner, None, execute)
    except _UNMEASURED:
        raise Refusal("native_lifetime_unavailable") from None


def observe_native_lifetime(
    generation: str, client: WriterIncarnation, *, execute: Executor = bounded_exchange
) -> str:
    """Return the measured package digest for a live writer, never a qualification flag."""
    try:
        if not isinstance(client, WriterIncarnation) or any(
            type(n) is not int or n <= 0 for n in (client.pid, client.start_ticks)
        ):
            raise ValueError
        anchor = client.anchor
        anchor.encode()
        package = build_lifetime_service_package(generation)
        path = package["writer_path"]
        if (
            anchor.cgroup_path != path
            or anchor.cgroup_parent != package["writer_parent"]
        ):
            raise ValueError
        owner = lifetime.LifetimeBinding(
            generation,
            anchor.installation_id,
            anchor.storage_id,
            anchor.client_id,
            anchor.boot_id,
            str(anchor.device),
            str(anchor.inode),
        )
        return _measure(package, owner, client, execute)
    except _UNMEASURED:
        raise Refusal("native_lifetime_unavailable") from None
