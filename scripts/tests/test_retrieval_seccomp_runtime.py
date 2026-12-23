"""Prove on a real guarded container who may make the two view-helper calls; no client starts."""

from __future__ import annotations

import subprocess
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from retrieval_view import CLIENT_SECCOMP

IMAGE = "popcorntv-retrieval-client:5.3.0-guard.6"
# Replaces the fixed /init behind the real guard, so no download client ever runs.
PROBE = """#!/usr/bin/python3
import ctypes, os, sys, time
libc = ctypes.CDLL(None, use_errno=True)
def call(*args):
    return "ok" if libc.syscall(*args) >= 0 else os.strerror(ctypes.get_errno())
fd = os.open("/data", os.O_RDONLY | os.O_DIRECTORY)
clear_readonly = (ctypes.c_uint64 * 4)(0, 1, 0, 0)
print("open_tree", call(428, fd, b"", 0x1000 | 1), flush=True)
print("mount_setattr", call(442, fd, b"", 0x1000, clear_readonly, 32), flush=True)
try:
    os.close(os.open("/data/written", os.O_CREAT | os.O_WRONLY, 0o600))
    print("write ok", flush=True)
except OSError as error:
    print("write", error.strerror, flush=True)
if len(sys.argv) == 1 and os.getpid() == 1:
    time.sleep(60)
"""
REFUSED = [
    "open_tree Operation not permitted",
    "mount_setattr Operation not permitted",
    "write Read-only file system",
]


def docker(*args: str) -> str:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, check=True, timeout=30
    ).stdout


@pytest.fixture
def container(tmp_path: Path) -> Iterator[str]:
    data, probe = tmp_path / "data", tmp_path / "init"
    data.mkdir(mode=0o700)
    probe.write_text(PROBE)
    probe.chmod(0o555)
    name = "pctv-seccomp-" + uuid.uuid4().hex
    try:
        docker(
            *("run", "--detach", "--name", name, "--pull", "never"),
            *("--network", "none", "--user", "1000:1000", "--read-only"),
            *("--cap-drop", "ALL", "--security-opt", "no-new-privileges:true"),
            *("--security-opt", "seccomp=" + str(CLIENT_SECCOMP), "--mount"),
            f"type=bind,source={data},target=/data,bind-propagation=rprivate,readonly",
            *("--mount", f"type=bind,source={probe},target=/init,readonly", IMAGE),
        )
        yield name
    finally:
        subprocess.run(
            ["docker", "rm", "--force", name],
            check=False,
            capture_output=True,
            timeout=30,
        )


def test_only_a_privileged_exec_may_change_the_view(container: str) -> None:
    deadline = time.monotonic() + 10
    while len(lines := docker("logs", container).splitlines()) < 3:
        assert time.monotonic() < deadline, lines
        time.sleep(0.1)
    # The guarded client itself, then an ordinary unprivileged exec outside the guard.
    assert lines == REFUSED
    assert docker("exec", container, "/init", "once").splitlines() == REFUSED
    assert docker(
        "exec", "--privileged", "--user", "0:0", container, "/init", "once"
    ).splitlines() == ["open_tree ok", "mount_setattr ok", "write ok"]
