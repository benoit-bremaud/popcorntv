"""Prove on a real guarded container who may make the three helper calls; no client starts."""

from __future__ import annotations

import json
import subprocess
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from retrieval_view import CLIENT_SECCOMP, _client_security

IMAGE = "popcorntv-retrieval-client:5.3.0-guard.6"
# Replaces the fixed /init behind the real guard, so no download client ever runs.
PROBE = """#!/usr/bin/python3
import ctypes, os, sys, time
libc = ctypes.CDLL(None, use_errno=True)
def call(*args):
    return "ok" if libc.syscall(*args) >= 0 else os.strerror(ctypes.get_errno())
fd = os.open("/data", os.O_RDONLY | os.O_DIRECTORY)
clear_readonly = (ctypes.c_uint64 * 4)(0, 1, 0, 0)
# Without the clone flag this needs no capability: only the image guard can refuse it.
print("open_tree plain", call(428, fd, b"", 0x1000), flush=True)
print("open_tree clone", call(428, fd, b"", 0x1000 | 1), flush=True)
print("quotactl_fd", call(443, fd, 0x80000702, 0, ctypes.create_string_buffer(72)), flush=True)
print("mount_setattr", call(442, fd, b"", 0x1000, clear_readonly, 32), flush=True)
try:
    os.close(os.open("/data/written", os.O_CREAT | os.O_WRONLY, 0o600))
    print("write ok", flush=True)
except OSError as error:
    print("write", error.strerror, flush=True)
if len(sys.argv) == 1 and os.getpid() == 1:
    time.sleep(60)
"""
DENIED = "Operation not permitted"
READONLY = ["mount_setattr " + DENIED, "write Read-only file system"]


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


def test_only_a_privileged_exec_may_use_the_helper_calls(container: str) -> None:
    [inspected] = json.loads(docker("inspect", container))
    assert _client_security(inspected["HostConfig"]["SecurityOpt"])
    deadline = time.monotonic() + 10
    while len(lines := docker("logs", container).splitlines()) < 5:
        assert time.monotonic() < deadline, lines
        time.sleep(0.1)
    # The guarded client: the plain open_tree shows that the guard itself refuses.
    assert lines == [
        "open_tree plain " + DENIED,
        "open_tree clone " + DENIED,
        "quotactl_fd " + DENIED,
        *READONLY,
    ]
    # An unguarded, unprivileged exec reaches the kernel but still cannot change the view.
    plain, clone, quota, *view = docker("exec", container, "/init", "once").splitlines()
    assert (plain, clone) == ("open_tree plain ok", "open_tree clone " + DENIED)
    assert quota != "quotactl_fd " + DENIED
    assert view == READONLY
    plain, clone, quota, *view = docker(
        "exec", "--privileged", "--user", "0:0", container, "/init", "once"
    ).splitlines()
    assert (plain, clone) == ("open_tree plain ok", "open_tree clone ok")
    assert quota != "quotactl_fd " + DENIED
    assert view == ["mount_setattr ok", "write ok"]
