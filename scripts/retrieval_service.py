"""Build the exact external lifetime unit package offline; never install or activate a service."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import TypedDict

from retrieval_lifetime import LifetimeRefusal, generation_path

HELPER_PATH = "usr/local/libexec/popcorntv/retrieval-lifetime.py"
PYTHON_PATH = "/usr/bin/python3"
ENTRYPOINT_PATH = "/opt/popcorntv/retrieval_native_main.py"


class ServiceFile(TypedDict):
    path: str
    mode: str
    sha256: str
    content: str


class LifetimeServicePackage(TypedDict):
    kind: str
    generation: str
    native_unit: str
    writer_parent: str
    writer_path: str
    files: list[ServiceFile]
    package_digest: str
    runtime_authorized: bool
    requires: list[str]


def _artifact(path: str, content: str) -> ServiceFile:
    return {
        "path": path,
        "mode": "0444",
        "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        "content": content,
    }


def build_lifetime_service_package(generation: str) -> LifetimeServicePackage:
    """Return reviewable exact bytes/identities; the caller receives no executable authority.

    The base unit runs the fixed native entrypoint as 1000:1000; the drop-in adds the root
    lifetime roles. Publication/provisioning must independently protect all destination
    ancestors and refuse overwrites. Only a canonical generation is caller-controlled; no
    paths or commands are.
    """
    writer_path = generation_path(generation)
    writer_parent = writer_path.rsplit("/", 1)[1]
    native_unit = f"retrieval-native-{generation}.service"
    if max(len(writer_parent), len(native_unit)) > 64:
        raise LifetimeRefusal("lifetime_unit_name_invalid")
    helper_file = Path(__file__).with_name("retrieval_lifetime.py")
    with helper_file.open("rb") as stream:
        helper = stream.read(64 * 1024 + 1)
    if not helper or len(helper) > 64 * 1024:
        raise LifetimeRefusal("lifetime_helper_unavailable")
    helper_text = helper.decode("utf-8")
    role = f"+{PYTHON_PATH} -I /{HELPER_PATH}"
    drop_in = (
        "[Service]\n"
        "User=1000\nGroup=1000\nSlice=system.slice\nRestart=no\n"
        "KillMode=control-group\nTimeoutStopSec=60s\n"
        "ExecStartPre=\n"
        f"ExecStartPre={role} --consume-admission {generation}\n"
        "ExecStopPost=\n"
        f"ExecStopPost={role} --withdraw {generation}\n"
    )
    base_unit = (
        "[Unit]\nDescription=PopCornTV native retrieval engine\n"
        "Requires=docker.service\nAfter=docker.service\n"
        "[Service]\nType=simple\nUser=1000\nGroup=1000\n"
        f"ExecStart={PYTHON_PATH} -I {ENTRYPOINT_PATH} --generation {generation}\n"
        "RuntimeDirectory=popcorntv-retrieval\nRuntimeDirectoryMode=0700\n"
        "KillMode=control-group\nRestart=no\n"
    )
    writer_slice = (
        "[Unit]\nDescription=PopCornTV generation writer boundary\n"
        f"BindsTo={native_unit}\nAfter={native_unit}\n"
    )
    files = [
        _artifact(HELPER_PATH, helper_text),
        _artifact(f"etc/systemd/system/{native_unit}.d/10-lifetime.conf", drop_in),
        _artifact(f"etc/systemd/system/{writer_parent}", writer_slice),
        _artifact(f"etc/systemd/system/{native_unit}", base_unit),
    ]
    result: LifetimeServicePackage = {
        "kind": "popcorntv-lifetime-service-package-v1",
        "generation": generation,
        "native_unit": native_unit,
        "writer_parent": writer_parent,
        "writer_path": writer_path,
        "files": files,
        "package_digest": "",
        "runtime_authorized": False,
        "requires": [
            "root-owned immutable native entrypoint and its modules under /opt/popcorntv",
            "root-owned immutable Python interpreter, helper and unit installation",
            "root-owned exact boot/parent record and explicit single-use native permit",
            "target systemd/daemon/scope/late-command qualification",
            "actual production enforcement, physical, source and rate readers",
        ],
    }
    # The digest binds semantics, paths, modes and bytes, not just individual file contents.
    encoded = json.dumps(result, sort_keys=True, separators=(",", ":")).encode("utf-8")
    result["package_digest"] = hashlib.sha256(encoded).hexdigest()
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generation")
    args = parser.parse_args()
    try:
        result: object = (
            build_lifetime_service_package(args.generation)
            if args.generation is not None
            else {"operation": "plan", "runtime_authorized": False}
        )
        print(json.dumps(result, sort_keys=True))
        return 0
    except (LifetimeRefusal, OSError, UnicodeError) as error:
        reason = (
            str(error)
            if isinstance(error, LifetimeRefusal)
            else "lifetime_helper_unavailable"
        )
        print(json.dumps({"refused": reason}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
