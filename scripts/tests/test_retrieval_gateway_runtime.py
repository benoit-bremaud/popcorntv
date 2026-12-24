"""Read a real root gateway and a real uid 1000 client, both offline and disposable (#583)."""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
import retrieval_view as view
from retrieval_config import Refusal
from retrieval_view import gateway_namespace_command, process_membership, process_start

COMPOSE_FILE = (
    Path(view.__file__).parents[1] / "deploy" / "local-retrieval" / "compose.json"
)
# The exact image that a start uses: a rebuild can move the tag to another one.
GATEWAY_IMAGE = json.loads(COMPOSE_FILE.read_text())["services"]["gluetun"]["image"]
CLIENT_IMAGE = "popcorntv-retrieval-client:5.3.0-guard.9"
HELPER = Path(view.__file__).with_name("retrieval-network-read.sh")
TOOLS = ("wg", "iptables", "ip6tables", "iptables-save", "ip6tables-save", "ip")


def docker(*args: str) -> str:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, check=True, timeout=30
    ).stdout


class Pair:
    """A gateway without any network, and a client that joined its namespace."""

    def __init__(self, base: Path) -> None:
        self.name = "pctv-gateway-" + uuid.uuid4().hex
        # The offline gateway has no tunnel: only its network tools are replaced.
        self.tools = base / "tools"
        self.tools.mkdir()
        for name in TOOLS:
            (self.tools / name).write_text("#!/bin/sh\necho none\n")
            (self.tools / name).chmod(0o555)

    def run(self, role: str, image: str, *options: str) -> str:
        return docker(
            *("run", "--detach", "--pull", "never", "--name", f"{self.name}-{role}"),
            *("--entrypoint", "/bin/sleep", *options, image, "120"),
        ).strip()

    def start(self) -> None:
        mount = f"type=bind,source={self.tools},target=/tools,readonly"
        self.gateway = self.run(
            *("gateway", GATEWAY_IMAGE, "--network", "none", "--mount", mount),
            *("--read-only", "--cap-drop", "ALL", "--cap-add", "NET_ADMIN"),
            *("--cap-add", "DAC_OVERRIDE"),
            *("--security-opt", "no-new-privileges:true"),
        )
        self.client = self.run(
            *("client", CLIENT_IMAGE, "--network", "container:" + self.gateway),
            *("--user", "1000:1000", "--read-only", "--cap-drop", "ALL"),
            *("--security-opt", "no-new-privileges:true"),
        )

    def base(self, identifier: str) -> tuple[Path, int]:
        [item] = json.loads(docker("inspect", identifier))
        pid = item["State"]["Pid"]
        return Path("/proc") / str(pid), pid


@pytest.fixture
def pair(tmp_path: Path) -> Iterator[Pair]:
    value = Pair(tmp_path)
    try:
        value.start()
        yield value
    finally:
        for role in ("client", "gateway"):
            subprocess.run(
                ["docker", "rm", "--force", f"{value.name}-{role}"],
                check=False,
                capture_output=True,
                timeout=30,
            )


def test_an_unprivileged_engine_measures_the_root_gateway(pair: Pair) -> None:
    assert os.getuid() == 1000
    gateway, gateway_pid = pair.base(pair.gateway)
    client, client_pid = pair.base(pair.client)
    # The defect of #583: Linux hides this link of a root process.
    with pytest.raises(PermissionError):
        (gateway / "ns/net").readlink()
    namespace = docker(*gateway_namespace_command(pair.gateway)[1:]).strip()
    ticks, _mount = process_membership(client, client_pid, pair.client, namespace)
    assert ticks > 0
    started = process_start(gateway, gateway_pid, pair.gateway)
    assert started > 0
    assert (gateway / "mountinfo").read_text()

    # The shipped network helper reports the same namespace from inside the gateway.
    environment = ("/usr/bin/env", "-i", "PATH=/tools:/usr/bin:/bin", "LC_ALL=C")
    raw = docker(
        "exec", pair.gateway, *environment, "/bin/sh", "-c", HELPER.read_text()
    )
    frames = raw.split("\0")
    assert len(frames) == 17
    assert frames[15].strip() == namespace

    with pytest.raises(Refusal, match="^view_namespace_changed$"):
        process_membership(client, client_pid, pair.client, "net:[1]")
    with pytest.raises(Refusal, match="^view_process_membership$"):
        process_start(gateway, gateway_pid, pair.client)

    # A restart gives a new process and a new namespace, so an earlier proof cannot match.
    docker("restart", "--time", "0", pair.gateway)
    after, after_pid = pair.base(pair.gateway)
    assert (after_pid, process_start(after, after_pid, pair.gateway)) != (
        gateway_pid,
        started,
    )
    assert docker(*gateway_namespace_command(pair.gateway)[1:]).strip() != namespace
