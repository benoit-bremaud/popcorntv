"""Ask the administration service of the real gateway image, offline and disposable (#613)."""

from __future__ import annotations

import base64
import json
import secrets
import subprocess
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import local_retrieval as runtime
import pytest
from retrieval_config import wireguard_text, write_private

# The gateway needs a default route to start its services: a dummy interface gives one that
# leads nowhere, because the container has no network at all.
START = """\
#!/bin/sh
ip link add dummy0 type dummy
ip addr add 10.9.9.2/24 dev dummy0
ip link set dummy0 up
ip route add default via 10.9.9.1
# A killed test leaves nothing behind: the container ends and removes itself.
exec timeout 120 /gluetun-entrypoint
"""
ASK = """\
#!/bin/sh
printf '%s %s HTTP/1.1\\r\\nHost: 127.0.0.1\\r\\nConnection: close\\r\\nContent-Length: %s\\r\\n\\r\\n%s' \\
  "$1" "$2" "${#3}" "$3" | nc -w 3 127.0.0.1 8000 | head -1 | cut -d ' ' -f 2
"""
VERSION = ("GET", "/v1/version", "")
CLOSED = (
    ("GET", "/v1/vpn/status", ""),
    ("PUT", "/v1/vpn/status", '{"status":"stopped"}'),
    ("GET", "/v1/vpn/settings", ""),
    ("GET", "/v1/dns/status", ""),
    ("PUT", "/v1/dns/status", '{"status":"stopped"}'),
    ("GET", "/v1/updater/status", ""),
    ("PUT", "/v1/updater/status", '{"status":"running"}'),
    ("GET", "/v1/openvpn/status", ""),
    ("GET", "/v1/publicip/ip", ""),
    ("GET", "/v1/portforward", ""),
    ("GET", "/openvpn/actions/restart", ""),
)
Ask = Callable[[tuple[str, str, str]], str]


def docker(*args: str, check: bool = True) -> str:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, check=check, timeout=30
    ).stdout.strip()


@pytest.fixture
def gateway(tmp_path: Path) -> Iterator[Callable[[bool], Ask]]:
    """Start the gateway of the Compose model, with or without its role file."""
    names: list[str] = []
    root = tmp_path / "retrieval"
    root.mkdir(mode=0o700)
    write_private(root / "installation.json", json.dumps({"subnet": "172.30.200.0/24"}))
    key = base64.b64encode(secrets.token_bytes(32)).decode()
    tunnel = (
        f"[Interface]\nPrivateKey={key}\nAddress=10.64.0.2/32\n"
        f"[Peer]\nPublicKey={key}\nAllowedIPs=0.0.0.0/0\nEndpoint=9.9.9.9:51820\n"
    )
    write_private(root / "wg0.conf", wireguard_text(tunnel))
    write_private(root / runtime.GATEWAY_ROLES_FILE, runtime.GATEWAY_ROLES)
    write_private(root / "resolv.conf", "nameserver 127.0.0.1\n")
    for name, script in (("start.sh", START), ("ask.sh", ASK)):
        (tmp_path / name).write_text(script)
        (tmp_path / name).chmod(0o555)
    model = json.loads(json.dumps(runtime.compose_model(root, "a" * 16)))
    service = model["services"]["gluetun"]

    def start(with_roles: bool) -> Ask:
        name = "pctv-gateway-roles-" + uuid.uuid4().hex
        names.append(name)
        args = ["run", "--detach", "--rm", "--pull", "never", "--name", name]
        args += ["--network", "none", "--read-only", "--cap-drop", "ALL"]
        args += ["--security-opt", "no-new-privileges:true"]
        args += ["--memory", service["mem_limit"]]
        for capability in service["cap_add"]:
            args += ["--cap-add", capability]
        for option in service["tmpfs"]:
            args += ["--tmpfs", option]
        for variable, value in service["environment"].items():
            args += ["--env", f"{variable}={value}"]
        for mount in service["volumes"]:
            if mount["target"] == "/gluetun/auth/config.toml" and not with_roles:
                continue
            value = f"type=bind,source={mount['source']},target={mount['target']}"
            args += ["--mount", value + (",readonly" if mount["read_only"] else "")]
        for script in ("start.sh", "ask.sh"):
            source = f"type=bind,source={tmp_path / script},target=/{script},readonly"
            args += ["--mount", source]
        docker(*args, "--entrypoint", "/start.sh", service["image"])

        def ask(request: tuple[str, str, str]) -> str:
            return docker("exec", name, "/ask.sh", *request, check=False)

        until = time.monotonic() + 20
        while ask(VERSION) != "200":
            assert time.monotonic() < until, "the gateway never answered"
            time.sleep(0.2)
        return ask

    try:
        yield start
    finally:
        for name in names:
            docker("rm", "--force", name, check=False)


def test_the_role_file_leaves_only_the_version_route(
    gateway: Callable[[bool], Ask],
) -> None:
    ask = gateway(True)
    assert {request[:2]: ask(request) for request in CLOSED} == {
        request[:2]: "401" for request in CLOSED
    }
    assert ask(VERSION) == "200"


def test_the_image_alone_lets_a_neighbour_act_on_the_tunnel(
    gateway: Callable[[bool], Ask],
) -> None:
    """Keep the proof honest: the day the image closes these routes itself, this fails."""
    ask = gateway(False)
    assert ask(("PUT", "/v1/vpn/status", '{"status":"running"}')) == "200"
