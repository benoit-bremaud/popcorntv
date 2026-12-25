"""Tracked retrieval lifecycle on the Pi (ADR-0053): create once per session, reuse the exact IDs.

`install` brings up the gateway alone, creates the guarded client and the acquisition
Prowlarr stopped on `container:<gateway id>`, and records the three IDs. `start` starts the
recorded gateway, then Prowlarr, and proves both share one network namespace; the writer
launch alone starts the client. `stop` stops Prowlarr, the client, then the gateway.

A restarted gateway keeps its ID but gets a new namespace, and running dependents silently
lose their network. Start therefore never restarts a gateway while a dependent runs, and
compares namespaces, not IDs. A replaced gateway is refused: close the session, then start a
new one (`retrieval_session.py`, #564).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import stat
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from xml.parsers import expat

import local_retrieval as runtime
from retrieval_config import Refusal, private_file
from retrieval_creation import ClientCreationPlan, GuardedClientCreator
from retrieval_view import GuardedClientProfile, gateway_namespace_command

LOGGER = logging.getLogger("retrieval.tracked")
RECORD = "tracked.json"
RECORD_KIND = "popcorntv-retrieval-tracked-v1"
PROWLARR_CONFIG = "prowlarr"
PROWLARR_SETTINGS_FILE = "config.xml"
# Compared in lower case. The engine reaches Prowlarr on this address only (ADR-0049).
PROWLARR_SETTINGS = {
    "AuthenticationMethod": "forms",
    "AuthenticationRequired": "enabled",
    "BindAddress": "127.0.0.1",
}
PROWLARR_TMPFS = {
    "/tmp": "rw,nosuid,nodev,noexec,size=32m,uid=1000,gid=1000,mode=0700",
    "/run": "rw,nosuid,nodev,exec,size=16m,uid=1000,gid=1000,mode=0755",
}
PROWLARR_ENVIRONMENT = {"S6_READ_ONLY_ROOT": "1", "TZ": "Etc/UTC", "UMASK": "077"}
PROWLARR_MEMORY = 256 * 1024**2
LOG_CONFIG = {"Type": "json-file", "Config": {"max-size": "10m", "max-file": "3"}}
IDENTIFIER = re.compile(r"[0-9a-f]{64}")
IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
HEALTH_SECONDS = 90

Run = Callable[[list[str]], str]


@dataclass(frozen=True)
class TrackedIds:
    """The three immutable container IDs bound at first installation."""

    gateway: str
    client: str
    prowlarr: str

    def validate(self) -> None:
        values = (self.gateway, self.client, self.prowlarr)
        if len(set(values)) != 3 or any(
            not isinstance(value, str) or IDENTIFIER.fullmatch(value) is None
            for value in values
        ):
            raise Refusal("tracked_record_invalid")

    def by_role(self) -> dict[str, str]:
        return {
            "gluetun": self.gateway,
            "client": self.client,
            "prowlarr": self.prowlarr,
        }


def read_record(root: Path) -> TrackedIds:
    """Read the private record without following links; any doubt is a refusal."""
    try:
        descriptor = os.open(root / RECORD, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        raise Refusal("tracked_installation_missing") from None
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1
            or not 0 < info.st_size <= 4096
        ):
            raise Refusal("tracked_record_unsafe")
        value = json.loads(os.read(descriptor, 4097))
    finally:
        os.close(descriptor)
    if not isinstance(value, dict) or set(value) != {
        "kind",
        "gateway",
        "client",
        "prowlarr",
    }:
        raise Refusal("tracked_record_invalid")
    if value["kind"] != RECORD_KIND:
        raise Refusal("tracked_record_invalid")
    ids = TrackedIds(value["gateway"], value["client"], value["prowlarr"])
    ids.validate()
    return ids


def write_record(root: Path, ids: TrackedIds) -> None:
    """Create the record once; an existing one is never overwritten."""
    ids.validate()
    payload = json.dumps(
        {
            "kind": RECORD_KIND,
            "gateway": ids.gateway,
            "client": ids.client,
            "prowlarr": ids.prowlarr,
        },
        sort_keys=True,
    ).encode("ascii")
    descriptor = os.open(
        root / RECORD,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600,
    )
    try:
        os.write(descriptor, payload)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _inspect(run: Run, identifier: str) -> dict[str, object]:
    raw = json.loads(run(["docker", "inspect", identifier]))
    if not isinstance(raw, list) or len(raw) != 1 or not isinstance(raw[0], dict):
        raise Refusal("container_inspection_invalid")
    item: dict[str, object] = raw[0]
    if item.get("Id") != identifier:
        raise Refusal("container_inspection_invalid")
    return item


def _state(item: dict[str, object]) -> dict[str, object]:
    state = item.get("State")
    if not isinstance(state, dict) or type(state.get("Running")) is not bool:
        raise Refusal("container_inspection_invalid")
    return state


def _qualified(namespace: str) -> str:
    if re.fullmatch(r"net:\[[1-9][0-9]{0,19}\]", namespace) is None:
        raise Refusal("namespace_unavailable")
    return namespace


def _namespace(proc: Path, item: dict[str, object]) -> str:
    """Measure a running uid 1000 container's network namespace from its host PID."""
    pid = _state(item).get("Pid")
    if type(pid) is not int or pid < 1:
        raise Refusal("namespace_unavailable")
    return _qualified((proc / str(pid) / "ns/net").readlink().as_posix())


def _withdraw(root: Path, identity: str) -> None:
    """Fail closed after a partial mutation; a failed stop gets its own refusal."""
    try:
        runtime.stop(root, identity)
    except Refusal:
        raise Refusal("lifecycle_and_cleanup_failed") from None


class _FlatSettings:
    """Read `<Config><Name>value</Name></Config>`. A DTD, an attribute or a deeper element is refused.

    The Pi runs the system Python without `defusedxml`, so expat refuses the DTD itself: without
    one, no entity can be declared.
    """

    def __init__(self) -> None:
        self.values: list[tuple[str, str]] = []
        self._path: list[str] = []
        self._text = ""

    def parse(self, raw: str) -> list[tuple[str, str]]:
        parser = expat.ParserCreate()
        parser.StartDoctypeDeclHandler = self._doctype
        parser.StartElementHandler = self._open
        parser.EndElementHandler = self._close
        parser.CharacterDataHandler = self._append
        parser.Parse(raw, True)
        return self.values

    def _doctype(self, *_declaration: object) -> None:
        raise Refusal("prowlarr_settings_invalid")

    def _open(self, name: str, attributes: dict[str, str]) -> None:
        self._path.append(name)
        self._text = ""
        # Prowlarr writes no attribute, and refuses to start on a namespace.
        if attributes or self._path[0] != "Config" or len(self._path) > 2:
            raise Refusal("prowlarr_settings_invalid")

    def _append(self, text: str) -> None:
        self._text += text

    def _close(self, name: str) -> None:
        if len(self._path) == 2:
            self.values.append((name, self._text.strip()))
        self._path.pop()


def verify_prowlarr_settings(root: Path) -> None:
    """Refuse a Prowlarr that skips its login or listens beyond the loopback address (#514)."""
    try:
        raw = private_file(root / PROWLARR_CONFIG / PROWLARR_SETTINGS_FILE)
    except FileNotFoundError:
        raise Refusal("prowlarr_settings_missing") from None
    except (Refusal, OSError, UnicodeDecodeError):
        raise Refusal("prowlarr_settings_unreadable") from None
    try:
        values = _FlatSettings().parse(raw)
    except expat.ExpatError:
        raise Refusal("prowlarr_settings_invalid") from None
    for name, expected in PROWLARR_SETTINGS.items():
        # Prowlarr ignores a setting written twice, so exactly one value counts.
        if [value.lower() for key, value in values if key == name] != [expected]:
            raise Refusal("prowlarr_settings_unsafe")


class ProwlarrCreator:
    """Create the acquisition Prowlarr stopped on the gateway namespace; never start it."""

    def __init__(
        self, root: Path, identity: str, *, run: Run = runtime.command
    ) -> None:
        self._root, self._identity, self._run = root.absolute(), identity, run
        self._name = runtime.PROJECT_PREFIX + identity + "-prowlarr"

    def arguments(self, gateway_id: str, image_id: str) -> list[str]:
        args = [
            "docker",
            "create",
            "--name",
            self._name,
            "--pull",
            "never",
            "--network",
            "container:" + gateway_id,
            "--user",
            "1000:1000",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--restart",
            "no",
            "--memory",
            str(PROWLARR_MEMORY),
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
        ]
        for key, value in (
            (runtime.OWNER_LABEL, self._identity),
            (runtime.PROJECT_LABEL, runtime.PROJECT_PREFIX + self._identity),
            ("com.docker.compose.service", "prowlarr"),
        ):
            args.extend(("--label", key + "=" + value))
        for key, value in PROWLARR_ENVIRONMENT.items():
            args.extend(("--env", key + "=" + value))
        for target, options in PROWLARR_TMPFS.items():
            args.extend(("--tmpfs", target + ":" + options))
        source = self._root / PROWLARR_CONFIG
        args.extend(
            (
                "--mount",
                f"type=bind,source={source},target=/config,bind-propagation=rprivate",
                image_id,
            )
        )
        return args

    def _readback(self, identifier: str, gateway_id: str, image_id: str) -> None:
        item = _inspect(self._run, identifier)
        config, host = item.get("Config"), item.get("HostConfig")
        if not isinstance(config, dict) or not isinstance(host, dict):
            raise Refusal("prowlarr_readback_invalid")
        labels = config.get("Labels") or {}
        environment = set(config.get("Env") or [])
        mounts = item.get("Mounts")
        expected_mount = {
            "Type": "bind",
            "Source": str(self._root / PROWLARR_CONFIG),
            "Destination": "/config",
            "RW": True,
        }
        if (
            item.get("Name") != "/" + self._name
            or item.get("Image") != image_id
            or _state(item).get("Running") is not False
            or config.get("User") != "1000:1000"
            or not isinstance(labels, dict)
            or labels.get(runtime.OWNER_LABEL) != self._identity
            or labels.get("com.docker.compose.service") != "prowlarr"
            or not {f"{k}={v}" for k, v in PROWLARR_ENVIRONMENT.items()} <= environment
            # Such a variable replaces the setting that `verify_prowlarr_settings` reads; `__` means `:`.
            or any(
                entry.upper().replace("__", ":").startswith("PROWLARR:")
                for entry in environment
            )
            or host.get("NetworkMode") != "container:" + gateway_id
            or host.get("ReadonlyRootfs") is not True
            or host.get("Privileged") is not False
            or set(host.get("CapDrop") or []) != {"ALL"}
            or host.get("CapAdd")
            or "no-new-privileges:true" not in (host.get("SecurityOpt") or [])
            or host.get("PortBindings")
            or host.get("PublishAllPorts") is not False
            or host.get("RestartPolicy") != {"Name": "no", "MaximumRetryCount": 0}
            or host.get("Memory") != PROWLARR_MEMORY
            or host.get("PidsLimit") != 128
            or host.get("Tmpfs") != PROWLARR_TMPFS
            or host.get("LogConfig") != LOG_CONFIG
            or not isinstance(mounts, list)
            or len(mounts) != 1
            or not isinstance(mounts[0], dict)
            or {key: mounts[0].get(key) for key in expected_mount} != expected_mount
        ):
            raise Refusal("prowlarr_profile_changed")

    def create(self, gateway_id: str, image_id: str) -> str:
        """Return the genuine created ID; never adopt an existing name or retry."""
        if (
            IDENTIFIER.fullmatch(gateway_id) is None
            or IMAGE_ID.fullmatch(image_id) is None
        ):
            raise Refusal("prowlarr_plan_invalid")
        config = self._root / PROWLARR_CONFIG
        info = config.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700
        ):
            raise Refusal("prowlarr_config_unsafe")
        occupied = self._run(
            [
                "docker",
                "ps",
                "--all",
                "--no-trunc",
                "--filter",
                "name=^/" + self._name + "$",
                "--format",
                "{{.ID}}",
            ]
        )
        if occupied != "":
            raise Refusal("prowlarr_name_occupied")
        raw = self._run(self.arguments(gateway_id, image_id)).strip()
        if IDENTIFIER.fullmatch(raw) is None:
            raise Refusal("prowlarr_creation_unconfirmed")
        self._readback(raw, gateway_id, image_id)
        return raw


@dataclass(frozen=True)
class InstallPlan:
    """Owner input for the first installation; images are verified out of band."""

    client_image_id: str
    qualification_digest: str
    prowlarr_image_id: str
    cgroup_parent: str
    cgroup_path: str


def _owned(identity: str, run: Run) -> dict[str, dict[str, object]]:
    containers = runtime.inspect_owned(identity, reader=run)
    prefix = runtime.PROJECT_PREFIX + identity + "-"
    return {
        str(item["Name"]).lstrip("/").removeprefix(prefix): item for item in containers
    }


def install(
    root: Path,
    identity: str,
    plan: InstallPlan,
    permit: Callable[[ClientCreationPlan], bool],
    *,
    run: Run = runtime.command,
    client_creator: Callable[
        [Path, Callable[[ClientCreationPlan], bool]], GuardedClientCreator
    ]
    | None = None,
) -> TrackedIds:
    """First installation only: gateway up, then client and Prowlarr created stopped."""
    if (root / RECORD).exists() or (root / RECORD).is_symlink():
        raise Refusal("tracked_installation_exists")
    if _owned(identity, run):
        raise Refusal("installation_not_empty")
    manifest = runtime.installation_manifest(root)
    if manifest["identity"] != identity:
        raise Refusal("container_ownership")
    creator = (client_creator or GuardedClientCreator)(root, permit)
    try:
        with runtime.locked(root):
            # The gateway reads these files once, when it starts (#613).
            runtime.verify_runtime_files(root, manifest)
            runtime.empty_persisted_queue(root)
            runtime.verify_network_plan(root, identity)
            runtime.qualify_session_images(
                root, identity, plan.client_image_id, plan.prowlarr_image_id
            )
            runtime.compose(
                root,
                identity,
                ["up", "--detach", "--wait", "--wait-timeout", "90", "gluetun"],
            )
            owned = _owned(identity, run)
            if set(owned) != {"gluetun"}:
                raise Refusal("installation_not_empty")
            gateway = str(owned["gluetun"]["Id"])
        receipt = creator.create(
            ClientCreationPlan(
                identity,
                str(manifest["storage_uuid"]),
                gateway,
                GuardedClientProfile(plan.client_image_id, plan.qualification_digest),
                plan.cgroup_parent,
                plan.cgroup_path,
            )
        )
        with runtime.locked(root):
            prowlarr = ProwlarrCreator(root, identity, run=run).create(
                gateway, plan.prowlarr_image_id
            )
            ids = TrackedIds(gateway, receipt.client_id, prowlarr)
            write_record(root, ids)
    except BaseException:
        _withdraw(root, identity)
        raise
    LOGGER.info("retrieval.tracked_installed")
    return ids


def _wait_healthy(
    run: Run,
    identifier: str,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> None:
    deadline = clock() + HEALTH_SECONDS
    while True:
        item = _inspect(run, identifier)
        health = _state(item).get("Health")
        if isinstance(health, dict) and health.get("Status") == "healthy":
            return
        if clock() >= deadline:
            raise Refusal("gateway_unhealthy")
        sleep(2)


def start(
    root: Path,
    identity: str,
    *,
    run: Run = runtime.command,
    proc: Path = Path("/proc"),
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Start the recorded gateway, then Prowlarr. Return their proven shared namespace."""
    if runtime.installation_manifest(root)["identity"] != identity:
        raise Refusal("container_ownership")
    ids = read_record(root)
    owned = _owned(identity, run)
    if set(owned) != set(ids.by_role()):
        raise Refusal("tracked_containers_changed")
    if owned["gluetun"].get("Id") != ids.gateway:
        raise Refusal("gateway_replaced_rebuild_required")
    if any(
        owned[role].get("Id") != ids.by_role()[role] for role in ("client", "prowlarr")
    ):
        raise Refusal("tracked_containers_changed")
    running = {role: _state(item)["Running"] is True for role, item in owned.items()}
    if not running["gluetun"] and (running["client"] or running["prowlarr"]):
        raise Refusal("dependent_running_without_gateway")
    try:
        verify_prowlarr_settings(root)
        if not running["gluetun"]:
            run(["docker", "start", ids.gateway])
        _wait_healthy(run, ids.gateway, clock, sleep)
        namespace = _qualified(
            run(gateway_namespace_command(ids.gateway)).removesuffix("\n")
        )
        if not running["prowlarr"]:
            run(["docker", "start", ids.prowlarr])
        for role in ("prowlarr", "client"):
            item = _inspect(run, ids.by_role()[role])
            host = item.get("HostConfig")
            if not isinstance(host, dict) or host.get("NetworkMode") != (
                "container:" + ids.gateway
            ):
                raise Refusal("gateway_replaced_rebuild_required")
            if role == "client" and _state(item)["Running"] is not True:
                continue
            if _namespace(proc, item) != namespace:
                raise Refusal("gateway_replaced_rebuild_required")
    except BaseException:
        _withdraw(root, identity)
        raise
    LOGGER.info("retrieval.tracked_started")
    return namespace


def stop(root: Path, identity: str) -> None:
    """Stop Prowlarr, the client, then the gateway, by proven exact IDs."""
    runtime.stop(root, identity)


def main(argv: list[str] | None = None) -> int:
    """Emergency stop only. Installing and starting belong to `retrieval_session.py`."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("stop",))
    parser.add_argument("--storage", required=True, type=Path)
    args = parser.parse_args(argv)
    root = args.storage / "retrieval"
    try:
        identity = str(runtime.installation_manifest(root)["identity"])
        with runtime.locked(root):
            stop(root, identity)
    except Refusal as error:
        LOGGER.error("retrieval.refused reason=%s", error)
        return 1
    except (OSError, ValueError, KeyError, TypeError):
        LOGGER.error("retrieval.refused reason=invalid_state_or_io")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
