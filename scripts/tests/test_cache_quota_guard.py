"""Exercise the additive filter only in disposable unprivileged child processes."""

from __future__ import annotations

import ctypes
import json
import os
import platform
import signal
import subprocess
import sys
from pathlib import Path

import cache_quota_guard as guard
import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
CHILD = r"""
import ctypes, errno, json, os, platform, resource, subprocess, sys, threading
from pathlib import Path
from cache_quota_guard import install_guard, _library, ALLOW, DENY
root = Path(sys.argv[1])
resource.setrlimit(resource.RLIMIT_CORE, (0,0))
mode = sys.argv[2]
libc = ctypes.CDLL(None, use_errno=True)
libc.syscall.restype = ctypes.c_long
api = _library()
ioctl = api.seccomp_syscall_resolve_name(b"ioctl")
def call(number, *args):
    ctypes.set_errno(0)
    status = libc.syscall(ctypes.c_long(number), *args)
    return [int(status), ctypes.get_errno()]
def request(value):
    return call(ioctl, ctypes.c_int(-1), ctypes.c_uint64(value), ctypes.c_void_p())
if mode == "baseline":
    baseline = api.seccomp_init(ALLOW)
    assert baseline
    name = api.seccomp_syscall_resolve_name(b"getppid")
    assert api.seccomp_rule_add_array(baseline, DENY, name, 0, None) == 0
    assert api.seccomp_load(baseline) == 0
    api.seccomp_release(baseline)
    install_guard()
    print(json.dumps(call(name)))
elif mode == "thread":
    ready = threading.Event()
    proceed = threading.Event()
    result = []
    def worker():
        ready.set()
        proceed.wait()
        result.extend(request(0x401c5820))
    thread = threading.Thread(target=worker)
    thread.start()
    ready.wait()
    try:
        install_guard()
    finally:
        proceed.set()
    thread.join()
    print(json.dumps(result))
elif mode == "exec":
    install_guard()
    child = subprocess.run([sys.executable, "-c", "import ctypes,errno,json; c=ctypes.CDLL(None,use_errno=True); c.syscall.restype=ctypes.c_long; r=c.syscall(ctypes.c_long(" + str(ioctl) + "),ctypes.c_int(-1),ctypes.c_uint64(0x401c5820),ctypes.c_void_p()); print(json.dumps([r,ctypes.get_errno()]))"],capture_output=True,text=True,check=True)
    print(child.stdout.strip())
elif mode == "x32":
    install_guard()
    # x32 shares the audit architecture but must not bypass the native-only filter.
    call(0x40000000 + 39)
    raise SystemExit(90)
else:
    before = request(0x801c581f)
    install_guard()
    blocked = [request(value) for value in (0x401c5820,0x40086602,0x40046602,0x12345678401c5820)]
    denied = [call(469 if name == b"file_setattr" else api.seccomp_syscall_resolve_name(name),ctypes.c_int(-1),ctypes.c_void_p(),ctypes.c_void_p(),ctypes.c_size_t(0),ctypes.c_int(0)) for name in (b"file_setattr",b"quotactl",b"quotactl_fd",b"io_uring_setup",b"io_uring_enter",b"io_uring_register")]
    after = request(0x801c581f)
    file = root / "guarded-file"
    with file.open("xb") as stream:
        os.posix_fallocate(stream.fileno(),0,4096)
        stream.write(b"ordinary data")
        stream.flush()
        os.fsync(stream.fileno())
    renamed = root / "renamed"
    file.rename(renamed)
    assert renamed.read_bytes().startswith(b"ordinary data")
    renamed.unlink()
    print(json.dumps({"before":before,"after":after,"ioctls":blocked,"syscalls":denied}))
"""


def child(tmp_path: Path, mode: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", CHILD, str(tmp_path), mode],
        env=dict(os.environ, PYTHONPATH=str(SCRIPTS)),
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )


def test_real_filter_preserves_io_and_denies_setters(tmp_path: Path) -> None:
    result = child(tmp_path, "normal")
    assert result.returncode == 0, result.stderr
    observed = json.loads(result.stdout)
    assert observed["before"] == observed["after"] == [-1, 9]
    assert observed["ioctls"] == [[-1, 1]] * 4
    assert observed["syscalls"] == [[-1, 1]] * len(guard.BLOCKED_SYSCALLS)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("mode", ["baseline", "thread", "exec"])
def test_real_filter_stacking_and_inheritance(tmp_path: Path, mode: str) -> None:
    result = child(tmp_path, mode)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [-1, 1]


def test_x32_is_not_an_escape(tmp_path: Path) -> None:
    if sys.maxsize != 2**63 - 1 or os.uname().machine != "x86_64":
        # AArch64 has no x32 ABI: verify the declared native architecture instead.
        assert platform.machine() == "aarch64"
        assert int(guard._library().seccomp_arch_native()) == 0xC00000B7
        return
    result = child(tmp_path, "x32")
    assert result.returncode == -signal.SIGSYS, result.stderr


@pytest.mark.parametrize(
    "fault",
    [
        "",
        "aarch64",
        "fallback",
        "wrong_map",
        "architecture",
        "unknown",
        "initialization",
        "attribute",
        "rule",
        "load",
    ],
)
def test_fail_closed_and_release(monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    released: list[int] = []
    comparisons: list[tuple[int, int, int, int]] = []

    class Library:
        def seccomp_arch_native(self) -> int:
            return (
                0
                if fault == "architecture"
                else 0xC00000B7
                if fault == "aarch64"
                else 0xC000003E
            )

        def seccomp_syscall_resolve_name(self, name: bytes) -> int:
            if name == b"file_setattr" and fault in {"fallback", "wrong_map"}:
                return -1 if fault == "fallback" else 470
            return -1 if fault == "unknown" else 469 if name == b"file_setattr" else 16

        def seccomp_init(self, action: int) -> int:
            assert action == guard.ALLOW
            return 0 if fault == "initialization" else 12

        def seccomp_attr_set(self, context: int, attribute: int, value: int) -> int:
            return -1 if fault == "attribute" else 0

        def seccomp_rule_add_array(
            self,
            context: int,
            action: int,
            number: int,
            count: int,
            pointer: ctypes.c_void_p | None,
        ) -> int:
            assert action == guard.DENY
            if count:
                assert pointer is not None
                value = ctypes.cast(pointer, ctypes.POINTER(guard._Comparison)).contents
                comparisons.append(
                    (value.argument, value.operator, value.mask, value.value)
                )
            return -1 if fault == "rule" else 0

        def seccomp_load(self, context: int) -> int:
            return -1 if fault == "load" else 0

        def seccomp_release(self, context: int) -> None:
            released.append(context)

    monkeypatch.setattr(guard, "_library", Library)
    monkeypatch.setattr(
        platform, "machine", lambda: "aarch64" if fault == "aarch64" else "x86_64"
    )
    if fault not in {"", "aarch64", "fallback"}:
        with pytest.raises(guard.GuardRefusal):
            guard.install_guard()
    else:
        guard.install_guard()
        assert comparisons == [
            (1, 7, 0xFFFFFFFF, value) for value in guard.BLOCKED_IOCTLS
        ]
    assert released == (
        []
        if fault in {"architecture", "unknown", "wrong_map", "initialization"}
        else [12]
    )


def test_unknown_abi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ctypes, "sizeof", lambda _: 0)
    with pytest.raises(guard.GuardRefusal, match="guard_abi_unsupported"):
        guard.install_guard()


def test_missing_library(monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable(*args: object, **kwargs: object) -> ctypes.CDLL:
        raise OSError("private host details")

    monkeypatch.setattr(ctypes, "CDLL", unavailable)
    with pytest.raises(guard.GuardRefusal, match="^guard_library_unavailable$"):
        guard._library()


def test_unknown_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(platform, "machine", lambda: "unknown")
    with pytest.raises(guard.GuardRefusal, match="platform_unsupported"):
        guard.install_guard()
