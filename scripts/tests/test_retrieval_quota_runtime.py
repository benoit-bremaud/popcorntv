"""Run the real quota and view helpers on a disposable ext4 image with project quotas."""

from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import Path

from test_retrieval_seccomp_runtime import IMAGE

# Builds the exact payload topology in the private mount namespace of a privileged container,
# then replays: quota before promotion, promotion, quota after promotion.
JOURNEY = r"""
import ctypes, fcntl, json, os, stat, struct, subprocess, time, uuid
libc = ctypes.CDLL(None, use_errno=True)
def mount(*args): subprocess.run(["mount", *args], check=True)
os.makedirs("/srv/disk"); os.makedirs("/data", exist_ok=True)
# /dev is a snapshot: create the node when the kernel has to allocate a new loop device.
with open("/dev/loop-control", "rb") as control:
    number = fcntl.ioctl(control, 0x4C82)
if not os.path.exists(f"/dev/loop{number}"):
    os.mknod(f"/dev/loop{number}", 0o600 | stat.S_IFBLK, os.makedev(7, number))
mount("-o", "loop,prjquota", "/quota.img", "/srv/disk")
payload = "/srv/disk/retrieval/transfer/downloads"
os.makedirs(payload)
fd = os.open(payload, os.O_RDONLY)
attributes = bytearray(28)
fcntl.ioctl(fd, 0x801C581F, attributes)
struct.pack_into("=I", attributes, 0, struct.unpack_from("=I", attributes)[0] | 0x200)
struct.pack_into("=I", attributes, 12, 42)
fcntl.ioctl(fd, 0x401C5820, bytes(attributes))
limits = struct.pack("=8QI4x", 8192, 4096, 0, 4, 4, 0, 0, 0, 5)
if libc.syscall(443, fd, ctypes.c_uint32(0x80000802), 42, limits) != 0:
    raise OSError(ctypes.get_errno(), "set quota")
with open(payload + "/film", "wb") as film:
    film.write(b"x" * 1048576); film.flush(); os.fsync(film.fileno())
os.chown(payload, 1000, 1000); os.chmod(payload, 0o700); os.close(fd)
def bind(source, target, flags):
    if libc.mount(source, target, None, ctypes.c_ulong(flags), None) != 0:
        raise OSError(ctypes.get_errno(), "mount")
RDONLY, NOSUID, NODEV, NOEXEC, REMOUNT, BIND = 1, 2, 4, 8, 32, 4096
bind(payload.encode(), b"/data", BIND)
bind(None, b"/data", REMOUNT | BIND | RDONLY | NOSUID | NODEV | NOEXEC)
subprocess.run(["umount", "/srv/disk"], check=True)
bind(None, b"/", REMOUNT | BIND | RDONLY)
status = os.stat("/data")
[mount_id] = [int(l.split()[0]) for l in open("/proc/self/mountinfo") if l.split()[4] == "/data"]
def call(helper, request, generation=None):
    now = int(time.time() * 1000)
    grant = dict(device=str(status.st_dev), inode=str(status.st_ino), issuedAtMs=now,
        mountId=mount_id, mountNamespace=os.readlink("/proc/self/ns/mnt"),
        networkNamespace=os.readlink("/proc/self/ns/net"), projectId=42,
        uid=1000, validUntilMs=now + 5000, version=1)
    if request: grant["requestId"] = str(uuid.uuid4())
    if generation: grant = dict(generationId=generation, grant=grant)
    raw = json.dumps(grant, sort_keys=True, separators=(",", ":")).encode()
    done = subprocess.run(["/usr/local/bin/" + helper], input=raw, capture_output=True)
    print(json.dumps([helper, done.returncode, done.stdout.decode(), done.stderr.decode()]))
film = "22222222-2222-4222-8222-222222222222"
call("client-film-create", True, film)
call("client-film-create", True, film)
stored = os.lstat("/data/" + film + "/payload")
folder = os.lstat("/data/" + film)
print(json.dumps([str(folder.st_ino), str(stored.st_ino), stored.st_uid, stored.st_gid, stored.st_mode, stored.st_size]))
# The folder and the film above used the last inodes: the hard limit must hold for the helper too.
call("client-film-create", True, "33333333-3333-4333-8333-333333333333")
call("client-quota-readonly", True)
call("client-view-promote", False)
call("client-quota-read", True)
call("client-quota-readonly", True)
call("client-film-create", True, film)
"""


def test_helpers_read_the_quota_before_and_after_a_real_promotion(
    tmp_path: Path,
) -> None:
    image, journey = tmp_path / "quota.img", tmp_path / "journey.py"
    image.touch()
    subprocess.run(["truncate", "--size", "64M", str(image)], check=True, timeout=30)
    subprocess.run(
        [
            "mkfs.ext4",
            "-q",
            "-O",
            "quota,project",
            "-E",
            "quotatype=prjquota",
            str(image),
        ],
        check=True,
        timeout=30,
    )
    journey.write_text(JOURNEY)
    name = "pctv-quota-" + uuid.uuid4().hex
    try:
        result = subprocess.run(
            ["docker", "run", "--rm", "--name", name, "--privileged", "--pull", "never"]
            + ["--network", "none", "--user", "0:0", "--entrypoint", "python3"]
            + ["--mount", f"type=bind,source={image},target=/quota.img"]
            + ["--mount", f"type=bind,source={journey},target=/journey.py,readonly"]
            + [IMAGE, "/journey.py"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
    finally:
        # A timeout kills only the Docker client, never the container.
        subprocess.run(
            ["docker", "rm", "--force", name],
            check=False,
            capture_output=True,
            timeout=30,
        )
    assert result.returncode == 0, result.stderr
    created, repeated, stored, full, before, promoted, after, refused, late = map(
        json.loads, result.stdout.splitlines()
    )
    assert created[1] == repeated[1] == 0, (created, repeated)
    for answer in (created, repeated):
        receipt = json.loads(answer[2])
        assert [receipt["directoryInode"], receipt["inode"]] == stored[:2]
    assert stored[2:] == [1000, 1000, 0o100600, 0]
    assert full[1] != 0, full
    assert full[2] == ""
    assert before[1] == 0, before
    reading = json.loads(before[2])["reading"]
    assert int(reading["usedBytes"]) >= 1024 * 1024
    # The payload folder and its test file, then the created folder and film.
    assert reading["usedInodes"] == "4"
    assert {key: reading[key] for key in ("hardBytes", "softBytes")} == {
        "hardBytes": "8388608",
        "softBytes": "4194304",
    }
    assert (reading["hardInodes"], reading["softInodes"]) == ("4", "4")
    assert promoted[1] == 0, promoted
    assert json.loads(promoted[2])["writable"] is True
    assert after[1] == 0, after
    assert json.loads(after[2])["reading"] == reading
    # The readonly and creation roles refuse the promoted view.
    for answer in (refused, late):
        assert answer[1] != 0, answer
        assert answer[2] == ""
