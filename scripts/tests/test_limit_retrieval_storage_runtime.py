"""Limit a real disposable ext4 volume, write past the limit, and mount it again."""

from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import Path

import create_retrieval_storage as provisioner
import pytest
from test_retrieval_seccomp_runtime import IMAGE

SCRIPTS = Path(__file__).resolve().parents[1]
GIB = 1024**3
VOLUME = 3 * GIB

# The image has no findmnt, so the journey replaces only the mount identity check.
# The writer runs as uid 1000: root may pass a quota.
JOURNEY = r"""
import errno, fcntl, json, os, stat, subprocess, sys
sys.path.insert(0, "/scripts")
import limit_retrieval_storage as limiter
from pathlib import Path
from cache_quota_inspection import QuotaRefusal, inspect_project_quota
from retrieval_config import Refusal, Storage
from retrieval_runtime import _checked_quota
from types import SimpleNamespace
disk = Path("/srv/disk"); disk.mkdir(parents=True)
root = disk / "retrieval"
def mount(options):
    # /dev is a snapshot: create the node when the kernel has to allocate a new loop device.
    with open("/dev/loop-control", "rb") as control:
        number = fcntl.ioctl(control, 0x4C82)
    if not os.path.exists(f"/dev/loop{number}"):
        os.mknod(f"/dev/loop{number}", 0o600 | stat.S_IFBLK, os.makedev(7, number))
    subprocess.run(["mount", "-o", options, "/quota.img", str(disk)], check=True)
def identity(path):
    volume = os.statvfs(path)
    size = volume.f_blocks * volume.f_frsize
    return Storage(path, "/dev/loop", "synthetic", size, volume.f_bavail * volume.f_frsize)
limiter.identity_storage = identity
def limit():
    try:
        return limiter.limit_storage(disk)
    except Refusal as error:
        return str(error)
def write(path, size):
    child = os.fork()
    if child == 0:
        code = 0
        try:
            os.setgid(1000); os.setuid(1000)
            with open(path, "wb") as film:
                os.posix_fallocate(film.fileno(), 0, size)
        except OSError as error:
            code = error.errno
        os._exit(code)
    return errno.errorcode.get(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), "written")
def engine(path):
    # The engine's own check, on the volume seen from the given folder.
    reading = inspect_project_quota(root, 42)
    source = SimpleNamespace(root_device=root.stat().st_dev, reserved_bytes=0)
    limits = (reading.hard_bytes, reading.hard_inodes)
    try:
        _checked_quota(reading, os.statvfs(path), source, 100 * 1024**3, 1, limits)
    except QuotaRefusal as error:
        return str(error)
    return "accepted"
base = "nodev,nosuid,noexec"
mount("loop,noquota," + base)
(root / "downloads").mkdir(parents=True)
(root / "password").write_text("synthetic")
for path in (root, root / "downloads", root / "password"):
    os.chown(path, 1000, 1000)
answers = [limit()]
subprocess.run(["umount", str(disk)], check=True)
mount("loop,prjquota," + base)
first = limit()
answers += [first, write(root / "downloads/film", first["hardBytes"] // 2)]
answers += [write(root / "downloads/second", first["hardBytes"])]
(root / "downloads/second").unlink(missing_ok=True)
subprocess.run(["umount", str(disk)], check=True)
mount("loop,prjquota," + base)
answers += [write(root / "downloads/third", first["hardBytes"]), limit()]
volume = os.statvfs(disk)
answers += [volume.f_bavail * volume.f_frsize, engine(disk), engine(root / "downloads")]
print(json.dumps(answers))
"""


def test_the_limit_holds_on_a_real_volume_and_after_a_new_mount(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journey = tmp_path / "journey.py"
    journey.write_text(JOURNEY)
    storage = tmp_path / "storage"
    # The real provisioner makes the image: this proves its own format options.
    provisioner.create_storage(storage, media_root="none", size=VOLUME)
    name = "pctv-limit-" + uuid.uuid4().hex
    try:
        result = subprocess.run(
            ["docker", "run", "--rm", "--name", name, "--privileged", "--pull", "never"]
            + ["--network", "none", "--user", "0:0", "--entrypoint", "python3"]
            + [
                "--mount",
                f"type=bind,source={storage}/retrieval.ext4,target=/quota.img",
            ]
            + ["--mount", f"type=bind,source={SCRIPTS},target=/scripts,readonly"]
            + ["--mount", f"type=bind,source={journey},target=/journey.py,readonly"]
            + [IMAGE, "-B", "/journey.py"],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
    finally:
        # A timeout kills only the Docker client, never the container.
        subprocess.run(
            ["docker", "rm", "--force", name],
            check=False,
            capture_output=True,
            timeout=30,
        )
        (storage / "retrieval.ext4").unlink()
    assert result.returncode == 0, result.stderr
    unlimited, first, half, over, over_again, second, free, engine, clamped = (
        json.loads(result.stdout)
    )
    assert unlimited == "storage_project_quota_not_enforced"
    assert first["projectId"] == 42
    assert 0 < first["hardBytes"] <= VOLUME - 2 * GIB
    assert half == "written"
    assert over == over_again == "EDQUOT"
    for key in ("hardBytes", "hardInodes", "projectId"):
        assert second[key] == first[key]
    assert second["usedBytes"] >= first["hardBytes"] // 2
    assert free >= 2 * GIB
    assert engine == "accepted"
    # Why the engine must look at the volume, not at a folder of the project.
    assert clamped == "quota_limits_unbounded_or_oversized"
