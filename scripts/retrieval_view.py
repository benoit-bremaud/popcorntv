"""Observe separate readonly/writable payload phases; never grant complete runtime authority."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

import local_retrieval as runtime
from retrieval_client import Executor, bounded_exchange
from retrieval_config import FREE_RESERVE, Refusal, storage_from_mount
from retrieval_dispatch import DispatchBinding

MAX_OBSERVATION = 1024 * 1024
MAX_MOUNTS = 512


@dataclass(frozen=True, repr=False)
class _ViewIdentity:
    """Shared observed identity; only a phase-specific public result is consumable."""

    binding: DispatchBinding
    observed_at_ms: int
    gateway_id: str
    client_pid: int
    client_start_ticks: int
    mount_namespace: str
    payload_mount_id: int
    device: int
    inode: int
    gateway_pid: int
    gateway_start_ticks: int


@dataclass(frozen=True, repr=False)
class RegistrationViewObservation(_ViewIdentity):
    """One fresh readonly storage/process observation; no complete runtime authority."""


@dataclass(frozen=True, repr=False)
class WritableViewObservation(_ViewIdentity):
    """Actual writable kernel view; never a registration-readonly or quota proof."""

    guard_profile_fingerprint: str


@dataclass(frozen=True, repr=False)
class GuardedClientProfile:
    """Trusted operator input, not a self-attestation from image labels or filter counts.

    The caller must independently verify the qualification record and immutable artifact.
    This component only binds that supplied record to the actual process/image profile.
    """

    image_id: str
    qualification_digest: str

    def fingerprint(self) -> str:
        """Reject mutable image names and malformed record identities before observation."""
        if (
            not isinstance(self.image_id, str)
            or re.fullmatch(r"sha256:[0-9a-f]{64}", self.image_id) is None
            or not isinstance(self.qualification_digest, str)
            or re.fullmatch(r"[0-9a-f]{64}", self.qualification_digest) is None
        ):
            raise Refusal("view_guard_profile_invalid")
        encoded = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("ascii")).hexdigest()


@dataclass(frozen=True, repr=False)
class _Process:
    identifier: str
    pid: int
    started_at: str
    uid: int
    gid: int


def _record(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise Refusal("view_observation_invalid")
    return value


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise Refusal("view_observation_invalid")
        result[key] = value
    return result


def _json(raw: str) -> object:
    def constant(_value: str) -> object:
        raise Refusal("view_observation_invalid")

    try:
        return json.loads(raw, object_pairs_hook=_object, parse_constant=constant)
    except (ValueError, RecursionError):
        raise Refusal("view_observation_invalid") from None


def _read(path: Path) -> str:
    with path.open("rb") as stream:
        raw = stream.read(MAX_OBSERVATION + 1)
    if len(raw) > MAX_OBSERVATION:
        raise Refusal("view_observation_budget")
    return raw.decode("utf-8", errors="strict")


def process_membership(
    base: Path, pid: int, identifier: str, namespace: str
) -> tuple[int, str]:
    """Bind the host PID to its container and expected network namespace."""
    cgroup = _read(base / "cgroup").splitlines()
    if (
        len(cgroup) != 1
        or not cgroup[0].startswith("0::/")
        or not (
            {identifier, "docker-" + identifier + ".scope"}
            & set(cgroup[0][3:].split("/"))
        )
    ):
        raise Refusal("view_process_membership")
    process_stat = _read(base / "stat")
    if not process_stat.startswith(str(pid) + " (") or ") " not in process_stat:
        raise Refusal("view_process_membership")
    fields = process_stat.rsplit(") ", 1)[1].split()
    if len(fields) < 20 or re.fullmatch(r"[1-9][0-9]*", fields[19]) is None:
        raise Refusal("view_process_membership")
    net, mnt = ((base / "ns" / kind).readlink().as_posix() for kind in ("net", "mnt"))
    if (
        net != namespace
        or re.fullmatch(r"net:\[[1-9][0-9]*\]", net) is None
        or re.fullmatch(r"mnt:\[[1-9][0-9]*\]", mnt) is None
    ):
        raise Refusal("view_namespace_changed")
    return int(fields[19]), mnt


def _path(raw: str) -> str:
    # mountinfo escapes exactly these characters, including backslash itself.
    replacements = {"040": " ", "011": "\t", "012": "\n", "134": "\\"}
    if re.search(r"\\(?!040|011|012|134)", raw):
        raise Refusal("view_mount_invalid")
    value = re.sub(r"\\(040|011|012|134)", lambda match: replacements[match[1]], raw)
    if (
        not value.startswith("/")
        or value.startswith("//")
        or str(PurePosixPath(value)) != value
        or ".." in PurePosixPath(value).parts
    ):
        raise Refusal("view_mount_invalid")
    return value


def _overlaps(left: str, right: str) -> bool:
    first, second = PurePosixPath(left), PurePosixPath(right)
    return first == second or first in second.parents or second in first.parents


def guarded_downloads(root: Path) -> Path:
    """The application mounts transfer as a unit. The client sees only its downloads child."""
    device = root.stat().st_dev
    for path in (root / "transfer", root / "transfer/downloads"):
        info = path.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_dev != device
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700
        ):
            raise Refusal("view_transfer_unsafe")
    return root / "transfer/downloads"


def verify_payload_mounts(
    raw: str, device: int, *, client: bool, writable: bool = False
) -> int:
    """Require the requested private kernel phase with no alternate payload-tree exposure."""
    if type(writable) is not bool or (writable and not client):
        raise Refusal("view_mount_phase_invalid")
    lines = raw.splitlines()
    if not 1 <= len(lines) <= MAX_MOUNTS:
        raise Refusal("view_mount_budget")
    expected_device = f"{os.major(device)}:{os.minor(device)}"
    expected_root = "/retrieval/transfer/downloads"
    identifiers: set[int] = set()
    found: list[int] = []
    roots = 0
    for line in lines:
        columns = line.split(" ")
        if "-" not in columns:
            raise Refusal("view_mount_invalid")
        separator = columns.index("-")
        if (
            separator < 6
            or len(columns) != separator + 4
            or any(not part for part in columns)
        ):
            raise Refusal("view_mount_invalid")
        if (
            any(re.fullmatch(r"[1-9][0-9]*", value) is None for value in columns[:2])
            or re.fullmatch(r"[0-9]+:[0-9]+", columns[2]) is None
        ):
            raise Refusal("view_mount_invalid")
        identifier = int(columns[0])
        if identifier in identifiers:
            raise Refusal("view_mount_invalid")
        identifiers.add(identifier)
        root, target = _path(columns[3]), _path(columns[4])
        options = columns[5].split(",")
        if (
            any(not option for option in options)
            or len(set(options)) != len(options)
            or ("ro" in options) == ("rw" in options)
        ):
            raise Refusal("view_mount_invalid")
        payload_target = target == "/data" or target.startswith("/data/")
        alias = columns[2] == expected_device and _overlaps(root, "/retrieval/transfer")
        if payload_target or alias:
            if (
                not client
                or target != "/data"
                or root != expected_root
                or columns[2] != expected_device
                or columns[separator + 1] not in ("ext4", "xfs")
            ):
                raise Refusal("view_payload_alias_or_submount")
            if (
                not {"rw" if writable else "ro", "nosuid", "nodev", "noexec"}.issubset(
                    options
                )
                or columns[6:separator]
            ):
                raise Refusal(
                    "view_payload_not_private_writable"
                    if writable
                    else "view_payload_not_private_readonly"
                )
            found.append(identifier)
        if target == "/":
            roots += 1
            if "ro" not in options:
                raise Refusal("view_root_writable")
    if roots != 1:
        raise Refusal("view_root_mount_missing_or_stacked")
    if client and len(found) != 1:
        raise Refusal("view_payload_mount_missing_or_stacked")
    return found[0] if client else 0


def validate_view_container(
    raw: object,
    role: Literal["client", "gluetun"],
    installation_id: str,
    client_id: str,
    root: Path,
    image: str,
    *,
    phase: Literal["created", "running", "stopped", "retiring"] = "running",
) -> _Process:
    """Validate the common created/running/stopped registration profile without IO."""
    if role not in ("client", "gluetun"):
        raise Refusal("view_container_ownership")
    value = _record(raw)
    config, state, host = (
        _record(value.get(key)) for key in ("Config", "State", "HostConfig")
    )
    labels = _record(config.get("Labels"))
    project = runtime.PROJECT_PREFIX + installation_id
    identifier, pid, started = value.get("Id"), state.get("Pid"), state.get("StartedAt")
    security = host.get("SecurityOpt")
    if (
        not isinstance(identifier, str)
        or re.fullmatch(r"[0-9a-f]{64}", identifier) is None
        or value.get("Name") != "/" + project + "-" + role
        or labels.get(runtime.OWNER_LABEL) != installation_id
        or labels.get(runtime.PROJECT_LABEL) != project
        or labels.get("com.docker.compose.service") != role
        or config.get("Image") != image
    ):
        raise Refusal("view_container_ownership")
    if type(pid) is not int or not isinstance(started, str):
        raise Refusal("view_process_unavailable")
    if phase == "created":
        if (
            state.get("Status") != "created"
            or state.get("Running") is not False
            or pid != 0
            or started != "0001-01-01T00:00:00Z"
            or type(value.get("RestartCount")) is not int
            or value.get("RestartCount") != 0
        ):
            raise Refusal("view_client_already_started")
    elif phase in ("stopped", "retiring"):
        if (
            state.get("Running") is not False
            or pid != 0
            or state.get("Status")
            not in (
                ("created", "exited", "dead", "removing")
                if phase == "retiring"
                else ("created", "exited")
            )
        ):
            raise Refusal("view_process_unavailable")
    elif (
        phase != "running"
        or not 1 <= pid < 2**31
        or not 1 <= len(started) <= 64
        or state.get("Running") is not True
    ):
        raise Refusal("view_process_unavailable")
    state_flags = (
        ("Paused", "Restarting")
        if phase == "retiring"
        else ("Paused", "Restarting", "Dead")
    )
    if any(state.get(key) is not False for key in state_flags) or (
        phase == "retiring" and type(state.get("Dead")) is not bool
    ):
        raise Refusal("view_process_unavailable")
    if (
        host.get("Privileged") is not False
        or host.get("Devices")
        or host.get("DeviceRequests")
        or host.get("DeviceCgroupRules")
        or host.get("ReadonlyRootfs") is not True
        or host.get("CapDrop") != ["ALL"]
        or not isinstance(security, list)
        or "no-new-privileges:true" not in security
        or host.get("PortBindings")
        or host.get("PidMode") not in ("", "private")
    ):
        raise Refusal("view_container_privileges")
    user = config.get("User")
    if not isinstance(user, str) or re.fullmatch(r"[0-9]+:[0-9]+", user) is None:
        raise Refusal("view_client_identity")
    uid, gid = map(int, user.split(":"))
    if role == "client" and (uid == 0 or host.get("CapAdd") or identifier != client_id):
        raise Refusal("view_client_identity")
    mounts = value.get("Mounts")
    added = host.get("CapAdd")
    if role == "gluetun" and (
        uid != 0
        or gid != 0
        or not isinstance(added, list)
        or set(added) != {"NET_ADMIN", "DAC_OVERRIDE"}
    ):
        raise Refusal("view_container_privileges")
    if not isinstance(mounts, list):
        raise Refusal("view_bind_invalid")
    expected = (
        {
            (str(root / "transfer/downloads"), "/data", False),
            (str(root / "config"), "/config", True),
            (str(root / "resolv.conf"), "/etc/resolv.conf", False),
        }
        if role == "client"
        else {
            (str(root / "wg0.conf"), "/gluetun/wireguard/wg0.conf", False),
            (str(root / "resolv.conf"), "/etc/resolv.conf", True),
        }
    )
    observed: set[tuple[str, str, bool]] = set()
    binds = 0
    for item in mounts:
        mount = _record(item)
        if mount.get("Type") == "tmpfs":
            if mount.get("Destination") not in (
                {"/tmp", "/run"} if role == "client" else {"/tmp", "/run", "/gluetun"}
            ):
                raise Refusal("view_bind_invalid")
            continue
        source, target, writable = (
            mount.get("Source"),
            mount.get("Destination"),
            mount.get("RW"),
        )
        if (
            mount.get("Type") != "bind"
            or not isinstance(source, str)
            or not isinstance(target, str)
            or type(writable) is not bool
            or mount.get("Propagation") != "rprivate"
        ):
            raise Refusal("view_bind_invalid")
        observed.add((source, target, writable))
        binds += 1
    if observed != expected or binds != len(expected):
        raise Refusal("view_bind_invalid")
    return _Process(identifier, pid, started, uid, gid)


def validate_guarded_client(raw: object, profile: GuardedClientProfile) -> None:
    """Check immutable guarded startup metadata; this is not live guard qualification."""
    profile.fingerprint()
    value = _record(raw)
    config = _record(value.get("Config"))
    labels = _record(config.get("Labels"))
    health = _record(config.get("Healthcheck"))
    if (
        value.get("Image") != profile.image_id
        or config.get("User") != "1000:1000"
        or config.get("Entrypoint") != ["/usr/local/bin/client-quota-guard"]
        or config.get("Cmd") not in (None, [])
        or value.get("Path") != "/usr/local/bin/client-quota-guard"
        or value.get("Args") != []
        or health.get("Test") != ["CMD", "/usr/local/bin/client-health-guard"]
        or labels.get("io.popcorntv.retrieval.quota-guard.version") != "1"
        or labels.get("io.popcorntv.retrieval.view-helper.version") != "1"
    ):
        raise Refusal("view_guard_container_unqualified")


class _ViewInspector:
    """Read fixed local observations; callers retain the installation lifecycle lock.

    This does not execute in the container, probe a write, read credentials or prove
    network/source/rate policy. Inaccessible host procfs always refuses.
    """

    def __init__(
        self,
        root: Path,
        *,
        execute: Executor = bounded_exchange,
        proc: Path = Path("/proc"),
        filesystem: Callable[[Path], os.statvfs_result] = os.statvfs,
        view_stat: Callable[[Path], os.stat_result] = lambda path: path.lstat(),
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
        guarded_profile: GuardedClientProfile | None = None,
    ) -> None:
        self._root, self._execute, self._proc = root, execute, proc
        self._filesystem, self._now, self._monotonic = filesystem, now, monotonic
        self._view_stat = view_stat
        self._guarded_profile = guarded_profile

    @property
    def installation_root(self) -> Path:
        """Allow concrete composition to refuse a view reader rooted at another installation."""
        return self._root.absolute()

    @property
    def guard_profile_fingerprint(self) -> str:
        """Bind composed observers to the same independently supplied immutable guard profile."""
        if not isinstance(self._guarded_profile, GuardedClientProfile):
            raise Refusal("view_guard_profile_required")
        return self._guarded_profile.fingerprint()

    def _command(self, args: list[str], deadline: float) -> str:
        if self._monotonic() >= deadline:
            raise Refusal("view_observation_timeout")
        result = self._execute(args, b"", MAX_OBSERVATION)
        if self._monotonic() >= deadline or len(result) > MAX_OBSERVATION:
            raise Refusal("view_observation_timeout")
        return result.decode("utf-8", errors="strict")

    def _storage(self, binding: DispatchBinding, deadline: float) -> tuple[int, int]:
        manifest = runtime.installation_manifest(self._root)
        if (manifest["identity"], manifest["storage_uuid"]) != (
            binding.installation_id,
            binding.storage_id,
        ):
            raise Refusal("view_installation_changed")
        runtime.writable_directories(self._root)
        mount = self._root.parent
        raw = self._command(
            [
                "findmnt",
                "--json",
                "--mountpoint",
                str(mount),
                "--submounts",
                "--output",
                runtime.MOUNT_COLUMNS + ",MAJ:MIN",
            ],
            deadline,
        )
        payload = _record(_json(raw))
        fs = self._filesystem(mount)
        storage = storage_from_mount(
            mount,
            json.dumps(payload),
            fs.f_blocks * fs.f_frsize,
            FREE_RESERVE,
            require_writable=False,
        )
        info = guarded_downloads(self._root).lstat()
        rows = payload.get("filesystems")
        if (
            storage.uuid != binding.storage_id
            or not isinstance(rows, list)
            or len(rows) != 1
            or _record(rows[0]).get("maj:min")
            != f"{os.major(info.st_dev)}:{os.minor(info.st_dev)}"
        ):
            raise Refusal("view_storage_changed")
        return info.st_dev, info.st_ino

    def _inspect(
        self,
        binding: DispatchBinding,
        gateway_id: str | None,
        images: dict[str, str],
        deadline: float,
    ) -> tuple[_Process, _Process]:
        identifiers = (
            [binding.client_id]
            if gateway_id is None
            else [binding.client_id, gateway_id]
        )
        raw = _json(self._command(["docker", "inspect", *identifiers], deadline))
        if not isinstance(raw, list) or len(raw) != len(identifiers):
            raise Refusal("view_container_ownership")
        if gateway_id is None:
            row = _record(raw[0])
            if self._guarded_profile is not None:
                validate_guarded_client(row, self._guarded_profile)
            client = validate_view_container(
                row,
                "client",
                binding.installation_id,
                binding.client_id,
                self._root,
                images["client"],
            )
            mode = _record(row.get("HostConfig")).get("NetworkMode")
            if (
                not isinstance(mode, str)
                or re.fullmatch(r"container:[0-9a-f]{64}", mode) is None
            ):
                raise Refusal("view_namespace_changed")
            return self._inspect(
                binding, mode.removeprefix("container:"), images, deadline
            )
        rows = {_record(row).get("Id"): row for row in raw}
        if set(rows) != {binding.client_id, gateway_id}:
            raise Refusal("view_container_ownership")
        if self._guarded_profile is not None:
            validate_guarded_client(rows[binding.client_id], self._guarded_profile)
        client = validate_view_container(
            rows[binding.client_id],
            "client",
            binding.installation_id,
            binding.client_id,
            self._root,
            images["client"],
        )
        gateway = validate_view_container(
            rows[gateway_id],
            "gluetun",
            binding.installation_id,
            binding.client_id,
            self._root,
            images["gluetun"],
        )
        if (
            _record(_record(rows[binding.client_id]).get("HostConfig")).get(
                "NetworkMode"
            )
            != "container:" + gateway_id
        ):
            raise Refusal("view_namespace_changed")
        return client, gateway

    def _process(
        self,
        process: _Process,
        binding: DispatchBinding,
        device: int,
        inode: int,
        *,
        client: bool,
        writable: bool = False,
    ) -> tuple[int, str, int, str]:
        base = self._proc / str(process.pid)
        ticks, mnt = process_membership(
            base, process.pid, process.identifier, binding.namespace_id
        )
        if client:
            status: dict[str, str] = {}
            for line in _read(base / "status").splitlines():
                key, separator, value = line.partition(":")
                if separator:
                    if key in status:
                        raise Refusal("view_process_privileges")
                    status[key] = value.strip()
            if (
                status.get("Uid", "").split() != [str(process.uid)] * 4
                or status.get("Gid", "").split() != [str(process.gid)] * 4
                or status.get("NoNewPrivs") != "1"
                or any(
                    re.fullmatch(r"0{16}", status.get(key, "")) is None
                    for key in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb")
                )
            ):
                raise Refusal("view_process_privileges")
            if self._guarded_profile is not None and (
                status.get("Seccomp") != "2"
                or re.fullmatch(r"[1-9][0-9]{0,8}", status.get("Seccomp_filters", ""))
                is None
                or int(status["Seccomp_filters"]) < 2
            ):
                raise Refusal("view_guard_process_unqualified")
            info = self._view_stat(base / "root/data")
            if not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != (
                device,
                inode,
            ):
                raise Refusal("view_payload_identity")
            if self._guarded_profile is not None and (
                stat.S_IMODE(info.st_mode) != 0o700 or info.st_uid != process.uid
            ):
                raise Refusal("view_payload_identity")
        mounts = _read(base / "mountinfo")
        mount_id = verify_payload_mounts(
            mounts, device, client=client, writable=writable
        )
        return ticks, mnt, mount_id, mounts

    def _observe_locked(
        self, binding: DispatchBinding, *, writable: bool
    ) -> _ViewIdentity:
        binding.validate()
        started, stamp = self._monotonic(), self._now()
        deadline = started + 5
        try:
            profile = self._guarded_profile
            if profile is not None:
                if not isinstance(profile, GuardedClientProfile):
                    raise Refusal("view_guard_profile_invalid")
                profile.fingerprint()
            elif writable:
                raise Refusal("view_guard_profile_required")
            device, inode = self._storage(binding, deadline)
            model = _record(_json(_read(runtime.COMPOSE)))
            services = _record(model.get("services"))
            images: dict[str, str] = {}
            native = runtime.native_retrieval_images()
            for role in ("client", "gluetun"):
                image = native.get(role, _record(services.get(role)).get("image"))
                if not isinstance(image, str):
                    raise Refusal("view_container_ownership")
                images[role] = image
            if profile is not None:
                images["client"] = profile.image_id
            client, gateway = self._inspect(binding, None, images, deadline)
            before_client = self._process(
                client, binding, device, inode, client=True, writable=writable
            )
            before_gateway = self._process(
                gateway, binding, device, inode, client=False
            )
            after = self._inspect(binding, gateway.identifier, images, deadline)
            if (
                after != (client, gateway)
                or self._process(
                    client, binding, device, inode, client=True, writable=writable
                )
                != before_client
                or self._process(gateway, binding, device, inode, client=False)
                != before_gateway
                or self._storage(binding, deadline) != (device, inode)
                or self._guarded_profile != profile
            ):
                raise Refusal("view_observation_changed")
            now = self._now()
            if (
                self._monotonic() >= deadline
                or type(stamp) is not int
                or type(now) is not int
                or not 0 <= stamp <= now <= 9007199254740991
                or now - stamp > 5000
            ):
                raise Refusal("view_observation_timeout")
            return _ViewIdentity(
                binding,
                stamp,
                gateway.identifier,
                client.pid,
                before_client[0],
                before_client[1],
                before_client[2],
                device,
                inode,
                gateway.pid,
                before_gateway[0],
            )
        except (OSError, UnicodeError, ValueError, TypeError, KeyError):
            raise Refusal("view_observation_unavailable") from None


class RegistrationViewInspector(_ViewInspector):
    """Observe only readonly registration views under the caller's lifecycle lock."""

    def observe_locked(self, binding: DispatchBinding) -> RegistrationViewObservation:
        """Never return a writable view to existing registration/network consumers."""
        identity = self._observe_locked(binding, writable=False)
        return RegistrationViewObservation(
            identity.binding,
            identity.observed_at_ms,
            identity.gateway_id,
            identity.client_pid,
            identity.client_start_ticks,
            identity.mount_namespace,
            identity.payload_mount_id,
            identity.device,
            identity.inode,
            identity.gateway_pid,
            identity.gateway_start_ticks,
        )


class WritableViewInspector(_ViewInspector):
    """Observe a guarded writable kernel view without invoking a transition or any exec."""

    def observe_locked(self, binding: DispatchBinding) -> WritableViewObservation:
        """Require the immutable operator profile; quota and lifetime authority stay separate."""
        identity = self._observe_locked(binding, writable=True)
        profile = self._guarded_profile
        if not isinstance(profile, GuardedClientProfile):
            raise Refusal("view_guard_profile_required")
        return WritableViewObservation(
            identity.binding,
            identity.observed_at_ms,
            identity.gateway_id,
            identity.client_pid,
            identity.client_start_ticks,
            identity.mount_namespace,
            identity.payload_mount_id,
            identity.device,
            identity.inode,
            identity.gateway_pid,
            identity.gateway_start_ticks,
            profile.fingerprint(),
        )
