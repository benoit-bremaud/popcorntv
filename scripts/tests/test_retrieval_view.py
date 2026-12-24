"""Check view inspection with private files and synthetic Docker/kernel observations only."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import stat
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import local_retrieval as runtime
import pytest
from retrieval_config import Refusal, write_private
from retrieval_dispatch import DispatchBinding
from retrieval_mounts import verify_payload_mounts
from retrieval_view import (
    CLIENT_SECCOMP,
    GuardedClientProfile,
    RegistrationViewInspector,
    RegistrationViewObservation,
    WritableViewInspector,
    WritableViewObservation,
    validate_guarded_client,
)

RUNTIME_BINDS = ("dispatch", "config", "prowlarr", "resolv.conf")


def writable_inspector(
    h: Fixture, profile: GuardedClientProfile | None
) -> WritableViewInspector:
    return WritableViewInspector(
        h.root,
        execute=h.exchange,
        proc=h.proc,
        filesystem=lambda _path: os.statvfs_result(
            (4096, 4096, 1024 * 1024, 0, 0, 0, 0, 0, 0, 255)
        ),
        view_stat=h.view_stat,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
        guarded_profile=profile,
    )


def readonly_inspector(
    h: Fixture, profile: GuardedClientProfile
) -> RegistrationViewInspector:
    return RegistrationViewInspector(
        h.root,
        execute=h.exchange,
        proc=h.proc,
        filesystem=lambda _path: os.statvfs_result(
            (4096, 4096, 1024 * 1024, 0, 0, 0, 0, 0, 0, 255)
        ),
        view_stat=h.view_stat,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
        guarded_profile=profile,
    )


def guarded_fixture(h: Fixture, *, writable: bool = True) -> GuardedClientProfile:
    """Set raw image/kernel boundary evidence; no observer, syscall or policy is doubled."""
    profile = GuardedClientProfile("sha256:" + "1" * 64, "2" * 64)
    h.client_config.update(
        Image=profile.image_id,
        Entrypoint=["/usr/local/bin/client-quota-guard"],
        Cmd=[],
        Healthcheck={"Test": ["NONE"]},
    )
    labels = h.client_config["Labels"]
    assert isinstance(labels, dict)
    labels.update(
        {
            "io.popcorntv.retrieval.quota-guard.version": "2",
            "io.popcorntv.retrieval.view-helper.version": "1",
        }
    )
    h.client.update(
        Image=profile.image_id, Path="/usr/local/bin/client-quota-guard", Args=[]
    )
    h.client_host["SecurityOpt"] = [
        "no-new-privileges:true",
        "seccomp=" + json.dumps(json.loads(CLIENT_SECCOMP.read_text())),
    ]
    status = h.proc / "101/status"
    status.write_text(status.read_text() + "Seccomp:\t2\nSeccomp_filters:\t2\n")
    fields = list(h.view_info)
    fields[0], fields[4], fields[5] = stat.S_IFDIR | 0o700, 1000, 1000
    h.view_info = os.stat_result(fields)
    if writable:
        path = h.proc / "101/mountinfo"
        path.write_text(h.root_mount + h.data_mount.replace(" ro,", " rw,"))
    return profile


def mount_line(
    identifier: int,
    device: str,
    root: str,
    target: str,
    options: str = "ro,nosuid,nodev,noexec",
    optional: str = "",
) -> str:
    extra = " " + optional if optional else ""
    return f"{identifier} 1 {device} {root} {target} {options}{extra} - ext4 /dev/synthetic rw\n"


class Fixture:
    """Real private installation files; only process output and kernel metadata are doubled."""

    def __init__(self, base: Path) -> None:
        self.root, self.proc = base / "retrieval", base / "proc"
        self.root.mkdir(mode=0o700)
        for path in (
            self.root / "downloads",
            self.root / "transfer",
            self.root / "transfer/downloads",
            self.root / "config",
            self.root / runtime.CLIENT_PROFILE,
        ):
            path.mkdir(mode=0o700)
        self.binding = DispatchBinding(
            secrets.token_hex(8),
            "b" * 64,
            "net:[1234]",
            str(uuid4()),
            str(uuid4()),
            "source",
            "movie.mp4",
            "c" * 40,
            "d" * 64,
            "e" * 64,
            4,
        )
        write_private(
            self.root / "installation.json",
            json.dumps(
                {
                    "version": 2,
                    "identity": self.binding.installation_id,
                    "storage_uuid": self.binding.storage_id,
                    "wireguard_sha256": "a" * 64,
                    "subnet": "10.231.251.0/24",
                }
            ),
        )
        write_private(self.root / ".lock", "")
        self.gateway_id = "f" * 64
        self.device = (self.root / "transfer/downloads").stat().st_dev
        self.device_text = f"{os.major(self.device)}:{os.minor(self.device)}"
        other = f"{os.major(self.device)}:{os.minor(self.device) + 1}"
        self.root_mount = mount_line(1, other, "/", "/")
        self.data_mount = mount_line(
            2, self.device_text, "/retrieval/transfer/downloads", "/data"
        )
        self.write_proc(101, self.binding.client_id, self.root_mount + self.data_mount)
        self.write_proc(201, self.gateway_id, self.root_mount)
        native = runtime.native_retrieval_images()
        model = json.loads(runtime.COMPOSE.read_text())
        project = runtime.PROJECT_PREFIX + self.binding.installation_id
        self.client_config: dict[str, object] = {
            "User": "1000:1000",
            "Image": native.get("client", model["services"]["client"]["image"]),
            "Labels": {
                runtime.OWNER_LABEL: self.binding.installation_id,
                runtime.PROJECT_LABEL: project,
                "com.docker.compose.service": "client",
            },
        }
        self.gateway_config: dict[str, object] = {
            "User": "0:0",
            "Image": native.get("gluetun", model["services"]["gluetun"]["image"]),
            "Labels": {
                runtime.OWNER_LABEL: self.binding.installation_id,
                runtime.PROJECT_LABEL: project,
                "com.docker.compose.service": "gluetun",
            },
        }
        self.client_state: dict[str, object] = {
            "Pid": 101,
            "StartedAt": "2026-12-09T01:00:00Z",
            "Running": True,
            "Paused": False,
            "Restarting": False,
            "Dead": False,
        }
        self.gateway_state = dict(self.client_state, Pid=201)
        self.client_host: dict[str, object] = {
            "Privileged": False,
            "ReadonlyRootfs": True,
            "CapDrop": ["ALL"],
            "CapAdd": [],
            "SecurityOpt": ["no-new-privileges:true"],
            "PortBindings": {},
            "PidMode": "",
            "NetworkMode": "container:" + self.gateway_id,
        }
        self.gateway_host = dict(
            self.client_host, CapAdd=["NET_ADMIN", "DAC_OVERRIDE"], NetworkMode="bridge"
        )
        self.client_mounts = [
            self.bind("transfer/downloads", "/data", False),
            self.bind("config", "/config", True),
            self.bind("resolv.conf", "/etc/resolv.conf", False),
        ]
        self.gateway_mounts = [
            self.bind("wg0.conf", "/gluetun/wireguard/wg0.conf", False),
            self.bind("gateway-roles.toml", "/gluetun/auth/config.toml", False),
            self.bind("resolv.conf", "/etc/resolv.conf", True),
        ]
        self.client: dict[str, object] = {
            "Id": self.binding.client_id,
            "Name": "/" + project + "-client",
            "Config": self.client_config,
            "State": self.client_state,
            "HostConfig": self.client_host,
            "Mounts": self.client_mounts,
        }
        self.gateway: dict[str, object] = {
            "Id": self.gateway_id,
            "Name": "/" + project + "-gluetun",
            "Config": self.gateway_config,
            "State": self.gateway_state,
            "HostConfig": self.gateway_host,
            "Mounts": self.gateway_mounts,
        }
        self.host_mount: dict[str, object] = {
            "target": str(base),
            "source": "/dev/synthetic",
            "fstype": "ext4",
            "options": "rw,nodev,nosuid,noexec",
            "fsroot": "/",
            "uuid": self.binding.storage_id,
            "maj:min": self.device_text,
        }
        self.calls: list[list[str]] = []
        self.inspections = 0
        self.on_inspect: Callable[[int], None] = lambda _count: None
        self.elapsed, self.now = 0.0, 1_000_000
        self.view_info = (self.root / "transfer/downloads").stat()
        self.inspector = RegistrationViewInspector(
            self.root,
            execute=self.exchange,
            proc=self.proc,
            filesystem=lambda _path: os.statvfs_result(
                (4096, 4096, 1024 * 1024, 0, 0, 0, 0, 0, 0, 255)
            ),
            view_stat=self.view_stat,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )

    def runtime_layout(
        self,
        parent_options: str = "ro,nodev,nosuid,noexec",
        names: tuple[str, ...] = RUNTIME_BINDS,
    ) -> None:
        """Replace the flat host mount by a read-only parent with writable self-binds."""
        parent = self.host_mount
        parent.update(options=parent_options, children=[])
        children = parent["children"]
        assert isinstance(children, list)
        for name in names:
            fsroot = "/retrieval/" + name
            children.append(
                {
                    "target": str(self.root.parent) + fsroot,
                    "source": f"{parent['source']}[{fsroot}]",
                    "fstype": parent["fstype"],
                    "options": "rw,nodev,nosuid,noexec",
                    "fsroot": fsroot,
                    "uuid": parent["uuid"],
                    "maj:min": parent["maj:min"],
                }
            )

    def bind(self, source: str, target: str, writable: bool) -> dict[str, object]:
        return {
            "Type": "bind",
            "Source": str(self.root / source),
            "Destination": target,
            "RW": writable,
            "Propagation": "rprivate",
        }

    def write_proc(
        self, pid: int, identifier: str, mounts: str, start: int = 42
    ) -> None:
        directory = self.proc / str(pid)
        (directory / "ns").mkdir(parents=True)
        # Linux hides the links of the root gateway from the uid 1000 engine (#583).
        if identifier != self.gateway_id:
            (directory / "ns/net").symlink_to(self.binding.namespace_id)
            (directory / "ns/mnt").symlink_to(f"mnt:[{pid}]")
        (directory / "cgroup").write_text(
            "0::/system.slice/docker-" + identifier + ".scope\n"
        )
        (directory / "stat").write_text(
            str(pid)
            + " (process with ) spaces) "
            + " ".join(["S"] + ["0"] * 18 + [str(start)])
        )
        (directory / "status").write_text(
            "Uid:\t1000\t1000\t1000\t1000\nGid:\t1000\t1000\t1000\t1000\nNoNewPrivs:\t1\n"
            + "".join(
                key + ":\t0000000000000000\n"
                for key in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb")
            )
        )
        (directory / "mountinfo").write_text(mounts)

    def view_stat(self, path: Path) -> os.stat_result:
        assert path == self.proc / "101/root/data"
        # A bind cannot be created in an unprivileged fixture; replace this raw stat only.
        return self.view_info

    def exchange(self, args: list[str], data: bytes, limit: int) -> bytes:
        assert data == b""
        assert limit == 1024 * 1024
        self.calls.append(args)
        if args[0] == "findmnt":
            assert args == [
                "findmnt",
                "--json",
                "--mountpoint",
                str(self.root.parent),
                "--submounts",
                "--output",
                runtime.MOUNT_COLUMNS + ",MAJ:MIN",
            ]
            return json.dumps({"filesystems": [self.host_mount]}).encode()
        assert args[:2] == ["docker", "inspect"]
        self.inspections += 1
        self.on_inspect(self.inspections)
        assert args[2:] in (
            [self.binding.client_id],
            [self.binding.client_id, self.gateway_id],
        )
        return json.dumps(
            [self.client] if len(args) == 3 else [self.gateway, self.client]
        ).encode()

    def observe(self) -> RegistrationViewObservation:
        with runtime.locked(self.root):
            return self.inspector.observe_locked(self.binding)


def test_observation_binds_kernel_view_without_reading_payload_or_credentials(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    (h.root / "transfer/downloads/unopened").write_bytes(b"not media evidence")
    result = h.observe()
    assert result.binding == h.binding
    assert result.observed_at_ms == h.now
    assert result.gateway_id == h.gateway_id
    assert result.client_pid == 101
    assert result.client_start_ticks == 42
    assert result.mount_namespace == "mnt:[101]"
    assert result.payload_mount_id == 2
    assert result.gateway_pid == 201
    assert result.gateway_start_ticks == 42
    assert (result.device, result.inode) == (h.view_info.st_dev, h.view_info.st_ino)
    assert not hasattr(result, "vpn_ready")
    assert not hasattr(result, "payload_writes_blocked")
    assert not (h.root / "password").exists()
    assert not (h.root / "wg0.conf").exists()
    assert [args[0] for args in h.calls] == [
        "findmnt",
        "docker",
        "docker",
        "docker",
        "findmnt",
    ]
    assert "downloads" not in repr(
        result
    )  # Host-path details are not printable diagnostics.


@pytest.mark.parametrize(
    "kind", ["writable", "wrong-source", "shared", "duplicate", "extra-bind", "volume"]
)
def test_docker_readonly_mapping_must_be_exact(tmp_path: Path, kind: str) -> None:
    h = Fixture(tmp_path)
    mount = h.client_mounts[0]
    if kind == "writable":
        mount["RW"] = True
    elif kind == "wrong-source":
        mount["Source"] = str(h.root / "config")
    elif kind == "shared":
        mount["Propagation"] = "rshared"
    elif kind == "duplicate":
        h.client_mounts.append(dict(mount))
    elif kind == "extra-bind":
        h.client_mounts.append(h.bind("transfer/downloads", "/other", True))
    else:
        mount["Type"] = "volume"
    with pytest.raises(Refusal, match="view_bind"):
        h.observe()


@pytest.mark.parametrize(
    "kind",
    [
        "privileged",
        "capability",
        "root",
        "pid-mode",
        "rootfs",
        "foreign-image",
        "owner",
        "restarting",
        "gateway-capability",
    ],
)
def test_process_policy_is_checked_before_kernel_observation(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    if kind == "privileged":
        h.client_host["Privileged"] = True
    elif kind == "capability":
        h.client_host["CapAdd"] = ["SYS_ADMIN"]
    elif kind == "root":
        h.client_config["User"] = "0:0"
    elif kind == "pid-mode":
        h.client_host["PidMode"] = "host"
    elif kind == "rootfs":
        h.client_host["ReadonlyRootfs"] = False
    elif kind == "foreign-image":
        h.client_config["Image"] = "foreign:latest"
    elif kind == "owner":
        h.client_config["Labels"] = {}
    elif kind == "restarting":
        h.client_state["Restarting"] = True
    else:
        h.gateway_host["CapAdd"] = ["SYS_ADMIN"]
    with pytest.raises(Refusal, match="view_container|view_client|view_process"):
        h.observe()


@pytest.mark.parametrize("role", ["client", "gateway"])
@pytest.mark.parametrize("grant", ["Devices", "DeviceRequests", "DeviceCgroupRules"])
def test_extra_devices_cannot_bypass_the_readonly_payload_view(
    tmp_path: Path, role: str, grant: str
) -> None:
    h = Fixture(tmp_path)
    host = h.client_host if role == "client" else h.gateway_host
    grants: dict[str, object] = {
        "Devices": [
            {
                "PathOnHost": "/dev/synthetic",
                "PathInContainer": "/dev/backing",
                "CgroupPermissions": "rwm",
            }
        ],
        "DeviceRequests": [
            {"Driver": "cdi", "DeviceIDs": ["all"], "Capabilities": [["gpu"]]}
        ],
        "DeviceCgroupRules": ["b *:* rwm"],
    }
    host[grant] = grants[grant]
    with pytest.raises(Refusal, match="view_container_privileges"):
        h.observe()


@pytest.mark.parametrize(
    "kind",
    [
        "rw",
        "missing-flag",
        "shared",
        "submount",
        "stacked",
        "alias",
        "ancestor-alias",
        "missing-data",
        "missing-root",
        "writable-root",
        "duplicate-id",
        "malformed",
    ],
)
def test_kernel_mounts_must_independently_prove_readonly_isolation(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    raw = h.root_mount + h.data_mount
    if kind == "rw":
        raw = h.root_mount + h.data_mount.replace("ro,nosuid", "rw,nosuid")
    elif kind == "missing-flag":
        raw = raw.replace("nodev,", "")
    elif kind == "shared":
        raw = h.root_mount + mount_line(
            2,
            h.device_text,
            "/retrieval/transfer/downloads",
            "/data",
            optional="shared:1",
        )
    elif kind == "submount":
        raw += mount_line(3, "0:998", "/", "/data/hidden", "rw")
    elif kind == "stacked":
        raw += mount_line(3, h.device_text, "/retrieval/transfer/downloads", "/data")
    elif kind == "alias":
        raw += mount_line(
            3, h.device_text, "/retrieval/transfer/downloads", "/other", "rw"
        )
    elif kind == "ancestor-alias":
        raw += mount_line(3, h.device_text, "/retrieval", "/other", "rw")
    elif kind == "missing-data":
        raw = h.root_mount
    elif kind == "missing-root":
        raw = h.data_mount
    elif kind == "writable-root":
        raw = h.root_mount.replace("ro,nosuid", "rw,nosuid") + h.data_mount
    elif kind == "duplicate-id":
        raw += mount_line(2, "0:998", "/", "/other")
    else:
        raw = "malformed mountinfo"
    (h.proc / "101/mountinfo").write_text(raw)
    with pytest.raises(Refusal, match="view_mount|view_payload|view_root"):
        h.observe()


def test_superblock_rw_does_not_invalidate_a_readonly_bind_and_escaped_paths_parse(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    raw = (
        h.root_mount
        + h.data_mount
        + mount_line(3, "0:998", r"/other\040directory", r"/other\134path")
    )
    assert verify_payload_mounts(raw, h.device, client=True) == 2


@pytest.mark.parametrize(
    "kind",
    [
        "cgroup",
        "namespace",
        "capability",
        "uid",
        "no-new-privileges",
        "view-inode",
        "missing-proc",
        "gateway-payload",
    ],
)
def test_raw_kernel_observations_cannot_be_substituted_by_docker_flags(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    if kind == "cgroup":
        (h.proc / "101/cgroup").write_text(
            "0::/system.slice/docker-" + "a" * 64 + ".scope\n"
        )
    elif kind == "namespace":
        (h.proc / "101/ns/net").unlink()
        (h.proc / "101/ns/net").symlink_to("net:[9999]")
    elif kind == "view-inode":
        h.view_info = (h.root / "config").stat()
    elif kind == "missing-proc":
        (h.proc / "101/mountinfo").unlink()
    elif kind == "gateway-payload":
        (h.proc / "201/mountinfo").write_text(h.root_mount + h.data_mount)
    else:
        path = h.proc / "101/status"
        value = path.read_text()
        if kind == "capability":
            value = value.replace(
                "CapEff:\t0000000000000000", "CapEff:\t0000000000200000"
            )
        elif kind == "uid":
            value = value.replace("Uid:\t1000\t1000\t1000\t1000", "Uid:\t0\t0\t0\t0")
        else:
            value = value.replace("NoNewPrivs:\t1", "NoNewPrivs:\t0")
        path.write_text(value)
    with pytest.raises(Refusal):
        h.observe()


@pytest.mark.parametrize(
    "kind",
    [
        "pid-reuse",
        "restart",
        "gateway-restart",
        "gateway-pid-reuse",
        "mount-change",
        "storage-uuid",
        "clock",
        "elapsed",
    ],
)
def test_collection_refuses_changes_and_expired_observations(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)

    def change(count: int) -> None:
        if count != 3:
            return
        if kind == "pid-reuse":
            path = h.proc / "101/stat"
            path.write_text(path.read_text().removesuffix("42") + "43")
        elif kind == "restart":
            h.client_state["StartedAt"] = "2026-12-09T02:00:00Z"
        elif kind == "gateway-restart":
            h.gateway_state["StartedAt"] = "2026-12-09T02:00:00Z"
        elif kind == "gateway-pid-reuse":
            path = h.proc / "201/stat"
            path.write_text(path.read_text().removesuffix("42") + "43")
        elif kind == "mount-change":
            path = h.proc / "101/mountinfo"
            path.write_text(path.read_text().replace("2 1 ", "3 1 "))
        elif kind == "storage-uuid":
            h.host_mount["uuid"] = str(uuid4())
        elif kind == "clock":
            h.now += 5001
        else:
            h.elapsed = 5

    h.on_inspect = change
    with pytest.raises(Refusal, match="view_observation|view_storage"):
        h.observe()


def test_foreign_installation_refuses_before_any_command(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    changed = replace(h.binding, storage_id=str(uuid4()))
    with runtime.locked(h.root), pytest.raises(Refusal, match="view_installation"):
        h.inspector.observe_locked(changed)
    assert h.calls == []


def test_mount_count_budget_accepts_boundary_and_refuses_one_more(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    raw = (
        h.root_mount
        + h.data_mount
        + "".join(
            mount_line(index, "0:998", "/", f"/other-{index}")
            for index in range(3, 513)
        )
    )
    assert verify_payload_mounts(raw, h.device, client=True) == 2
    mounts = raw + mount_line(513, "0:998", "/", "/one-more")
    with pytest.raises(Refusal, match="view_mount_budget"):
        verify_payload_mounts(mounts, h.device, client=True)


def test_oversized_proc_observation_refuses_without_exposing_raw_content(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    (h.proc / "101/mountinfo").write_text(
        h.root_mount + h.data_mount + "x" * (1024 * 1024)
    )
    with pytest.raises(Refusal, match="^view_observation_budget$"):
        h.observe()


@pytest.mark.parametrize(
    "path", [r"/bad\777escape", "/noncanonical/../path", "//noncanonical"]
)
def test_malformed_mount_paths_refuse_even_outside_payload_tree(
    tmp_path: Path, path: str
) -> None:
    h = Fixture(tmp_path)
    mounts = h.root_mount + h.data_mount + mount_line(3, "0:998", path, "/other")
    with pytest.raises(Refusal, match="view_mount_invalid"):
        verify_payload_mounts(
            mounts,
            h.device,
            client=True,
        )


def test_writable_result_uses_real_kernel_phase_and_preserves_binding_type(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    profile = guarded_fixture(h)
    with runtime.locked(h.root):
        result = writable_inspector(h, profile).observe_locked(h.binding)
    assert isinstance(result, WritableViewObservation)
    assert not isinstance(result, RegistrationViewObservation)
    assert result.binding is h.binding
    assert result.guard_profile_fingerprint == profile.fingerprint()
    assert (result.client_pid, result.client_start_ticks, result.payload_mount_id) == (
        101,
        42,
        2,
    )
    assert result.mount_namespace == "mnt:[101]"
    assert result.gateway_id == h.gateway_id
    assert (result.device, result.inode) == (h.view_info.st_dev, h.view_info.st_ino)
    assert h.client_mounts[0]["RW"] is False  # Docker metadata is not the kernel phase.
    assert all(
        args[0] == "findmnt" or args[:2] == ["docker", "inspect"] for args in h.calls
    )
    assert not hasattr(result, "vpn_ready")
    assert not hasattr(result, "quota_qualified")
    assert "downloads" not in repr(result)
    with pytest.raises(
        Refusal, match="view_container_ownership|view_payload_not_private_readonly"
    ):
        h.observe()


def test_guarded_registration_stays_readonly_and_writable_requires_kernel_change(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    profile = guarded_fixture(h, writable=False)
    inspector = RegistrationViewInspector(
        h.root,
        execute=h.exchange,
        proc=h.proc,
        filesystem=lambda _path: os.statvfs_result(
            (4096, 4096, 1024 * 1024, 0, 0, 0, 0, 0, 0, 255)
        ),
        view_stat=h.view_stat,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
        guarded_profile=profile,
    )
    with runtime.locked(h.root):
        result = inspector.observe_locked(h.binding)
        assert isinstance(result, RegistrationViewObservation)
        assert result.binding is h.binding
        assert not isinstance(result, WritableViewObservation)
        observer = writable_inspector(h, profile)
        with pytest.raises(Refusal, match="view_payload_not_private_writable"):
            observer.observe_locked(h.binding)
        path = h.proc / "101/mountinfo"
        path.write_text(h.root_mount + h.data_mount.replace(" ro,", " rw,"))
        with pytest.raises(Refusal, match="view_payload_not_private_readonly"):
            inspector.observe_locked(h.binding)


@pytest.mark.parametrize("kind", ["missing", "mutable-image", "bad-digest"])
def test_writable_observer_requires_valid_trusted_profile_before_io(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    profile = (
        None
        if kind == "missing"
        else GuardedClientProfile(
            "client:latest" if kind == "mutable-image" else "sha256:" + "1" * 64,
            "not-a-qualification-digest" if kind == "bad-digest" else "2" * 64,
        )
    )
    observer = writable_inspector(h, profile)
    with runtime.locked(h.root), pytest.raises(Refusal, match="view_guard_profile"):
        observer.observe_locked(h.binding)
    assert h.calls == []


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize(
    "kind",
    [
        "image-id",
        "image-ref",
        "entrypoint",
        "command",
        "path",
        "args",
        "health",
        "guard-label",
        "helper-label",
        "root",
        "docker-writable",
    ],
)
def test_guarded_image_must_match_before_and_after_observation(
    tmp_path: Path, kind: str, late: bool
) -> None:
    h = Fixture(tmp_path)
    profile = guarded_fixture(h)

    def mutate(_count: int = 0) -> None:
        if late and _count != 3:
            return
        if kind == "image-id":
            h.client["Image"] = "sha256:" + "3" * 64
        elif kind == "image-ref":
            h.client_config["Image"] = "client:latest"
        elif kind == "entrypoint":
            h.client_config["Entrypoint"] = ["/init"]
        elif kind == "command":
            h.client_config["Cmd"] = ["/bin/sh"]
        elif kind == "path":
            h.client["Path"] = "/init"
        elif kind == "args":
            h.client["Args"] = ["/bin/sh"]
        elif kind == "health":
            h.client_config["Healthcheck"] = {
                "Test": ["CMD", "/usr/local/bin/client-health-guard"]
            }
        elif kind in ("guard-label", "helper-label"):
            labels = h.client_config["Labels"]
            assert isinstance(labels, dict)
            labels[
                "io.popcorntv.retrieval."
                + ("quota-guard" if kind == "guard-label" else "view-helper")
                + ".version"
            ] = "0"
        elif kind == "root":
            h.client_config["User"] = "0:0"
        else:
            h.client_mounts[0]["RW"] = True

    if late:
        h.on_inspect = mutate
    else:
        mutate()
    observer = writable_inspector(h, profile)
    with (
        runtime.locked(h.root),
        pytest.raises(Refusal, match="view_guard|view_bind|view_container"),
    ):
        observer.observe_locked(h.binding)


@pytest.mark.parametrize(
    "kind",
    [
        "single-filter",
        "missing-filter-count",
        "no-seccomp",
        "filter-change",
        "owner",
        "mode",
        "readonly",
        "gateway-alias",
        "submount",
        "noexec",
        "shared",
        "namespace",
        "deadline",
    ],
)
def test_writable_kernel_observation_keeps_existing_confinement(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    profile = guarded_fixture(h)
    status = h.proc / "101/status"
    mounts = h.proc / "101/mountinfo"
    if kind == "single-filter":
        status.write_text(
            status.read_text().replace("Seccomp_filters:\t2", "Seccomp_filters:\t1")
        )
    elif kind == "missing-filter-count":
        status.write_text(status.read_text().replace("Seccomp_filters:\t2\n", ""))
    elif kind == "no-seccomp":
        status.write_text(status.read_text().replace("Seccomp:\t2", "Seccomp:\t0"))
    elif kind == "filter-change":

        def change(count: int) -> None:
            if count == 3:
                status.write_text(
                    status.read_text().replace(
                        "Seccomp_filters:\t2", "Seccomp_filters:\t1"
                    )
                )

        h.on_inspect = change
    elif kind in ("owner", "mode"):
        fields = list(h.view_info)
        fields[4 if kind == "owner" else 0] = (
            1001 if kind == "owner" else stat.S_IFDIR | 0o777
        )
        h.view_info = os.stat_result(fields)
    elif kind == "readonly":
        mounts.write_text(h.root_mount + h.data_mount)
    elif kind == "gateway-alias":
        (h.proc / "201/mountinfo").write_text(h.root_mount + h.data_mount)
    elif kind == "submount":
        mounts.write_text(
            mounts.read_text() + mount_line(3, "0:998", "/", "/data/subtree")
        )
    elif kind == "noexec":
        mounts.write_text(mounts.read_text().replace(",noexec", ""))
    elif kind == "shared":
        mounts.write_text(mounts.read_text().replace(" - ext4", " shared:1 - ext4"))
    elif kind == "namespace":
        path = h.proc / "101/ns/net"
        path.unlink()
        path.symlink_to("net:[9999]")
    else:
        h.on_inspect = lambda _count: setattr(h, "elapsed", 5)
    observer = writable_inspector(h, profile)
    with runtime.locked(h.root), pytest.raises(Refusal, match="view_"):
        observer.observe_locked(h.binding)


def test_writable_phase_does_not_allow_gateway_payload_access(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    with pytest.raises(Refusal, match="view_mount_phase_invalid"):
        verify_payload_mounts(
            h.root_mount + h.data_mount, h.device, client=False, writable=True
        )


def test_guard_profile_identity_is_stable_and_changes_with_qualification() -> None:
    profile = GuardedClientProfile("sha256:" + "1" * 64, "2" * 64)
    assert profile.fingerprint() == replace(profile).fingerprint()
    assert (
        profile.fingerprint()
        != replace(profile, qualification_digest="3" * 64).fingerprint()
    )
    assert "sha256" not in repr(profile)


@pytest.mark.parametrize("writable", [False, True])
def test_empty_mount_flag_refuses_in_both_payload_phases(
    tmp_path: Path, writable: bool
) -> None:
    h = Fixture(tmp_path)
    raw = h.root_mount + h.data_mount.replace(
        "ro,nosuid", "rw,nosuid" if writable else "ro,nosuid"
    )
    changed = raw.replace("nosuid,", "nosuid,,")
    with pytest.raises(Refusal, match="view_mount_invalid"):
        verify_payload_mounts(changed, h.device, client=True, writable=writable)


def test_profile_rotation_during_writable_observation_withdraws_result(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    profile = guarded_fixture(h)
    inspector = writable_inspector(h, profile)

    def rotate(count: int) -> None:
        if count == 3:
            inspector._guarded_profile = replace(profile, qualification_digest="3" * 64)

    h.on_inspect = rotate
    with (
        runtime.locked(h.root),
        pytest.raises(Refusal, match="view_observation_changed"),
    ):
        inspector.observe_locked(h.binding)


def _runtime_inspector(h: Fixture) -> RegistrationViewInspector:
    return RegistrationViewInspector(
        h.root,
        execute=h.exchange,
        proc=h.proc,
        filesystem=lambda _path: os.statvfs_result(
            (4096, 4096, 1024 * 1024, 0, 0, 0, 0, 0, 0, 255)
        ),
        view_stat=h.view_stat,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
        require_runtime_binds=True,
    )


def test_runtime_inspection_accepts_the_read_only_parent_with_four_self_binds(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.runtime_layout()
    with runtime.locked(h.root):
        result = _runtime_inspector(h).observe_locked(h.binding)
    assert result.binding == h.binding


@pytest.mark.parametrize(
    "case", ["flat", "writable-parent", "missing-child", "extra-child", "downloads"]
)
def test_runtime_inspection_refuses_every_other_host_layout(
    tmp_path: Path, case: str
) -> None:
    h = Fixture(tmp_path)
    if case == "writable-parent":
        h.runtime_layout("rw,nodev,nosuid,noexec")
    elif case == "missing-child":
        h.runtime_layout(names=RUNTIME_BINDS[:-1])
    elif case == "extra-child":
        h.runtime_layout(names=(*RUNTIME_BINDS, "cache"))
    elif case == "downloads":
        h.runtime_layout(names=(*RUNTIME_BINDS[:-1], "transfer/downloads"))
    observer = _runtime_inspector(h)
    with runtime.locked(h.root), pytest.raises(Refusal, match="^storage_runtime_"):
        observer.observe_locked(h.binding)


def test_legacy_inspection_keeps_the_flat_mount_and_refuses_the_layered_one(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    assert h.observe().binding == h.binding
    h.runtime_layout()
    with pytest.raises(Refusal, match="^storage_submounts_forbidden$"):
        h.observe()


@pytest.mark.parametrize(
    "security",
    [
        None,
        ["no-new-privileges:true"],
        ["no-new-privileges:true", "seccomp=unconfined"],
        ["no-new-privileges:true", "seccomp={}"],
        ["no-new-privileges:true", "apparmor=unconfined"],
        ["PROFILE", "PROFILE"],
        ["no-new-privileges:true", "PROFILE", "apparmor=unconfined"],
        ["no-new-privileges:true", "WIDENED"],
        ["no-new-privileges:true", 7],
    ],
)
def test_guarded_client_requires_the_exact_reviewed_seccomp_profile(
    tmp_path: Path, security: list[object] | None
) -> None:
    h = Fixture(tmp_path)
    profile = guarded_fixture(h)
    validate_guarded_client(h.client, profile)
    text = CLIENT_SECCOMP.read_text()
    widened = json.loads(text)
    widened["syscalls"].append({"names": ["mount"], "action": "SCMP_ACT_ALLOW"})
    known = {"PROFILE": "seccomp=" + text, "WIDENED": "seccomp=" + json.dumps(widened)}
    h.client_host["SecurityOpt"] = (
        None
        if security is None
        else [
            known.get(item, item) if isinstance(item, str) else item
            for item in security
        ]
    )
    with pytest.raises(Refusal, match="view_guard_container_unqualified"):
        validate_guarded_client(h.client, profile)


def test_guarded_client_refuses_an_image_whose_guard_predates_the_profile(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    profile = guarded_fixture(h)
    labels = h.client_config["Labels"]
    assert isinstance(labels, dict)
    labels["io.popcorntv.retrieval.quota-guard.version"] = "1"
    with pytest.raises(Refusal, match="view_guard_container_unqualified"):
        validate_guarded_client(h.client, profile)


def test_client_profile_is_docker_default_plus_the_three_helper_calls() -> None:
    """The digest is moby/profiles/seccomp v0.2.4 default.json (Docker 29.9.1), canonicalised."""
    profile = json.loads(CLIENT_SECCOMP.read_text())
    assert profile["syscalls"].pop() == {
        "names": ["mount_setattr", "open_tree", "quotactl_fd"],
        "action": "SCMP_ACT_ALLOW",
    }
    canonical = json.dumps(profile, sort_keys=True, separators=(",", ":"))
    assert (
        hashlib.sha256(canonical.encode()).hexdigest()
        == "20ef2b6bfd980e7dd56a971d9ec0d71bc0f2d1184415f2d968a19bbcff9ee2b2"
    )
