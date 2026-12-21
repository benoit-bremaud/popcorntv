"""Test the operator harness without mounting, changing quotas or gaining privileges."""

from __future__ import annotations

import errno
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import BinaryIO, Self

import cache_quota_qualification as harness
import pytest
from cache_quota_inspection import (
    ATTRIBUTES,
    GET_FS_ATTRIBUTES,
    PROJECT_INHERIT,
    ProjectQuotaReading,
    QuotaRefusal,
)


def test_default_plan(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["qualify"])
    assert harness.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["runtime_authorized"] is False
    assert result["image_bytes"] == 256 * 1024**2
    assert result["retention"].startswith("keep")


def test_root_requirement(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    with pytest.raises(QuotaRefusal, match="qualification_root_required"):
        harness.require_isolation()


def isolation(
    monkeypatch: pytest.MonkeyPatch,
    *,
    host: str = "",
    shared: bool = False,
    network: bool = False,
) -> None:
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(
        os, "readlink", lambda path: path.rsplit("/", 1)[-1] if host in path else path
    )

    def content(path: Path) -> str:
        if str(path) == "/proc/self/mountinfo":
            return (
                "1 0 0:1 / / rw"
                + (" shared:1" if shared else "")
                + " - ext4 /dev/test rw\n"
            )
        assert str(path) == "/proc/net/dev"
        return "lo: 0\n" + ("eth0: 0\n" if network else "")

    monkeypatch.setattr(Path, "read_text", content)


@pytest.mark.parametrize("kind", ["mnt", "net"])
def test_host_namespace_refused(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    isolation(monkeypatch, host=kind)
    with pytest.raises(QuotaRefusal, match="qualification_private_namespace_required"):
        harness.require_isolation()


@pytest.mark.parametrize(
    ("shared", "network", "reason"),
    [(True, False, "shared_mounts"), (False, True, "network_not_empty")],
)
def test_isolation_refusal(
    monkeypatch: pytest.MonkeyPatch, shared: bool, network: bool, reason: str
) -> None:
    isolation(monkeypatch, host="no-match", shared=shared, network=network)
    with pytest.raises(QuotaRefusal, match=reason):
        harness.require_isolation()


def test_isolated_precondition(monkeypatch: pytest.MonkeyPatch) -> None:
    isolation(monkeypatch, host="no-match")
    harness.require_isolation()


def test_system_tool_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda *args, **kwargs: None)
    with pytest.raises(QuotaRefusal, match="tool_missing"):
        harness.tool("mount")


@pytest.mark.parametrize("exit_code", [0, 1])
def test_command_boundary(monkeypatch: pytest.MonkeyPatch, exit_code: int) -> None:
    monkeypatch.setattr(harness, "tool", lambda name: "/usr/bin/" + name)

    def run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert args == ["/usr/bin/example", "literal;argument"]
        assert kwargs["timeout"] == 60
        assert kwargs["stdin"] == subprocess.DEVNULL
        assert kwargs["env"] == {
            "PATH": harness.SYSTEM_PATH,
            "LC_ALL": "C",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        return subprocess.CompletedProcess(
            args, exit_code, "result\n", "private details"
        )

    monkeypatch.setattr(subprocess, "run", run)
    if exit_code:
        with pytest.raises(
            QuotaRefusal, match="^qualification_command_failed_example$"
        ):
            harness.command("example", "literal;argument")
    else:
        assert harness.command("example", "literal;argument") == "result"


@pytest.mark.parametrize(
    "stderr",
    [
        "cache.quota_qualification_refused reason=qualification_short_write\n",
        "cache.quota_qualification_refused reason=private-path-or-secret\n",
        "setpriv: launch failed: private host details\n",
    ],
)
def test_worker_failure_is_categorical(
    monkeypatch: pytest.MonkeyPatch, stderr: str
) -> None:
    monkeypatch.setattr(harness, "tool", lambda name: "/system/" + name)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 1, "", stderr),
    )
    reason = (
        "qualification_child_short_write"
        if "qualification_short_write" in stderr
        else "qualification_command_failed_setpriv"
    )
    with pytest.raises(QuotaRefusal, match=f"^{reason}$"):
        harness.command("setpriv", "--fixed-child")


@pytest.mark.parametrize("count", [4096, 0])
def test_partial_write_requires_subsequent_edquot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    original = Path.open

    class Writer:
        stream: BinaryIO
        calls = 0

        def __enter__(self) -> Self:
            self.stream = original(tmp_path / "allocation", "xb", buffering=0)
            return self

        def __exit__(self, *args: object) -> None:
            self.stream.close()

        def fileno(self) -> int:
            return self.stream.fileno()

        def write(self, data: bytes) -> int:
            self.calls += 1
            if self.calls > 1:
                raise OSError(errno.EDQUOT, "synthetic quota exhaustion")
            return self.stream.write(data[:count])

    monkeypatch.setattr(Path, "open", lambda *args, **kwargs: Writer())
    if count:
        result = harness.bounded_allocation(tmp_path, "write")
        assert result["errno"] == errno.EDQUOT
        assert result["completed_units"] == 1
        peak = result["peak_owned_bytes"]
        assert isinstance(peak, int)
        assert peak >= count
    else:
        with pytest.raises(QuotaRefusal, match="short_write"):
            harness.bounded_allocation(tmp_path, "write")
    assert list(tmp_path.iterdir()) == []


def test_non_worker_refused() -> None:
    with pytest.raises(QuotaRefusal, match="worker_identity"):
        harness.worker_identity()


def test_unbounded_write_cannot_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(harness, "HARD_BYTES", harness.MIB)
    with pytest.raises(QuotaRefusal, match="limit_not_demonstrated"):
        harness.bounded_allocation(tmp_path, "write")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("error", [errno.EDQUOT, errno.ENOSPC, errno.EIO])
def test_preallocation_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: int
) -> None:
    def allocate(fd: int, offset: int, length: int) -> None:
        assert offset == 0
        assert length in {harness.MIB, 2 * harness.HARD_BYTES}
        assert os.fstat(fd).st_size == 0
        if length == harness.MIB:
            return
        raise OSError(error, "synthetic allocation failure")

    monkeypatch.setattr(os, "posix_fallocate", allocate)
    if error == errno.EDQUOT:
        assert (
            harness.bounded_allocation(tmp_path, "preallocate")["errno"] == errno.EDQUOT
        )
    else:
        with pytest.raises(QuotaRefusal, match="not_quota_refusal"):
            harness.bounded_allocation(tmp_path, "preallocate")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("operation", ["directories", "inodes"])
def test_unbounded_inodes_cannot_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    monkeypatch.setattr(harness, "HARD_INODES", 2)
    with pytest.raises(QuotaRefusal, match="limit_not_demonstrated"):
        harness.bounded_allocation(tmp_path, operation)
    assert list(tmp_path.iterdir()) == []


def worker_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    backend = tmp_path / "backend"
    backend.mkdir()
    monkeypatch.setattr(
        harness,
        "inspect_project_quota",
        lambda *args: ProjectQuotaReading(
            1, 42, harness.HARD_BYTES, 0, backend.stat().st_blocks * 512, 128, 0, 1
        ),
    )
    return backend


def test_worker_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = worker_root(tmp_path, monkeypatch)

    def command(name: str, *args: str, diagnostic_path: Path | None = None) -> str:
        assert name == "setpriv"
        assert diagnostic_path == tmp_path / "worker-write.stderr"
        assert all(
            flag in args
            for flag in (
                "--clear-groups",
                "--bounding-set=-all",
                "--inh-caps=-all",
                "--ambient-caps=-all",
                "--no-new-privs",
            )
        )
        assert str(backend) in args
        assert "--byte-budget" in args
        assert "--inode-budget" in args
        return '{"operation":"write","errno":122}'

    monkeypatch.setattr(harness, "command", command)
    assert harness.run_worker(tmp_path, backend, "write")["errno"] == 122


def test_wrong_worker_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = worker_root(tmp_path, monkeypatch)
    monkeypatch.setattr(
        harness, "command", lambda *args, **kwargs: '{"operation":"identity"}'
    )
    with pytest.raises(QuotaRefusal, match="worker_report"):
        harness.run_worker(tmp_path, backend, "write")


def test_limits_are_mount_scoped(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, ...]] = []

    def command(*args: str) -> str:
        seen.append(args)
        return ""

    monkeypatch.setattr(harness, "command", command)
    harness.set_limits(Path("/fresh/mount"))
    assert seen == [("setquota", "-P", "42", "0", "16384", "0", "128", "/fresh/mount")]


@pytest.mark.parametrize(
    "argv",
    [
        ["--probe-root", "/tmp"],
        ["--probe", "write"],
        ["--probe", "write", "--run-disposable", "--probe-root", "/tmp"],
    ],
)
def test_cli_arguments(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["qualify", *argv])
    assert harness.main() == 1
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("fault", ["", "CapEff", "CapBnd", "NoNewPrivs"])
def test_worker_privilege_contract(monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    for name in ("getuid", "geteuid", "getgid"):
        monkeypatch.setattr(os, name, lambda: harness.WORKER_UID)
    monkeypatch.setattr(os, "getgroups", list)
    fields = {key: "0" for key in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb")}
    fields["NoNewPrivs"] = "1"
    if fault:
        fields[fault] = "0" if fault == "NoNewPrivs" else "1"
    monkeypatch.setattr(
        Path,
        "read_text",
        lambda _: "\n".join(f"{key}: {value}" for key, value in fields.items()),
    )
    if fault:
        with pytest.raises(QuotaRefusal, match="worker_"):
            harness.worker_identity()
    else:
        harness.worker_identity()


@pytest.mark.parametrize("operation", ["inodes", "directories"])
def test_inode_exhaustion_after_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    original_open = Path.open
    original_mkdir = Path.mkdir

    def create_directory(
        path: Path, mode: int = 0o777, parents: bool = False, exist_ok: bool = False
    ) -> None:
        if path.name == "allocation-1":
            raise OSError(errno.EDQUOT, "synthetic quota")
        original_mkdir(path, mode, parents, exist_ok)

    # Keep real file handles and directory operations; fail only the second allocation boundary.
    def open_file(path: Path, mode: str = "r", buffering: int = -1) -> object:
        if path.name == "allocation-1":
            raise OSError(errno.EDQUOT, "synthetic quota")
        return original_open(path, mode, buffering)

    monkeypatch.setattr(Path, "mkdir", create_directory)
    monkeypatch.setattr(Path, "open", open_file)
    assert harness.bounded_allocation(tmp_path, operation)["completed_units"] == 1
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("fault", ["", "retag", "inheritance", "retag_io", "outside"])
def test_identity_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    backend = tmp_path / "project" / "backend"
    backend.mkdir(parents=True)

    def ioctl(fd: int, operation: int, raw: bytes) -> bytes:
        os.fstat(fd)
        if operation == GET_FS_ATTRIBUTES:
            return ATTRIBUTES.pack(
                PROJECT_INHERIT, 0, 0, 0 if fault == "inheritance" else 42, 0, bytes(8)
            )
        assert operation == harness.SET_FS_ATTRIBUTES
        assert ATTRIBUTES.unpack(raw)[3] == 0
        if fault == "retag":
            return raw
        raise OSError(
            errno.EIO if fault == "retag_io" else errno.EPERM, "synthetic retag refusal"
        )

    monkeypatch.setattr(fcntl, "ioctl", ioctl)
    monkeypatch.setattr(harness, "inheritance_probe", lambda _: "clearing_denied")
    original = Path.open

    def open_file(path: Path, mode: str = "r", buffering: int = -1) -> object:
        if path.name == "outside" and fault != "outside":
            raise PermissionError(errno.EACCES, "synthetic boundary")
        return original(path, mode, buffering)

    monkeypatch.setattr(Path, "open", open_file)
    if fault:
        with pytest.raises(QuotaRefusal):
            harness.identity_probe(backend)
    else:
        assert harness.identity_probe(backend)["outside_writes_denied"] is True
    assert not (backend / "identity").exists()


def test_seed_probe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(harness, "worker_identity", lambda: None)
    assert harness.probe(tmp_path, "seed")["bytes"] == 4 * harness.MIB
    assert (
        tmp_path / "generation" / "payload"
    ).stat().st_blocks * 512 >= 4 * harness.MIB
    with pytest.raises(QuotaRefusal, match="unknown_probe"):
        harness.probe(tmp_path, "unknown")


@pytest.mark.parametrize("fault", ["", "initial", "held", "closed", "changed"])
def test_mounted_trial_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    mount = tmp_path / "mount"
    mount.mkdir()
    monkeypatch.setattr(os, "chown", lambda *args: None)
    monkeypatch.setattr(harness, "command", lambda *args: "")
    monkeypatch.setattr(harness, "worker_identity", lambda: None)

    def worker(
        workspace: Path, root: Path, operation: str, guarded: bool = False
    ) -> dict[str, object]:
        return (
            harness.probe(root, "seed")
            if operation == "seed"
            else {"operation": operation}
        )

    monkeypatch.setattr(harness, "run_worker", worker)
    samples = iter(
        [16384, 4 * harness.MIB + 16384, 4 * harness.MIB + 16384, 16384, 16384]
    )
    calls = 0

    def inspect(root: Path, project: int) -> ProjectQuotaReading:
        nonlocal calls
        calls += 1
        used = next(samples)
        hard = harness.HARD_BYTES // 2 if calls == 5 else harness.HARD_BYTES
        if fault == "initial" and calls == 1:
            hard = 0
        if fault == "held" and calls == 3:
            used = 0
        if fault == "closed" and calls == 4:
            used = 4 * harness.MIB + 16384
        if fault == "changed" and calls == 5:
            hard = harness.HARD_BYTES
        return ProjectQuotaReading(1, project, hard, 0, used, 128, 0, 3)

    monkeypatch.setattr(harness, "inspect_project_quota", inspect)
    try:
        if fault:
            with pytest.raises(QuotaRefusal):
                harness.mounted_trials(tmp_path, mount)
        else:
            result = harness.mounted_trials(tmp_path, mount)
            assert result["changed_hard_bytes"] == harness.HARD_BYTES // 2
            assert not (
                mount / "project" / "quarantine" / "pending" / "payload"
            ).exists()
    finally:
        # Restore only disposable directory permissions for pytest's ordinary fixture cleanup.
        mount.chmod(0o755)
        if (mount / "project").exists():
            (mount / "project").chmod(0o755)


def test_preexisting_identity_preserved(tmp_path: Path) -> None:
    (tmp_path / "identity").write_text("existing payload")
    with pytest.raises(FileExistsError):
        harness.identity_probe(tmp_path)
    assert (tmp_path / "identity").read_text() == "existing payload"


def test_excessive_bytes_rejected_before_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0

    def sync(fd: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 20:
            raise OSError(errno.EDQUOT, "delayed quota refusal")

    monkeypatch.setattr(os, "fsync", sync)
    with pytest.raises(QuotaRefusal, match="hard_limit_exceeded"):
        harness.bounded_allocation(tmp_path, "write")
    assert list(tmp_path.iterdir()) == []


def test_excessive_inodes_rejected_before_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = Path.mkdir

    def mkdir(
        path: Path, mode: int = 0o777, parents: bool = False, exist_ok: bool = False
    ) -> None:
        if path.name == "allocation-200":
            raise OSError(errno.EDQUOT, "delayed inode refusal")
        original(path, mode, parents, exist_ok)

    monkeypatch.setattr(Path, "mkdir", mkdir)
    with pytest.raises(QuotaRefusal, match="hard_limit_exceeded"):
        harness.bounded_allocation(tmp_path, "directories")
    assert list(tmp_path.iterdir()) == []


def test_oversized_preallocation_partial_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = os.posix_fallocate

    def allocate(fd: int, offset: int, length: int) -> None:
        original(fd, offset, min(length, 20 * harness.MIB))
        if length > harness.MIB:
            raise OSError(errno.EDQUOT, "late allocation refusal")

    monkeypatch.setattr(os, "posix_fallocate", allocate)
    with pytest.raises(QuotaRefusal, match="hard_limit_exceeded"):
        harness.bounded_allocation(tmp_path, "preallocate")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "fault",
    [
        "",
        "clear_denied",
        "clear_io",
        "retag",
        "retag_io",
        "child_escape",
        "missing_inherit",
    ],
)
def test_clear_inheritance_then_retag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    cleared = False
    restored = False
    original = ATTRIBUTES.pack(
        0 if fault == "missing_inherit" else PROJECT_INHERIT, 0, 0, 42, 0, bytes(8)
    )

    def ioctl(fd: int, operation: int, raw: bytes) -> bytes:
        nonlocal cleared, restored
        if operation == GET_FS_ATTRIBUTES:
            if os.fstat(fd).st_ino == tmp_path.stat().st_ino:
                return original
            return ATTRIBUTES.pack(
                0, 0, 0, 0 if fault == "child_escape" else 42, 0, bytes(8)
            )
        if raw == original:
            restored = True
            return raw
        if not cleared:
            if fault.startswith("clear_"):
                raise OSError(
                    errno.EPERM if fault == "clear_denied" else errno.EIO,
                    "clear refusal",
                )
            cleared = True
            return raw
        if fault == "retag":
            return raw
        raise OSError(
            errno.EIO if fault == "retag_io" else errno.EPERM, "retag refusal"
        )

    monkeypatch.setattr(fcntl, "ioctl", ioctl)
    if fault in {"", "clear_denied"}:
        assert harness.inheritance_probe(tmp_path) == (
            "clearing_denied" if fault else "cleared_descendants_still_charged"
        )
    else:
        with pytest.raises(QuotaRefusal):
            harness.inheritance_probe(tmp_path)
    assert restored == cleared
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "fault",
    [
        "",
        "format",
        "mount",
        "trials",
        "remount",
        "recovery",
        "uuid",
        "unmount",
        "empty_uuid",
        "false_mount",
    ],
)
def test_fixture_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    monkeypatch.setattr(harness, "require_isolation", lambda: None)
    monkeypatch.setattr(harness, "tool", lambda name: "/system/" + name)
    monkeypatch.setattr(harness, "IMAGE_BYTES", 2 * harness.MIB)
    original_temporary = tempfile.mkdtemp
    monkeypatch.setattr(
        tempfile,
        "mkdtemp",
        lambda **kwargs: original_temporary(prefix="owned-", dir=tmp_path),
    )
    original_usage = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _: type(original_usage)(8 * 1024**3, 0, 8 * 1024**3),
    )
    mounted = False
    mounts = 0
    events: list[str] = []
    original_stat = Path.stat

    def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        value = original_stat(path, follow_symlinks=follow_symlinks)
        if path.name == "mount" and mounted and fault != "false_mount":
            fields = list(value)
            fields[2] += 1
            return os.stat_result(fields)
        return value

    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setattr(os.path, "ismount", lambda _: mounted)

    def command(name: str, *args: str, diagnostic_path: Path | None = None) -> str:
        nonlocal mounted, mounts
        events.append(name)
        if name == "setpriv":
            return json.dumps(harness.plan())
        if name == "mkfs.ext4":
            assert args[-1].endswith("/fixture.ext4")
            assert "/owned-" in args[-1]
            if fault == "format":
                raise QuotaRefusal("synthetic_format")
        if name == "mount":
            mounted = True
            mounts += 1
            if fault == "mount" or (fault == "remount" and mounts == 2):
                raise QuotaRefusal("synthetic_mount")
        if name == "umount":
            if fault == "unmount":
                raise QuotaRefusal("synthetic_unmount")
            mounted = False
        if name == "blkid" and fault == "empty_uuid":
            return ""
        return "changed" if fault == "uuid" and mounts == 2 else "fixed-uuid"

    monkeypatch.setattr(harness, "command", command)

    def trials(
        workspace: Path, mount: Path, guarded: bool = False
    ) -> dict[str, object]:
        assert mounted
        if fault == "trials":
            raise QuotaRefusal("synthetic_trials")
        return {"trial_complete": True}

    monkeypatch.setattr(harness, "mounted_trials", trials)
    monkeypatch.setattr(
        harness,
        "inspect_project_quota",
        lambda *args: ProjectQuotaReading(
            1, 42, 0 if fault == "recovery" else harness.HARD_BYTES, 0, 0, 128, 0, 0
        ),
    )
    if fault:
        with pytest.raises(QuotaRefusal):
            harness.qualify()
    else:
        report = harness.qualify()
        assert report["runtime_authorized"] is False
        assert report["unmounted"] is True
    fixture = next(tmp_path.iterdir())
    assert (fixture / "fixture.ext4").is_file()
    assert (fixture / "report.json").exists() == (not fault)
    if mounts:
        assert "umount" in events
    assert mounted == (fault == "unmount")
    (fixture / "worker").chmod(0o755)


@pytest.mark.parametrize("guarded", [False, True])
def test_worker_imports_with_traversal_only_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, guarded: bool
) -> None:
    workspace = tmp_path / "owned"
    workspace.mkdir(mode=0o711)

    def launch(root: Path, phase: str, guarded: bool = False) -> str:
        assert phase == "launch"
        root.chmod(0o111)
        result = subprocess.run(
            [
                "/usr/bin/python3",
                "-E",
                "-s",
                str(root / "worker" / "cache_quota_qualification.py"),
                *(("--guarded",) if guarded else ()),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        assert result.returncode == 0, result.stderr
        return result.stdout

    monkeypatch.setattr(harness, "launch_worker", launch)
    try:
        harness.prepare_worker(workspace, guarded=guarded)
        assert (workspace / "worker").stat().st_mode & 0o777 == 0o555
        assert (
            workspace / "worker" / "cache_quota_inspection.py"
        ).stat().st_mode & 0o777 == 0o444
    finally:
        workspace.chmod(0o755)
        (workspace / "worker").chmod(0o755)


@pytest.mark.parametrize("guarded", [False, True])
def test_guard_precedes_payload_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, guarded: bool
) -> None:
    events: list[str] = []
    monkeypatch.setattr(harness, "worker_identity", lambda: events.append("identity"))
    monkeypatch.setattr(harness, "install_guard", lambda: events.append("guard"))
    allocate = os.posix_fallocate

    def checked(fd: int, offset: int, length: int) -> None:
        assert events == (["identity", "guard"] if guarded else ["identity"])
        allocate(fd, offset, length)

    monkeypatch.setattr(os, "posix_fallocate", checked)
    assert harness.probe(tmp_path, "seed", guarded=guarded)["bytes"] == 4 * harness.MIB


@pytest.mark.parametrize("existing", [False, True])
def test_private_worker_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: bool
) -> None:
    destination = tmp_path / "worker-write.stderr"
    if existing:
        destination.write_text("retained evidence")
    monkeypatch.setattr(harness, "tool", lambda name: name)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 1, "", "x" * 100000),
    )
    with pytest.raises(FileExistsError if existing else QuotaRefusal):
        harness.command("setpriv", diagnostic_path=destination)
    if existing:
        assert destination.read_text() == "retained evidence"
    else:
        assert destination.stat().st_mode & 0o777 == 0o600
        assert destination.stat().st_size == 65536


def test_smoke_refuses_before_image_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failed(*args: object, **kwargs: object) -> str:
        raise QuotaRefusal("qualification_command_failed_setpriv")

    monkeypatch.setattr(harness, "launch_worker", failed)
    try:
        with pytest.raises(QuotaRefusal, match="launch_smoke"):
            harness.prepare_worker(tmp_path)
        assert not (tmp_path / "fixture.ext4").exists()
    finally:
        (tmp_path / "worker").chmod(0o755)


def test_host_reserve_refuses_before_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(harness, "require_isolation", lambda: None)
    monkeypatch.setattr(harness, "tool", lambda name: name)
    usage = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(shutil, "disk_usage", lambda _: type(usage)(1, 0, 1))
    with pytest.raises(QuotaRefusal, match="host_reserve"):
        harness.qualify()


def test_worker_budget_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = worker_root(tmp_path, monkeypatch)
    monkeypatch.setattr(
        harness,
        "inspect_project_quota",
        lambda *args: ProjectQuotaReading(1, 42, 0, 0, 0, 0, 0, 0),
    )
    with pytest.raises(QuotaRefusal, match="worker_budget"):
        harness.run_worker(tmp_path, backend, "write")


@pytest.mark.parametrize("mode", ["probe", "run", "bad_budget"])
def test_cli_dispatch(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], mode: str
) -> None:
    args = (
        ["qualify", "--run-disposable"]
        if mode == "run"
        else ["qualify", "--probe", "write", "--probe-root", "/owned"]
    )
    if mode == "bad_budget":
        args += ["--byte-budget", "0"]
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setattr(
        harness, "qualify", lambda **kwargs: {"qualification_only": True}
    )
    monkeypatch.setattr(harness, "probe", lambda *args: {"operation": "write"})
    assert harness.main() == (1 if mode == "bad_budget" else 0)
    output = capsys.readouterr().out
    if mode != "bad_budget":
        assert json.loads(output) == (
            {"qualification_only": True} if mode == "run" else {"operation": "write"}
        )
    else:
        assert output == ""
