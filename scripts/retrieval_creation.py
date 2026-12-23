"""Create one guarded stopped client; never start, replace or adopt an uncertain object."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import UUID

import local_retrieval as runtime
from retrieval_client import Executor, bounded_exchange
from retrieval_config import (
    FREE_RESERVE,
    Refusal,
    guarded_downloads,
    storage_from_mount,
)
from retrieval_dispatch import operator_database
from retrieval_view import (
    CLIENT_SECCOMP,
    GuardedClientProfile,
    _json,
    _read,
    _record,
    gateway_namespace_command,
    validate_guarded_client,
    validate_view_container,
)
from retrieval_writer import _parent_names

TMPFS = {
    "/tmp": "rw,nosuid,nodev,noexec,size=32m,uid=1000,gid=1000",
    "/run": "rw,nosuid,nodev,exec,size=32m,uid=1000,gid=1000",
}
ENVIRONMENT = {
    "S6_READ_ONLY_ROOT": "1",
    "WEBUI_PORT": "8080",
    "TORRENTING_PORT": "6881",
    "TZ": "Etc/UTC",
    "UMASK": "077",
}
LOG_CONFIG = {"Type": "json-file", "Config": {"max-size": "10m", "max-file": "3"}}


@dataclass(frozen=True, repr=False)
class ClientCreationPlan:
    """Fixed first-installation metadata; image qualification is independent trusted input."""

    installation_id: str
    storage_id: str
    gateway_id: str
    profile: GuardedClientProfile
    cgroup_parent: str
    cgroup_path: str

    def validate(self) -> None:
        if (
            re.fullmatch(r"[0-9a-f]{16}", self.installation_id) is None
            or re.fullmatch(r"[0-9a-f]{64}", self.gateway_id) is None
            or not isinstance(self.profile, GuardedClientProfile)
            or str(UUID(self.storage_id)) != self.storage_id
            or UUID(self.storage_id).int == 0
        ):
            raise Refusal("creation_plan_invalid")
        self.profile.fingerprint()
        _parent_names(self.installation_id, self.cgroup_parent, self.cgroup_path)
        if len(json.dumps(asdict(self))) > 8192:
            raise Refusal("creation_plan_invalid")


@dataclass(frozen=True, repr=False)
class ClientCreationReceipt:
    """Genuine foreground created-ID/readback only; not a writer anchor or launch authority."""

    plan: ClientCreationPlan
    client_id: str
    namespace_id: str
    gateway_pid: int
    gateway_start_ticks: int
    observed_at_ms: int


class GuardedClientCreator:
    """Operator-only stopped creation, with no CLI/listener or current runtime wiring."""

    def __init__(
        self,
        root: Path,
        permit: Callable[[ClientCreationPlan], bool],
        *,
        execute: Executor = bounded_exchange,
        proc: Path = Path("/proc"),
        filesystem: Callable[[Path], os.statvfs_result] = os.statvfs,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._root, self._permit, self._execute, self._proc = (
            root.absolute(),
            permit,
            execute,
            proc,
        )
        self._filesystem, self._now, self._clock = filesystem, now, monotonic
        self._pid, self._attempted = os.getpid(), False

    def _command(
        self, args: list[str], deadline: float, limit: int = 1024 * 1024
    ) -> bytes:
        if self._clock() >= deadline:
            raise Refusal("creation_deadline")
        raw = self._execute(args, b"", limit)
        if type(raw) is not bytes or len(raw) > limit or self._clock() >= deadline:
            raise Refusal("creation_unconfirmed")
        return raw

    def _local(self, plan: ClientCreationPlan, deadline: float) -> None:
        plan.validate()
        if (
            os.getpid() != self._pid
            or self._clock() >= deadline
            or (os.getuid(), os.geteuid(), os.getgid()) != (1000, 1000, 1000)
        ):
            raise Refusal("creation_operator_unqualified")
        if (
            len(str(self._root)) > 1024
            or re.fullmatch(r"/[A-Za-z0-9_./-]+", str(self._root)) is None
        ):
            raise Refusal("creation_bind_path_unsupported")
        manifest = runtime.installation_manifest(self._root)
        if (manifest["identity"], manifest["storage_uuid"]) != (
            plan.installation_id,
            plan.storage_id,
        ):
            raise Refusal("creation_installation_changed")
        if self._permit(plan) is not True:
            raise Refusal("creation_permission_unavailable")
        runtime.verify_runtime_files(self._root, manifest)
        runtime.empty_persisted_queue(self._root)
        if any(
            next(path.iterdir(), None) is not None
            for path in (guarded_downloads(self._root), self._root / "downloads")
        ):
            raise Refusal("creation_cache_not_empty")
        with operator_database(self._root) as db:
            if db.execute(
                "SELECT version,installation,storage FROM runtime WHERE id=1"
            ).fetchone() != (1, plan.installation_id, plan.storage_id):
                raise Refusal("creation_journal_changed")
            for table in (
                "writer_fences",
                "dispatches",
                "relocations",
                "controls",
                "promotions",
                "provider_retirements",
                "films",
            ):
                if db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is not None:
                    raise Refusal("creation_history_not_empty")
        fs = self._filesystem(self._root.parent)
        raw = self._command(
            [
                "findmnt",
                "--json",
                "--mountpoint",
                str(self._root.parent),
                "--submounts",
                "--output",
                runtime.MOUNT_COLUMNS + ",MAJ:MIN",
            ],
            deadline,
        ).decode("utf-8")
        payload = _record(_json(raw))
        storage = storage_from_mount(
            self._root.parent,
            raw,
            fs.f_blocks * fs.f_frsize,
            FREE_RESERVE,
            require_writable=False,
        )
        rows = payload.get("filesystems")
        device = (self._root / "transfer/downloads").stat().st_dev
        if (
            storage.uuid != plan.storage_id
            or not isinstance(rows, list)
            or len(rows) != 1
            or _record(rows[0]).get("maj:min")
            != f"{os.major(device)}:{os.minor(device)}"
        ):
            raise Refusal("creation_storage_changed")
        if (
            runtime.installation_manifest(self._root) != manifest
            or self._permit(plan) is not True
        ):
            raise Refusal("creation_permission_unavailable")

    def _gateway(
        self, plan: ClientCreationPlan, deadline: float
    ) -> tuple[int, str, int, str]:
        raw: object = _json(
            self._command(["docker", "inspect", plan.gateway_id], deadline).decode(
                "utf-8"
            )
        )
        if (
            not isinstance(raw, list)
            or len(raw) != 1
            or _record(raw[0]).get("Id") != plan.gateway_id
        ):
            raise Refusal("creation_gateway_unqualified")
        services = _record(_record(_json(_read(runtime.COMPOSE))).get("services"))
        image = runtime.native_retrieval_images().get(
            "gluetun", _record(services.get("gluetun")).get("image")
        )
        if not isinstance(image, str):
            raise Refusal("creation_gateway_unqualified")
        process = validate_view_container(
            raw[0], "gluetun", plan.installation_id, "0" * 64, self._root, image
        )
        base = self._proc / str(process.pid)
        stat = _read(base / "stat")
        fields = stat.rsplit(") ", 1)[-1].split()
        groups = _read(base / "cgroup").splitlines()
        if (
            len(groups) != 1
            or not groups[0].startswith("0::/")
            or not (
                {plan.gateway_id, "docker-" + plan.gateway_id + ".scope"}
                & set(groups[0][3:].split("/"))
            )
        ):
            raise Refusal("creation_gateway_unqualified")
        if (
            not stat.startswith(str(process.pid) + " (")
            or len(fields) < 20
            or re.fullmatch(r"[1-9][0-9]{0,19}", fields[19]) is None
        ):
            raise Refusal("creation_gateway_unqualified")
        # The caller compares two complete reads, so a restart between these steps is refused.
        namespace = (
            self._command(gateway_namespace_command(plan.gateway_id), deadline, 1024)
            .decode("ascii")
            .removesuffix("\n")
        )
        if re.fullmatch(r"net:\[[1-9][0-9]{0,19}\]", namespace) is None:
            raise Refusal("creation_gateway_unqualified")
        return process.pid, process.started_at, int(fields[19]), namespace

    def _arguments(self, plan: ClientCreationPlan) -> list[str]:
        name = runtime.PROJECT_PREFIX + plan.installation_id + "-client"
        args = [
            "docker",
            "create",
            "--name",
            name,
            "--pull",
            "never",
            "--network",
            "container:" + plan.gateway_id,
            "--user",
            "1000:1000",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--security-opt",
            "seccomp=" + str(CLIENT_SECCOMP),
            "--cgroupns",
            "private",
            "--cgroup-parent",
            plan.cgroup_parent,
            "--restart",
            "no",
            "--memory",
            "805306368",
            "--cpus",
            "1",
            "--pids-limit",
            "128",
            "--stop-timeout",
            "20",
            "--log-driver",
            "json-file",
            "--log-opt",
            "max-size=10m",
            "--log-opt",
            "max-file=3",
            # A periodic check would add a second process to the client: the engine then fences it.
            "--no-healthcheck",
            "--entrypoint",
            "/usr/local/bin/client-quota-guard",
        ]
        for key, value in (
            (runtime.OWNER_LABEL, plan.installation_id),
            (runtime.PROJECT_LABEL, runtime.PROJECT_PREFIX + plan.installation_id),
            ("com.docker.compose.service", "client"),
        ):
            args.extend(("--label", key + "=" + value))
        for key, value in ENVIRONMENT.items():
            args.extend(("--env", key + "=" + value))
        for target, options in TMPFS.items():
            args.extend(("--tmpfs", target + ":" + options))
        for source, target, readonly in (
            ("config", "/config", False),
            ("transfer/downloads", "/data", True),
            ("resolv.conf", "/etc/resolv.conf", True),
        ):
            value = f"type=bind,source={self._root / source},target={target},bind-propagation=rprivate"
            args.extend(("--mount", value + (",readonly" if readonly else "")))
        args.append(plan.profile.image_id)
        return args

    def _created(
        self, plan: ClientCreationPlan, identifier: str, deadline: float
    ) -> None:
        raw = _json(
            self._command(["docker", "inspect", identifier], deadline).decode("utf-8")
        )
        if (
            not isinstance(raw, list)
            or len(raw) != 1
            or _record(raw[0]).get("Id") != identifier
        ):
            raise Refusal("creation_readback_invalid")
        value = _record(raw[0])
        validate_view_container(
            value,
            "client",
            plan.installation_id,
            identifier,
            self._root,
            plan.profile.image_id,
            phase="created",
        )
        validate_guarded_client(value, plan.profile)
        host, config = _record(value.get("HostConfig")), _record(value.get("Config"))
        environment = config.get("Env")
        if (
            not isinstance(environment, list)
            or len(environment) > 256
            or any(
                not isinstance(item, str) or len(item) > 4096 for item in environment
            )
        ):
            raise Refusal("creation_environment_invalid")
        pairs = [str(item).partition("=") for item in environment]
        if any(not key or not separator for key, separator, _value in pairs) or len(
            {key for key, _separator, _value in pairs}
        ) != len(pairs):
            raise Refusal("creation_environment_invalid")
        observed = {key: item for key, _separator, item in pairs}
        if any(observed.get(key) != item for key, item in ENVIRONMENT.items()):
            raise Refusal("creation_environment_invalid")
        if (
            value.get("ExecIDs") not in (None, [])
            or host.get("NetworkMode") != "container:" + plan.gateway_id
            or host.get("CgroupParent") != plan.cgroup_parent
            or host.get("CgroupnsMode") != "private"
            or host.get("RestartPolicy") != {"Name": "no", "MaximumRetryCount": 0}
            or host.get("Memory") != 805306368
            or host.get("NanoCpus") != 1_000_000_000
            or host.get("PidsLimit") != 128
            or host.get("Tmpfs") != TMPFS
            or host.get("LogConfig") != LOG_CONFIG
            or host.get("AutoRemove") is not False
            or host.get("PublishAllPorts") is not False
        ):
            raise Refusal("creation_profile_changed")

    def create(self, plan: ClientCreationPlan) -> ClientCreationReceipt:
        """Return only a genuine created ID; never retry, lookup-adopt, remove or launch."""
        deadline = self._clock() + 30
        if self._attempted:
            raise Refusal("creation_already_attempted")
        try:
            with runtime.locked(self._root):
                self._local(plan, deadline)
                name = runtime.PROJECT_PREFIX + plan.installation_id + "-client"
                if (
                    self._command(
                        [
                            "docker",
                            "ps",
                            "--all",
                            "--no-trunc",
                            "--filter",
                            "name=^/" + name + "$",
                            "--format",
                            "{{.ID}}",
                        ],
                        deadline,
                        1024,
                    )
                    != b""
                ):
                    raise Refusal("creation_name_occupied")
                gateway = self._gateway(plan, deadline)
                self._local(plan, deadline)
                self._attempted = True
                raw = self._command(self._arguments(plan), deadline, 1024)
                if re.fullmatch(rb"[0-9a-f]{64}\n?", raw) is None:
                    raise Refusal("creation_foreground_unconfirmed")
                identifier = raw.decode("ascii").removesuffix("\n")
                self._created(plan, identifier, deadline)
                self._local(plan, deadline)
                if self._gateway(plan, deadline) != gateway:
                    raise Refusal("creation_gateway_changed")
                if self._permit(plan) is not True or os.getpid() != self._pid:
                    raise Refusal("creation_permission_unavailable")
                stamp = self._now()
                if (
                    type(stamp) is not int
                    or not 0 <= stamp <= 9007199254740991
                    or self._clock() >= deadline
                ):
                    raise Refusal("creation_deadline")
                return ClientCreationReceipt(
                    plan, identifier, gateway[3], gateway[0], gateway[2], stamp
                )
        except (OSError, sqlite3.Error, UnicodeError, ValueError, TypeError, KeyError):
            raise Refusal("creation_unavailable") from None
