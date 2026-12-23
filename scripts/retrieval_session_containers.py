"""Stop and remove only the tracked containers of a withdrawn retrieval session."""

from __future__ import annotations

import grp
import os
import pwd
import re
import subprocess
from typing import Literal

import local_retrieval as runtime
from retrieval_config import Refusal
from retrieval_tracked import IDENTIFIER

State = Literal["stopped", "running", "absent"]


def docker_group() -> int:
    """Prove that root is running, and that the operator already belongs to this group."""
    try:
        account = pwd.getpwuid(1000)
        group = grp.getgrnam("docker").gr_gid
        members = os.getgrouplist(account.pw_name, 1000)
    except (KeyError, OSError):
        raise Refusal("session_docker_unavailable") from None
    if (
        os.geteuid() != 0
        or account.pw_gid != 1000
        or group == 0
        or group not in members
    ):
        raise Refusal("session_operator_unavailable")
    return group


def _docker(arguments: list[str]) -> str:
    """Use only the local daemon and the existing operator's Docker membership."""
    if arguments[0] != "docker":
        raise Refusal("session_operator_unavailable")
    group = docker_group()
    try:
        result = subprocess.run(
            [
                "/usr/bin/docker",
                "--host",
                "unix:///var/run/docker.sock",
                *arguments[1:],
            ],
            user=1000,
            group=1000,
            extra_groups=[group],
            env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"},
            cwd="/",
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=False,
        )
        if result.returncode:
            raise Refusal("session_docker_unconfirmed")
        return result.stdout.decode("utf-8")
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        raise Refusal("session_docker_unavailable") from None


def project_running(project: str) -> bool:
    """Report any running, paused or restarting container of one Compose project."""
    label = "label=com.docker.compose.project=" + project
    return _docker(["docker", "ps", "--quiet", "--filter", label]) != ""


def installation_inventory(identity: str) -> dict[str, str]:
    """List the exact IDs for owner confirmation without taking any action."""
    if not re.fullmatch(r"[0-9a-f]{16}", identity):
        raise Refusal("session_installation_invalid")
    prefix = runtime.PROJECT_PREFIX + identity + "-"
    return {
        str(item["Name"]).lstrip("/").removeprefix(prefix): str(item["Id"])
        for item in runtime.inspect_owned(identity, reader=_docker)
    }


class SessionContainers:
    """Revalidate ownership, role and immutable ID before every Docker mutation."""

    def __init__(self, identity: str, ids: dict[str, str]) -> None:
        if not re.fullmatch(r"[0-9a-f]{16}", identity):
            raise Refusal("session_installation_invalid")
        if (
            not ids
            or not ids.keys() <= set(runtime.STOP_ORDER)
            or any(
                not isinstance(value, str) or not IDENTIFIER.fullmatch(value)
                for value in ids.values()
            )
            or len(set(ids.values())) != len(ids)
        ):
            raise Refusal("session_container_invalid")
        self._identity = identity
        self._names = {
            runtime.PROJECT_PREFIX + identity + "-" + role: identifier
            for role, identifier in ids.items()
        }

    @property
    def identity(self) -> str:
        return self._identity

    def inspect(self, identifier: str) -> State:
        if identifier not in self._names.values():
            raise Refusal("session_container_untracked")
        found = None
        for item in runtime.inspect_owned(self._identity, reader=_docker):
            name = str(item["Name"]).lstrip("/")
            if item["Id"] != self._names.get(name):
                raise Refusal("session_container_replaced")
            if item["Id"] == identifier:
                found = item["State"]
        if found is None:
            # Missing labels or a renamed container must never count as removal.
            output = _docker(
                [
                    "docker",
                    "ps",
                    "-a",
                    "--no-trunc",
                    "--filter",
                    "id=" + identifier,
                    "--format",
                    "{{.ID}}",
                ]
            )
            if output != "":
                raise Refusal("session_absence_unconfirmed")
            return "absent"
        if (
            isinstance(found, dict)
            and found.get("Restarting") is False
            and found.get("Dead") is False
            and found.get("Paused") is False
            and type(found.get("Pid")) is int
        ):
            if (
                found.get("Running") is True
                and found.get("Status") == "running"
                and found["Pid"] > 0
            ):
                return "running"
            if (
                found.get("Running") is False
                and found.get("Status") in ("created", "exited")
                and found["Pid"] == 0
            ):
                return "stopped"
        raise Refusal("session_container_state_unknown")

    def stop(self, identifier: str) -> None:
        if self.inspect(identifier) == "running":
            _docker(["docker", "stop", "--time", "20", identifier])
            if self.inspect(identifier) != "stopped":
                raise Refusal("session_stop_unconfirmed")

    def remove(self, identifier: str) -> None:
        if self.inspect(identifier) != "stopped":
            raise Refusal("session_removal_requires_stop")
        _docker(["docker", "rm", identifier])
