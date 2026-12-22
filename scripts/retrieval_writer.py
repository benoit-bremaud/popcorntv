"""Journal one-way confined client launch and process-tree retirement without clearing dispatch."""

from __future__ import annotations

import base64
import hmac
import json
import os
import re
import sqlite3
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Literal
from uuid import UUID

import local_retrieval as runtime
from retrieval_archive import configuration_identity
from retrieval_client import Executor, bounded_exchange
from retrieval_config import Refusal, client_settings, private_file
from retrieval_dispatch import DispatchBinding, operator_database
from retrieval_lifetime import LifetimeRefusal, generation_path
from retrieval_network import RegistrationNetworkObservation
from retrieval_removal import (
    ContainerRemovalEvidence,
    WriterDaemonIdentity,
    destroy_fingerprint,
    event_window,
    foreground_fingerprint,
    parse_daemon_identity,
    parse_destroy_events,
)
from retrieval_view import (
    GuardedClientProfile,
    RegistrationViewObservation,
    validate_guarded_client,
    validate_view_container,
)

TEXT_FIELDS = (
    "installation_id",
    "client_id",
    "storage_id",
    "cgroup_parent",
    "cgroup_path",
    "boot_id",
    "daemon_id",
    "client_image",
)


def _parent_names(installation: str, parent: str, path: str) -> None:
    if (
        not isinstance(parent, str)
        or not isinstance(path, str)
        or len(parent) > 1024
        or len(path) > 1024
    ):
        raise Refusal("writer_anchor_invalid")
    if parent.startswith("retrieval-writer-"):
        token = parent.removeprefix("retrieval-writer-").removesuffix(".slice")
        try:
            if parent != f"retrieval-writer-{token}.slice" or path != generation_path(
                token
            ):
                raise LifetimeRefusal("lifetime_generation_invalid")
        except LifetimeRefusal:
            raise Refusal("writer_anchor_invalid") from None
        return
    parsed = PurePosixPath(path)
    prefix = "pctv-writer-" + installation + "-"
    if (
        not path.startswith("/")
        or path.startswith("//")
        or str(parsed) != path
        or ".." in parsed.parts
        or not parsed.name.startswith(prefix)
        or re.fullmatch(r"/[A-Za-z0-9_./-]+", path) is None
    ):
        raise Refusal("writer_anchor_invalid")
    try:
        token = parsed.name.removesuffix(".slice").removeprefix(prefix)
        if str(UUID(token)) != token or UUID(token).version != 4:
            raise Refusal("writer_anchor_invalid")
    except ValueError:
        raise Refusal("writer_anchor_invalid") from None
    if parent != path and not (
        parent == parsed.name and parsed.name.endswith(".slice")
    ):
        raise Refusal("writer_anchor_invalid")


@dataclass(frozen=True, repr=False)
class WriterAnchor:
    """Durable pre-start identity of one isolated writer; no adoption from live discovery."""

    installation_id: str
    client_id: str
    storage_id: str
    cgroup_parent: str
    cgroup_path: str
    boot_id: str
    daemon_id: str
    client_image: str
    device: int
    inode: int
    config_device: int
    config_inode: int

    def encode(self) -> str:
        """Validate exact private identity before persistence or a stop request."""
        if any(
            not isinstance(getattr(self, field), str)
            or len(getattr(self, field)) > 1024
            for field in TEXT_FIELDS
        ):
            raise Refusal("writer_anchor_invalid")
        try:
            for value in (self.storage_id, self.boot_id):
                if str(UUID(value)) != value or UUID(value).int == 0:
                    raise Refusal("writer_anchor_invalid")
        except ValueError:
            raise Refusal("writer_anchor_invalid") from None
        if (
            re.fullmatch(r"[0-9a-f]{16}", self.installation_id) is None
            or re.fullmatch(r"[0-9a-f]{64}", self.client_id) is None
        ):
            raise Refusal("writer_anchor_invalid")
        WriterDaemonIdentity(self.daemon_id, "identity-check").validate()
        if (
            re.fullmatch(
                r"(?:sha256:[0-9a-f]{64}|[A-Za-z0-9/._:-]+@sha256:[0-9a-f]{64})",
                self.client_image,
            )
            is None
        ):
            raise Refusal("writer_anchor_invalid")
        _parent_names(self.installation_id, self.cgroup_parent, self.cgroup_path)
        if any(
            type(value) is not int or not 0 < value < 2**64
            for value in (
                self.device,
                self.inode,
                self.config_device,
                self.config_inode,
            )
        ):
            raise Refusal("writer_anchor_invalid")
        encoded = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
        if len(encoded) > 4096:
            raise Refusal("writer_anchor_invalid")
        return encoded


def _decode(raw: object) -> WriterAnchor:
    if not isinstance(raw, str) or len(raw) > 4096:
        raise Refusal("writer_anchor_invalid")
    try:
        value: object = json.loads(raw)
        if (
            not isinstance(value, dict)
            or set(value)
            != {*TEXT_FIELDS, "device", "inode", "config_device", "config_inode"}
            or any(not isinstance(value[field], str) for field in TEXT_FIELDS)
            or type(value["device"]) is not int
            or type(value["inode"]) is not int
            or type(value["config_device"]) is not int
            or type(value["config_inode"]) is not int
        ):
            raise Refusal("writer_anchor_invalid")
        result = WriterAnchor(
            value["installation_id"],
            value["client_id"],
            value["storage_id"],
            value["cgroup_parent"],
            value["cgroup_path"],
            value["boot_id"],
            value["daemon_id"],
            value["client_image"],
            value["device"],
            value["inode"],
            value["config_device"],
            value["config_inode"],
        )
        if result.encode() != raw:
            raise Refusal("writer_anchor_invalid")
        return result
    except (ValueError, RecursionError):
        raise Refusal("writer_anchor_invalid") from None


@dataclass(frozen=True, repr=False)
class WriterExitObservation:
    """Fresh stopped/empty tracked subtree; no provider reconciliation or storage-release grant."""

    anchor: WriterAnchor
    observed_at_ms: int


@dataclass(frozen=True, repr=False)
class WriterRunningObservation:
    """Fresh tracked process/network evidence, without source dispatch or cache/start grants."""

    anchor: WriterAnchor
    observed_at_ms: int
    network: RegistrationNetworkObservation


@dataclass(frozen=True, repr=False)
class WriterObjectRetiredObservation:
    """Fresh retired-object/subtree evidence, never registration or storage-release permission."""

    anchor: WriterAnchor
    observed_at_ms: int
    daemon: WriterDaemonIdentity
    evidence: ContainerRemovalEvidence


@dataclass(frozen=True, repr=False)
class _RetirementRecord:
    requested_ns: int
    daemon: WriterDaemonIdentity
    evidence: ContainerRemovalEvidence | None


def _read(path: Path) -> str:
    with path.open("rb") as stream:
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise Refusal("writer_observation_budget")
    return raw.decode("utf-8")


@dataclass(frozen=True, repr=False)
class WriterIncarnation:
    """Actual live PID/start identity matched to the durable settled writer, not a discovery grant."""

    anchor: WriterAnchor
    pid: int
    start_ticks: int


class WriterLifecycle:
    """Start a tracked read-only incarnation once and retire it under a persistent parent."""

    def __init__(
        self,
        root: Path,
        authorized: Callable[[str], bool],
        *,
        execute: Executor = bounded_exchange,
        proc: Path = Path("/proc"),
        cgroups: Path = Path("/sys/fs/cgroup"),
        descriptor_stat: Callable[[int], os.stat_result] = os.fstat,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        guarded_profile: GuardedClientProfile | None = None,
    ) -> None:
        """Use withdrawal permission independent of runtime health; start has a separate gate."""
        self._root, self._authorized, self._execute = root, authorized, execute
        self._proc, self._cgroups, self._stat = proc, cgroups, descriptor_stat
        self._now, self._clock, self._sleep = now, monotonic, sleep
        self._pid = os.getpid()
        if guarded_profile is not None:
            if not isinstance(guarded_profile, GuardedClientProfile):
                raise Refusal("writer_guard_profile_invalid")
            guarded_profile.fingerprint()
        self._guarded_profile = guarded_profile

    @property
    def installation_root(self) -> Path:
        """Expose the exact private root so composed lifecycle observers cannot cross roots."""
        return self._root.absolute()

    def _permit(self, client: str) -> dict[str, object]:
        if (
            os.getpid() != self._pid
            or re.fullmatch(r"[0-9a-f]{64}", client) is None
            or self._authorized(client) is not True
        ):
            raise Refusal("writer_permission_unavailable")
        return runtime.installation_manifest(self._root)

    @contextmanager
    def _history(
        self, client: str
    ) -> Iterator[tuple[sqlite3.Connection, dict[str, object]]]:
        try:
            manifest = self._permit(client)
            with operator_database(self._root) as db:
                if db.execute(
                    "SELECT version,installation,storage FROM runtime WHERE id=1"
                ).fetchone() != (1, manifest["identity"], manifest["storage_uuid"]):
                    raise Refusal("writer_installation_changed")
                self._require_writer_schema(db)
                yield db, manifest
        except (OSError, sqlite3.Error, ValueError, UnicodeError, TypeError, KeyError):
            raise Refusal("writer_state_unavailable") from None

    @contextmanager
    def _scope(
        self, client: str
    ) -> Iterator[tuple[sqlite3.Connection, dict[str, object]]]:
        try:
            with runtime.locked(self._root), self._history(client) as history:
                yield history
        except OSError:
            raise Refusal("writer_state_unavailable") from None

    def _command(self, args: list[str], deadline: float) -> str:
        self._budget(deadline)
        result = self._execute(args, b"", 1024 * 1024)
        self._budget(deadline)
        if len(result) > 1024 * 1024:
            raise Refusal("writer_observation_budget")
        return result.decode("utf-8")

    def _authorize(self, anchor: WriterAnchor) -> None:
        manifest = self._permit(anchor.client_id)
        if (manifest["identity"], manifest["storage_uuid"]) != (
            anchor.installation_id,
            anchor.storage_id,
        ):
            raise Refusal("writer_installation_changed")

    def _daemon(self, deadline: float) -> WriterDaemonIdentity:
        return parse_daemon_identity(
            self._command(["docker", "info", "--format", "{{json .}}"], deadline)
        )

    def _client_image(self) -> str:
        if self._guarded_profile is not None:
            self._guarded_profile.fingerprint()
            return self._guarded_profile.image_id
        native = runtime.native_retrieval_images()
        image = native.get(
            "client",
            json.loads(runtime.COMPOSE.read_text())["services"]["client"]["image"],
        )
        if not isinstance(image, str):
            raise Refusal("writer_image_unavailable")
        return image

    def _boot(self) -> str:
        value = _read(self._proc / "sys/kernel/random/boot_id").strip()
        if str(UUID(value)) != value or UUID(value).int == 0:
            raise Refusal("writer_boot_changed")
        return value

    @contextmanager
    def _parent(self, anchor: WriterAnchor, deadline: float) -> Iterator[int]:
        anchor.encode()
        if self._daemon(deadline).identifier != anchor.daemon_id:
            raise Refusal("writer_daemon_changed")
        if self._boot() != anchor.boot_id:
            raise Refusal("writer_boot_changed")
        path = self._cgroups / anchor.cgroup_path.removeprefix("/")
        if (
            self._cgroups.absolute() != self._cgroups.resolve()
            or path.absolute() != path.resolve()
        ):
            raise Refusal("writer_parent_changed")
        mounted = json.loads(
            self._command(
                [
                    "findmnt",
                    "--json",
                    "--target",
                    str(path),
                    "--output",
                    "TARGET,FSTYPE,FSROOT,MAJ:MIN",
                ],
                deadline,
            )
        )
        rows = mounted["filesystems"]
        if (
            not isinstance(rows, list)
            or len(rows) != 1
            or rows[0].get("target") != str(self._cgroups)
            or rows[0].get("fstype") != "cgroup2"
            or rows[0].get("fsroot") != "/"
            or rows[0].get("maj:min")
            != f"{os.major(anchor.device)}:{os.minor(anchor.device)}"
        ):
            raise Refusal("writer_parent_changed")
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            self._parent_identity(fd, anchor)
            yield fd
        finally:
            os.close(fd)

    def _parent_identity(self, fd: int, anchor: WriterAnchor) -> None:
        info = self._stat(fd)
        path = self._cgroups / anchor.cgroup_path.removeprefix("/")
        current = path.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != 0
            or info.st_mode & 0o022
            or (info.st_dev, info.st_ino) != (anchor.device, anchor.inode)
            or (current.st_dev, current.st_ino) != (anchor.device, anchor.inode)
            or self._boot() != anchor.boot_id
        ):
            raise Refusal("writer_parent_changed")

    def _events(self, fd: int, anchor: WriterAnchor) -> bool:
        self._parent_identity(fd, anchor)
        values: dict[str, str] = {}
        for name in ("cgroup.type", "cgroup.events"):
            descriptor = os.open(
                name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd
            )
            try:
                raw = os.read(descriptor, 4097)
            finally:
                os.close(descriptor)
            if len(raw) > 4096:
                raise Refusal("writer_observation_budget")
            text = raw.decode("utf-8")
            if name == "cgroup.type":
                if text.strip() != "domain":
                    raise Refusal("writer_parent_type")
            else:
                for line in text.splitlines():
                    fields = line.split()
                    if (
                        len(fields) != 2
                        or fields[0] in values
                        or fields[0] not in {"populated", "frozen"}
                        or fields[1] not in {"0", "1"}
                    ):
                        raise Refusal("writer_events_invalid")
                    values[fields[0]] = fields[1]
        if set(values) != {"populated", "frozen"} or values["frozen"] != "0":
            raise Refusal("writer_events_invalid")
        self._parent_identity(fd, anchor)
        return values["populated"] == "0"

    def _inspect(
        self,
        anchor: WriterAnchor,
        deadline: float,
        phase: str,
        expected: tuple[int, int] | None = None,
    ) -> bool:
        if configuration_identity(self._root) != (
            anchor.config_device,
            anchor.config_inode,
        ):
            raise Refusal("writer_config_changed")
        raw = json.loads(
            self._command(["docker", "inspect", anchor.client_id], deadline)
        )
        if not isinstance(raw, list) or len(raw) != 1 or not isinstance(raw[0], dict):
            raise Refusal("writer_container_changed")
        item = raw[0]
        host, state = item["HostConfig"], item["State"]
        image = anchor.client_image
        if self._guarded_profile is not None:
            if image != self._client_image():
                raise Refusal("writer_guard_profile_changed")
            validate_guarded_client(item, self._guarded_profile)
        selected: Literal["created", "running", "stopped", "retiring"] = (
            "created"
            if phase == "created"
            else "running"
            if state.get("Running") is True
            else "retiring"
            if phase == "retiring"
            else "stopped"
        )
        process = validate_view_container(
            item,
            "client",
            anchor.installation_id,
            anchor.client_id,
            self._root,
            image,
            phase=selected,
        )
        if (
            host.get("CgroupParent") != anchor.cgroup_parent
            or host.get("CgroupnsMode") != "private"
            or host.get("RestartPolicy") != {"Name": "no", "MaximumRetryCount": 0}
        ):
            raise Refusal("writer_container_confinement")
        if selected == "running":
            if self._guarded_profile is not None and item.get("ExecIDs") not in (
                None,
                [],
            ):
                raise Refusal("writer_exec_unsettled")
            if expected is not None:
                process_stat = _read(self._proc / str(process.pid) / "stat")
                fields = process_stat.rsplit(") ", 1)[-1].split()
                if (
                    process.pid != expected[0]
                    or not process_stat.startswith(str(process.pid) + " (")
                    or len(fields) < 20
                    or not fields[19].isdigit()
                    or int(fields[19]) != expected[1]
                ):
                    raise Refusal("writer_process_changed")
            groups = _read(self._proc / str(process.pid) / "cgroup").splitlines()
            if (
                len(groups) != 1
                or not groups[0].startswith("0::" + anchor.cgroup_path + "/")
                or not (
                    {anchor.client_id, "docker-" + anchor.client_id + ".scope"}
                    & set(groups[0].split("/"))
                )
            ):
                raise Refusal("writer_container_confinement")
            return False
        if item.get("ExecIDs") not in (None, []):
            raise Refusal("writer_exec_unsettled")
        return True

    def prepare(self, client: str, parent: str, path: str) -> WriterAnchor:
        """Commit an empty never-started incarnation before a separate qualified launcher runs."""
        with self._scope(client) as (db, manifest):
            _parent_names(str(manifest["identity"]), parent, path)
            if (
                db.execute(
                    "SELECT 1 FROM promotions WHERE state='started' LIMIT 1"
                ).fetchone()
                is not None
                or db.execute("SELECT 1 FROM provider_retirements LIMIT 1").fetchone()
                is not None
                or db.execute(
                    "SELECT 1 FROM controls WHERE state='started' LIMIT 1"
                ).fetchone()
                is not None
                or db.execute(
                    "SELECT 1 FROM relocations WHERE state='started' LIMIT 1"
                ).fetchone()
                is not None
                or db.execute(
                    "SELECT 1 FROM dispatches WHERE state='started' LIMIT 1"
                ).fetchone()
                is not None
                or db.execute(
                    "SELECT 1 FROM writer_fences WHERE client<>? AND state NOT IN ('fenced','retired') LIMIT 1",
                    (client,),
                ).fetchone()
                is not None
            ):
                raise Refusal("writer_history_unsettled")
            target = self._cgroups / path.removeprefix("/")
            info = target.lstat()
            deadline = self._clock() + 5
            config_device, config_inode = configuration_identity(self._root)
            anchor = WriterAnchor(
                str(manifest["identity"]),
                client,
                str(manifest["storage_uuid"]),
                parent,
                path,
                self._boot(),
                self._daemon(deadline).identifier,
                self._client_image(),
                info.st_dev,
                info.st_ino,
                config_device,
                config_inode,
            )
            encoded = anchor.encode()
            row = db.execute(
                "SELECT anchor,state FROM writer_fences WHERE client=?", (client,)
            ).fetchone()
            if row is not None and row != (encoded, "prepared"):
                raise Refusal("writer_history_conflict")
            with self._parent(anchor, deadline) as fd:
                self._inspect(anchor, deadline, "created")
                if not self._events(fd, anchor):
                    raise Refusal("writer_parent_not_empty")
                self._authorize(anchor)
                self._budget(deadline)
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "INSERT OR IGNORE INTO writer_fences(client,parent,anchor,state) VALUES (?,?,?,'prepared')",
                    (client, path, encoded),
                )
                if db.execute(
                    "SELECT anchor,state FROM writer_fences WHERE client=?", (client,)
                ).fetchone() != (encoded, "prepared"):
                    raise Refusal("writer_history_conflict")
                db.execute("COMMIT")
            return anchor

    def pending(self) -> WriterAnchor | None:
        """Discover the old unresolved incarnation without inferring liveness or adopting it."""
        try:
            if os.getpid() != self._pid:
                raise Refusal("writer_permission_unavailable")
            with runtime.locked(self._root):
                manifest = runtime.installation_manifest(self._root)
                with operator_database(self._root) as db:
                    if db.execute(
                        "SELECT version,installation,storage FROM runtime WHERE id=1"
                    ).fetchone() != (1, manifest["identity"], manifest["storage_uuid"]):
                        raise Refusal("writer_installation_changed")
                    self._require_writer_schema(db)
                    rows = db.execute(
                        "SELECT client FROM writer_fences WHERE state NOT IN ('fenced','retired') LIMIT 2"
                    ).fetchall()
                    if not rows:
                        return None
                    if len(rows) != 1 or not isinstance(rows[0][0], str):
                        raise Refusal("writer_history_conflict")
                    anchor, _state = self._load(db, manifest, rows[0][0])
                    self._authorize(anchor)
                    return anchor
        except (OSError, sqlite3.Error, ValueError, UnicodeError, TypeError, KeyError):
            raise Refusal("writer_state_unavailable") from None

    def _load(
        self, db: sqlite3.Connection, manifest: dict[str, object], client: str
    ) -> tuple[WriterAnchor, str]:
        row = db.execute(
            "SELECT anchor,state FROM writer_fences WHERE client=?", (client,)
        ).fetchone()
        if row is None:
            raise Refusal("writer_untracked")
        anchor = _decode(row[0])
        if (
            anchor.client_id != client
            or anchor.installation_id != manifest["identity"]
            or anchor.storage_id != manifest["storage_uuid"]
            or row[1]
            not in {
                "prepared",
                "starting",
                "running",
                "fencing",
                "fenced",
                "retiring",
                "retired",
            }
        ):
            raise Refusal("writer_history_conflict")
        return anchor, str(row[1])

    @staticmethod
    def _require_writer_schema(db: sqlite3.Connection) -> None:
        db.execute(
            "SELECT launch_state,launch_pid,launch_ticks,removal_requested_ns,removal_daemon_id,removal_daemon_version,removal_event_ns,removal_fingerprint,removal_evidence FROM writer_fences LIMIT 0"
        )

    def _launch_record(
        self, db: sqlite3.Connection, client: str
    ) -> tuple[str, tuple[int, int] | None]:
        row = db.execute(
            "SELECT launch_state,launch_pid,launch_ticks FROM writer_fences WHERE client=?",
            (client,),
        ).fetchone()
        if row is None or row[0] not in {"unissued", "uncertain", "settled"}:
            raise Refusal("writer_history_conflict")
        if row[1:] == (None, None):
            return str(row[0]), None
        if (
            type(row[1]) is not int
            or type(row[2]) is not int
            or not 0 < row[1] < 2**31
            or not 0 < row[2] < 2**64
        ):
            raise Refusal("writer_history_conflict")
        return str(row[0]), (row[1], row[2])

    def _start_permitted(
        self, anchor: WriterAnchor, permit: Callable[[WriterAnchor], bool]
    ) -> None:
        self._authorize(anchor)
        if permit(anchor) is not True:
            raise Refusal("writer_start_unqualified")
        self._authorize(anchor)

    def _launch_files(self, anchor: WriterAnchor) -> None:
        runtime.verify_runtime_files(self._root, self._permit(anchor.client_id))
        runtime.empty_persisted_queue(self._root)
        password = private_file(self._root / "password")
        settings = private_file(
            self._root / runtime.CLIENT_PROFILE / "qBittorrent.conf", 1024 * 1024
        )
        match = re.search(
            r'(?m)^WebUI\\Password_PBKDF2="@ByteArray\(([A-Za-z0-9+/=]+):[A-Za-z0-9+/=]+\)"$',
            settings,
        )
        limit = re.search(
            r"(?m)^Session\\GlobalDLSpeedLimit=([1-9][0-9]{0,6})$", settings
        )
        if (
            re.fullmatch(r"[0-9a-f]{64}", password) is None
            or match is None
            or limit is None
        ):
            raise Refusal("writer_initial_settings_invalid")
        try:
            salt = base64.b64decode(match[1], validate=True)
        except ValueError:
            raise Refusal("writer_initial_settings_invalid") from None
        expected = client_settings(password, salt, int(limit[1]) * 1024)
        if not hmac.compare_digest(settings.encode(), expected.encode()):
            raise Refusal("writer_initial_settings_changed")

    def _running(
        self,
        anchor: WriterAnchor,
        fd: int,
        deadline: float,
        observe: Callable[[WriterAnchor], RegistrationNetworkObservation],
        permit: Callable[[WriterAnchor], bool],
        expected_process: tuple[int, int] | None,
    ) -> WriterRunningObservation:
        self._start_permitted(anchor, permit)
        stamp = self._now()
        self._budget(deadline)
        network = observe(anchor)
        self._budget(deadline)
        if not isinstance(network, RegistrationNetworkObservation):
            raise Refusal("writer_network_unconfirmed")
        binding, view = network.binding, network.view
        if not isinstance(binding, DispatchBinding) or not isinstance(
            view, RegistrationViewObservation
        ):
            raise Refusal("writer_network_unconfirmed")
        if (
            (binding.installation_id, binding.client_id, binding.storage_id)
            != (anchor.installation_id, anchor.client_id, anchor.storage_id)
            or view.binding != binding
            or re.fullmatch(r"[0-9a-f]{64}", network.profile_fingerprint) is None
        ):
            raise Refusal("writer_network_unconfirmed")
        process = (view.client_pid, view.client_start_ticks)
        if any(type(value) is not int or value <= 0 for value in process) or (
            expected_process is not None and process != expected_process
        ):
            raise Refusal("writer_process_changed")
        self._running_process(anchor, fd, deadline, process)
        self._start_permitted(anchor, permit)
        runtime.verify_runtime_files(self._root, self._permit(anchor.client_id))
        self._running_process(anchor, fd, deadline, process)
        self._authorize(anchor)
        result = WriterRunningObservation(
            anchor, min(stamp, network.observed_at_ms, view.observed_at_ms), network
        )
        self._running_fresh(result)
        self._budget(deadline)
        return result

    def _running_process(
        self, anchor: WriterAnchor, fd: int, deadline: float, process: tuple[int, int]
    ) -> None:
        if self._inspect(anchor, deadline, "current", process) or self._events(
            fd, anchor
        ):
            raise Refusal("writer_not_running")

    def _running_fresh(self, result: WriterRunningObservation) -> None:
        network = result.network
        self._fresh(result.observed_at_ms)
        self._fresh(network.observed_at_ms)
        self._fresh(network.view.observed_at_ms)
        now = self._now()
        if (
            type(network.maximum_handshake_age_ms) is not int
            or not 1 <= network.maximum_handshake_age_ms <= 180_000
            or type(network.handshake_at_ms) is not int
            or not 0 < network.handshake_at_ms <= now
            or now - network.handshake_at_ms > network.maximum_handshake_age_ms
        ):
            raise Refusal("writer_network_unconfirmed")

    def launch(
        self,
        client: str,
        *,
        permit_start: Callable[[WriterAnchor], bool],
        observe_network: Callable[[WriterAnchor], RegistrationNetworkObservation],
    ) -> WriterRunningObservation:
        """Start once under trusted local gates; the network callback must use locked observers.

        Running evidence is not source/cache authority. Replay/recovery is observation-only
        after genuine foreground settlement; uncertain launch remains blocked.
        """
        with self._scope(client) as (db, manifest):
            anchor, state = self._load(db, manifest, client)
            launch, expected = self._launch_record(db, client)
            if (
                state not in {"prepared", "starting", "running"}
                or launch == "uncertain"
            ):
                raise Refusal("writer_launch_unsettled")
            if state == "running" and (launch != "settled" or expected is None):
                raise Refusal("writer_history_conflict")
            deadline = self._clock() + 20
            with self._parent(anchor, deadline) as fd:
                if state == "running":
                    return self._running(
                        anchor, fd, deadline, observe_network, permit_start, expected
                    )
                if state == "prepared":
                    if (
                        launch != "unissued"
                        or expected is not None
                        or db.execute(
                            "SELECT 1 FROM dispatches WHERE state='started' LIMIT 1"
                        ).fetchone()
                        is not None
                        or db.execute(
                            "SELECT 1 FROM writer_fences WHERE client<>? AND state NOT IN ('fenced','retired') LIMIT 1",
                            (client,),
                        ).fetchone()
                        is not None
                    ):
                        raise Refusal("writer_history_unsettled")
                    self._inspect(anchor, deadline, "created")
                    if not self._events(fd, anchor):
                        raise Refusal("writer_parent_not_empty")
                    self._launch_files(anchor)
                    self._start_permitted(anchor, permit_start)
                    db.execute("BEGIN IMMEDIATE")
                    if (
                        db.execute(
                            "UPDATE writer_fences SET state='starting',launch_state='uncertain' WHERE client=? AND anchor=? AND state='prepared' AND launch_state='unissued'",
                            (client, anchor.encode()),
                        ).rowcount
                        != 1
                    ):
                        raise Refusal("writer_history_conflict")
                    db.execute("COMMIT")
                elif state != "starting" or launch != "settled" or expected is not None:
                    raise Refusal("writer_history_conflict")
                try:
                    if state == "prepared":
                        self._launch_files(anchor)
                        self._inspect(anchor, deadline, "created")
                        if not self._events(fd, anchor):
                            raise Refusal("writer_parent_not_empty")
                        self._start_permitted(anchor, permit_start)
                        self._command(["docker", "start", client], deadline)
                        db.execute("BEGIN IMMEDIATE")
                        if (
                            db.execute(
                                "UPDATE writer_fences SET launch_state='settled' WHERE client=? AND anchor=? AND state='starting' AND launch_state='uncertain'",
                                (client, anchor.encode()),
                            ).rowcount
                            != 1
                        ):
                            raise Refusal("writer_history_conflict")
                        db.execute("COMMIT")
                    result = self._running(
                        anchor, fd, deadline, observe_network, permit_start, None
                    )
                    self._start_permitted(anchor, permit_start)
                    self._running_process(
                        anchor,
                        fd,
                        deadline,
                        (
                            result.network.view.client_pid,
                            result.network.view.client_start_ticks,
                        ),
                    )
                    self._authorize(anchor)
                    self._running_fresh(result)
                    self._budget(deadline)
                    db.execute("BEGIN IMMEDIATE")
                    if (
                        db.execute(
                            "UPDATE writer_fences SET state='running',launch_pid=?,launch_ticks=? WHERE client=? AND anchor=? AND state='starting' AND launch_state='settled'",
                            (
                                result.network.view.client_pid,
                                result.network.view.client_start_ticks,
                                client,
                                anchor.encode(),
                            ),
                        ).rowcount
                        != 1
                    ):
                        raise Refusal("writer_history_conflict")
                    db.execute("COMMIT")
                    self._running_fresh(result)
                    return result
                except BaseException:
                    try:
                        self._withdraw_launch(db, anchor)
                    except (Refusal, OSError, sqlite3.Error, ValueError, TypeError):
                        raise Refusal(
                            "writer_launch_and_withdrawal_unconfirmed"
                        ) from None
                    raise

    def _withdraw_launch(self, db: sqlite3.Connection, anchor: WriterAnchor) -> None:
        # Withdrawal is deliberately not a writer-exit receipt, especially after uncertain start.
        if db.in_transaction:
            db.execute("ROLLBACK")
        db.execute("BEGIN IMMEDIATE")
        if (
            db.execute(
                "UPDATE writer_fences SET state='fencing' WHERE client=? AND anchor=? AND state IN ('starting','running')",
                (anchor.client_id, anchor.encode()),
            ).rowcount
            != 1
        ):
            raise Refusal("writer_history_conflict")
        db.execute("COMMIT")
        self._authorize(anchor)
        self._command(
            ["docker", "stop", "--time", "5", anchor.client_id], self._clock() + 12
        )

    def running_anchor_locked(self, client: str) -> WriterAnchor:
        """Retain the existing anchor API while observing the exact recorded live process."""
        return self.running_incarnation_locked(client).anchor

    def running_incarnation_locked(self, client: str) -> WriterIncarnation:
        """Gate future authority on the recorded live incarnation under its caller-held lock."""
        with self._history(client) as (db, manifest):
            anchor, state = self._load(db, manifest, client)
            launch, process = self._launch_record(db, client)
            if state != "running" or launch != "settled" or process is None:
                raise Refusal("writer_not_running")
            deadline = self._clock() + 5
            with self._parent(anchor, deadline) as fd:
                if self._inspect(anchor, deadline, "current", process) or self._events(
                    fd, anchor
                ):
                    raise Refusal("writer_not_running")
                self._authorize(anchor)
                self._budget(deadline)
                return WriterIncarnation(anchor, process[0], process[1])

    def fence(self, client: str) -> WriterExitObservation:
        """Journal before stop; positively observe exit without clearing any pending dispatch."""
        with self._scope(client) as (db, manifest):
            anchor, state = self._load(db, manifest, client)
            launch, _process = self._launch_record(db, client)
            if state in {"retiring", "retired"}:
                raise Refusal("writer_object_retirement_required")
            deadline = self._clock() + 15
            with self._parent(anchor, deadline) as fd:
                if launch == "unissued":
                    self._inspect(anchor, deadline, "created")
                if state != "fenced":
                    self._inspect(anchor, deadline, "current")
                    db.execute("BEGIN IMMEDIATE")
                    changed = db.execute(
                        "UPDATE writer_fences SET state='fencing' WHERE client=? AND anchor=? AND state IN ('prepared','starting','running','fencing')",
                        (client, anchor.encode()),
                    ).rowcount
                    if changed != 1:
                        raise Refusal("writer_history_conflict")
                    db.execute("COMMIT")
                    self._authorize(anchor)
                    if launch == "uncertain":
                        self._command(
                            ["docker", "stop", "--time", "5", client], deadline
                        )
                        raise Refusal("writer_launch_unsettled")
                    if not self._inspect(anchor, deadline, "current"):
                        self._authorize(anchor)
                        self._command(
                            ["docker", "stop", "--time", "5", client], deadline
                        )
                observation = self._observe(anchor, fd, deadline)
                self._authorize(anchor)
                if state != "fenced":
                    db.execute("BEGIN IMMEDIATE")
                    if (
                        db.execute(
                            "UPDATE writer_fences SET state='fenced' WHERE client=? AND anchor=? AND state='fencing'",
                            (client, anchor.encode()),
                        ).rowcount
                        != 1
                    ):
                        raise Refusal("writer_history_conflict")
                    db.execute("COMMIT")
                self._fresh(observation.observed_at_ms)
                return observation

    def _removal_record(
        self, db: sqlite3.Connection, anchor: WriterAnchor, state: str
    ) -> _RetirementRecord:
        row = db.execute(
            "SELECT removal_requested_ns,removal_daemon_id,removal_daemon_version,removal_evidence,removal_event_ns,removal_fingerprint FROM writer_fences WHERE client=?",
            (anchor.client_id,),
        ).fetchone()
        if (
            row is None
            or type(row[0]) is not int
            or not 0 < row[0] < 2**63
            or not isinstance(row[1], str)
            or not isinstance(row[2], str)
        ):
            raise Refusal("writer_removal_history_invalid")
        daemon = WriterDaemonIdentity(row[1], row[2])
        daemon.validate()
        if daemon.identifier != anchor.daemon_id:
            raise Refusal("writer_daemon_changed")
        if state == "retiring":
            if row[3:] != (None, None, None):
                raise Refusal("writer_removal_history_invalid")
            return _RetirementRecord(row[0], daemon, None)
        if (
            state != "retired"
            or row[3] not in {"foreground", "event"}
            or not isinstance(row[5], str)
            or re.fullmatch(r"[0-9a-f]{64}", row[5]) is None
        ):
            raise Refusal("writer_removal_history_invalid")
        if row[3] == "foreground":
            if row[4] is not None or row[5] != foreground_fingerprint(
                anchor.encode(), daemon, row[0]
            ):
                raise Refusal("writer_removal_history_invalid")
            evidence = ContainerRemovalEvidence("foreground", row[5])
        else:
            if (
                type(row[4]) is not int
                or not row[0] <= row[4] < 2**63
                or row[5]
                != destroy_fingerprint(
                    anchor.client_id,
                    anchor.installation_id,
                    anchor.client_image,
                    row[4],
                )
            ):
                raise Refusal("writer_removal_history_invalid")
            evidence = ContainerRemovalEvidence("event", row[5], row[4])
        return _RetirementRecord(row[0], daemon, evidence)

    def _remove_permitted(
        self,
        anchor: WriterAnchor,
        daemon: WriterDaemonIdentity,
        permit: Callable[[WriterAnchor, WriterDaemonIdentity], bool],
        deadline: float,
    ) -> None:
        self._authorize(anchor)
        if daemon.identifier != anchor.daemon_id or self._daemon(deadline) != daemon:
            raise Refusal("writer_daemon_changed")
        if permit(anchor, daemon) is not True:
            raise Refusal("writer_removal_unqualified")
        self._authorize(anchor)
        if self._daemon(deadline) != daemon:
            raise Refusal("writer_daemon_changed")

    def _destroy_event(
        self, anchor: WriterAnchor, record: _RetirementRecord, deadline: float
    ) -> ContainerRemovalEvidence | None:
        lower, upper, upper_ns = event_window(record.requested_ns, self._now())
        raw = self._command(
            [
                "docker",
                "events",
                "--since",
                lower,
                "--until",
                upper,
                "--filter",
                "type=container",
                "--filter",
                "event=destroy",
                "--filter",
                "container=" + anchor.client_id,
                "--format",
                "{{json .}}",
            ],
            deadline,
        )
        proof = parse_destroy_events(
            raw,
            client=anchor.client_id,
            installation=anchor.installation_id,
            image=anchor.client_image,
            requested_ns=record.requested_ns,
            upper_ns=upper_ns,
        )
        return (
            None
            if proof is None
            else ContainerRemovalEvidence("event", proof.fingerprint, proof.time_ns)
        )

    def _retired_observation(
        self,
        anchor: WriterAnchor,
        record: _RetirementRecord,
        evidence: ContainerRemovalEvidence,
        fd: int,
        deadline: float,
        permit: Callable[[WriterAnchor, WriterDaemonIdentity], bool],
    ) -> WriterObjectRetiredObservation:
        stamp = self._now()
        self._remove_permitted(anchor, record.daemon, permit, deadline)
        if not self._events(fd, anchor):
            raise Refusal("writer_exit_unconfirmed")
        self._remove_permitted(anchor, record.daemon, permit, deadline)
        if not self._events(fd, anchor):
            raise Refusal("writer_exit_unconfirmed")
        self._authorize(anchor)
        self._fresh(stamp)
        self._budget(deadline)
        return WriterObjectRetiredObservation(anchor, stamp, record.daemon, evidence)

    def _quiesce_removal(
        self,
        anchor: WriterAnchor,
        record: _RetirementRecord,
        fd: int,
        deadline: float,
        permit: Callable[[WriterAnchor, WriterDaemonIdentity], bool],
    ) -> None:
        self._remove_permitted(anchor, record.daemon, permit, deadline)
        if not self._inspect(anchor, deadline, "retiring"):
            self._remove_permitted(anchor, record.daemon, permit, deadline)
            self._command(["docker", "stop", "--time", "5", anchor.client_id], deadline)
        for attempt in range(10):
            if (
                self._inspect(anchor, deadline, "retiring")
                and self._events(fd, anchor)
                and self._inspect(anchor, deadline, "retiring")
                and self._events(fd, anchor)
            ):
                return
            if attempt < 9:
                self._sleep(0.1)
                self._budget(deadline)
        raise Refusal("writer_exit_unconfirmed")

    def retire_object(
        self,
        client: str,
        *,
        permit_remove: Callable[[WriterAnchor, WriterDaemonIdentity], bool],
    ) -> WriterObjectRetiredObservation:
        """Retire only this tracked object, preserving all bind data and pending registrations.

        The independent local permit must qualify the exact daemon's removal/start exclusion
        semantics. CLI absence cannot replace foreground completion or a matching destroy event.
        """
        with self._scope(client) as (db, manifest):
            anchor, state = self._load(db, manifest, client)
            deadline = self._clock() + 30
            with self._parent(anchor, deadline) as fd:
                if state == "retired":
                    record = self._removal_record(db, anchor, state)
                    if record.evidence is None:
                        raise Refusal("writer_removal_history_invalid")
                    return self._retired_observation(
                        anchor, record, record.evidence, fd, deadline, permit_remove
                    )
                if state == "retiring":
                    record = self._removal_record(db, anchor, state)
                else:
                    daemon = self._daemon(deadline)
                    self._remove_permitted(anchor, daemon, permit_remove, deadline)
                    self._inspect(anchor, deadline, "retiring")
                    now = self._now()
                    if type(now) is not int or not 0 < now < (2**63 - 1) // 1_000_000:
                        raise Refusal("writer_removal_clock_invalid")
                    record = _RetirementRecord(now * 1_000_000, daemon, None)
                    db.execute("BEGIN IMMEDIATE")
                    if (
                        db.execute(
                            "UPDATE writer_fences SET state='retiring',removal_requested_ns=?,removal_daemon_id=?,removal_daemon_version=? WHERE client=? AND anchor=? AND state=? AND removal_requested_ns IS NULL",
                            (
                                record.requested_ns,
                                daemon.identifier,
                                daemon.version,
                                client,
                                anchor.encode(),
                                state,
                            ),
                        ).rowcount
                        != 1
                    ):
                        raise Refusal("writer_history_conflict")
                    db.execute("COMMIT")
                self._remove_permitted(anchor, record.daemon, permit_remove, deadline)
                evidence = self._destroy_event(anchor, record, deadline)
                if evidence is None:
                    self._quiesce_removal(anchor, record, fd, deadline, permit_remove)
                    self._remove_permitted(
                        anchor, record.daemon, permit_remove, deadline
                    )
                    self._command(["docker", "rm", client], deadline)
                    evidence = ContainerRemovalEvidence(
                        "foreground",
                        foreground_fingerprint(
                            anchor.encode(), record.daemon, record.requested_ns
                        ),
                    )
                result = self._retired_observation(
                    anchor, record, evidence, fd, deadline, permit_remove
                )
                db.execute("BEGIN IMMEDIATE")
                if (
                    db.execute(
                        "UPDATE writer_fences SET state='retired',removal_evidence=?,removal_event_ns=?,removal_fingerprint=? WHERE client=? AND anchor=? AND state='retiring' AND removal_requested_ns=? AND removal_daemon_id=? AND removal_daemon_version=?",
                        (
                            evidence.kind,
                            evidence.event_ns,
                            evidence.fingerprint,
                            client,
                            anchor.encode(),
                            record.requested_ns,
                            record.daemon.identifier,
                            record.daemon.version,
                        ),
                    ).rowcount
                    != 1
                ):
                    raise Refusal("writer_history_conflict")
                db.execute("COMMIT")
                self._fresh(result.observed_at_ms)
                return result

    def observe_retired(
        self,
        client: str,
        *,
        permit_remove: Callable[[WriterAnchor, WriterDaemonIdentity], bool],
    ) -> WriterObjectRetiredObservation:
        """Read a durable retirement receipt with new daemon/parent observations and no mutation."""
        with self._scope(client) as (db, manifest):
            return self._read_retired(db, manifest, client, permit_remove)

    def observe_retired_locked(
        self,
        client: str,
        *,
        permit_remove: Callable[[WriterAnchor, WriterDaemonIdentity], bool],
    ) -> WriterObjectRetiredObservation:
        """Reobserve retirement within the caller's held lifecycle lock; never reacquire it."""
        with self._history(client) as (db, manifest):
            return self._read_retired(db, manifest, client, permit_remove)

    def _read_retired(
        self,
        db: sqlite3.Connection,
        manifest: dict[str, object],
        client: str,
        permit: Callable[[WriterAnchor, WriterDaemonIdentity], bool],
    ) -> WriterObjectRetiredObservation:
        anchor, state = self._load(db, manifest, client)
        if state != "retired":
            raise Refusal("writer_object_retirement_unconfirmed")
        record = self._removal_record(db, anchor, state)
        if record.evidence is None:
            raise Refusal("writer_removal_history_invalid")
        deadline = self._clock() + 5
        with self._parent(anchor, deadline) as fd:
            return self._retired_observation(
                anchor, record, record.evidence, fd, deadline, permit
            )

    def observe(self, client: str) -> WriterExitObservation:
        """Reobserve fenced history under an acquired lock, issuing no client mutation."""
        with self._scope(client) as (db, manifest):
            return self._read_exit(db, manifest, client)

    def observe_locked(self, client: str) -> WriterExitObservation:
        """Read inside the authority provider's already held lifecycle lock; never reacquire it."""
        with self._history(client) as (db, manifest):
            return self._read_exit(db, manifest, client)

    def _read_exit(
        self, db: sqlite3.Connection, manifest: dict[str, object], client: str
    ) -> WriterExitObservation:
        anchor, state = self._load(db, manifest, client)
        launch, _process = self._launch_record(db, client)
        if state != "fenced" or launch == "uncertain":
            raise Refusal("writer_exit_unconfirmed")
        deadline = self._clock() + 5
        with self._parent(anchor, deadline) as fd:
            if launch == "unissued":
                self._inspect(anchor, deadline, "created")
            result = self._observe(anchor, fd, deadline)
            self._authorize(anchor)
            self._fresh(result.observed_at_ms)
            return result

    def _observe(
        self, anchor: WriterAnchor, fd: int, deadline: float
    ) -> WriterExitObservation:
        for attempt in range(10):
            stamp = self._now()
            stopped = self._inspect(anchor, deadline, "current")
            if (
                stopped
                and self._events(fd, anchor)
                and self._inspect(anchor, deadline, "current")
                and self._events(fd, anchor)
            ):
                self._fresh(stamp)
                self._budget(deadline)
                return WriterExitObservation(anchor, stamp)
            if attempt < 9:
                self._sleep(0.1)
                self._budget(deadline)
        raise Refusal("writer_exit_unconfirmed")

    def _fresh(self, stamp: int) -> None:
        now = self._now()
        if (
            type(stamp) is not int
            or type(now) is not int
            or not 0 <= stamp <= now <= 9007199254740991
            or now - stamp > 5000
        ):
            raise Refusal("writer_observation_stale")

    def _budget(self, deadline: float) -> None:
        if self._clock() >= deadline:
            raise Refusal("writer_operation_timeout")
