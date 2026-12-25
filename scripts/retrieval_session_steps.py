"""Run one fixed step of a retrieval session as uid 1000 (#564, S10).

`python3 -I -B retrieval_session_steps.py <step>`, started only by the root session command. The
request and the answer are one JSON object on stdin and stdout. A refusal carries only its code.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__":
    # `-I` drops the script directory: add only this root-owned package directory.
    sys.path.insert(0, str(Path(__file__).absolute().parent))

import json
from collections.abc import Callable

import local_retrieval as runtime
import retrieval_session_files as files
import retrieval_session_film as films
import retrieval_tracked as tracked
from retrieval_config import Refusal
from retrieval_lifetime import LifetimeRefusal

REQUEST_LIMIT = 64 * 1024
Request = dict[str, object]


def _text(request: Request, name: str) -> str:
    value = request[name]
    if not isinstance(value, str):
        raise TypeError
    return value


def _root(request: Request) -> Path:
    return Path(_text(request, "storage")) / "retrieval"


def _answer(record: bytes | None) -> str | None:
    return None if record is None else record.decode("ascii")


def closable(request: Request) -> Request:
    root = _root(request)
    record = files.tracked_record(root, _text(request, "generation"))
    film = films.held_film(root)
    return {
        "identity": runtime.installation_manifest(root)["identity"],
        "record": _answer(record),
        "film": film and {"generation": film.generation, "bytes": film.size},
    }


def _storage_id(root: Path, identity: str) -> str:
    manifest = runtime.installation_manifest(root)
    if manifest["identity"] != identity:
        raise Refusal("session_installation_mismatch")
    return str(manifest["storage_uuid"])


def _mounted_storage_id(root: Path, identity: str) -> str:
    """Also prove the mount, its free space and its distance from the media library."""
    expected = _storage_id(root, identity)
    if runtime.storage(root.parent).uuid != expected:
        raise Refusal("installation_filesystem_changed")
    return expected


def _require_nothing_installed(root: Path, identity: str) -> None:
    if (root / tracked.RECORD).exists() or (root / tracked.RECORD).is_symlink():
        raise Refusal("session_not_archived")
    if runtime.inspect_owned(identity):
        raise Refusal("installation_not_empty")


def preflight(request: Request) -> Request:
    """Check all that can be known before the session is spent. Nothing is changed."""
    root = _root(request)
    identity = str(runtime.installation_manifest(root)["identity"])
    _require_nothing_installed(root, identity)
    files.closable_record(root, _text(request, "generation"))
    info = ["docker", "info", "--format", "{{.CgroupDriver}} {{.CgroupVersion}}"]
    if runtime.command(info).strip() != "systemd 2":
        raise Refusal("session_cgroup_unsupported")
    storage_id = _mounted_storage_id(root, identity)
    runtime.verify_gateway_roles(root)
    tracked.verify_prowlarr_settings(root)
    runtime.verify_network_plan(root, identity)
    runtime.qualify_session_images(
        root,
        identity,
        _text(request, "clientImageId"),
        _text(request, "prowlarrImageId"),
    )
    return {"identity": identity, "storageId": storage_id}


def prepare(request: Request) -> Request:
    root, identity = _root(request), _text(request, "identity")
    rate = request["maximumRate"]
    if type(rate) is not int:
        raise TypeError

    def qualified() -> bool:
        """Under the installation lock: same storage, right mount, still nothing installed."""
        if _mounted_storage_id(root, identity) != _text(request, "storageId"):
            raise Refusal("session_installation_mismatch")
        _require_nothing_installed(root, identity)
        return True

    files.prepare(root, rate, qualified)
    return {}


def install(request: Request) -> Request:
    root, identity = _root(request), _text(request, "identity")
    parent, path = _text(request, "cgroupParent"), _text(request, "cgroupPath")
    tracked.install(
        root,
        identity,
        tracked.InstallPlan(
            _text(request, "clientImageId"),
            _text(request, "qualificationDigest"),
            _text(request, "prowlarrImageId"),
            parent,
            path,
        ),
        lambda plan: plan.installation_id == identity,
    )
    record = files.tracked_record(root, _text(request, "generation"))
    if record is None:
        raise Refusal("session_tracking_missing")
    return {"record": _answer(record)}


def start(request: Request) -> Request:
    root = _root(request)
    with runtime.locked(root):
        return {"namespaceId": tracked.start(root, _text(request, "identity"))}


def layout(request: Request) -> Request:
    runtime.check_layout(_root(request).parent)
    return {}


def remove_film(request: Request) -> Request:
    return {
        "availableBytes": films.remove_film(
            _root(request), _text(request, "generation"), _text(request, "film")
        )
    }


def archive(request: Request) -> Request:
    record, partial = request["record"], request["partial"]
    if not (record is None or isinstance(record, str)) or type(partial) is not bool:
        raise ValueError
    saved = files.archive(
        _root(request),
        _text(request, "generation"),
        None if record is None else record.encode("ascii"),
        partial=partial,
    )
    return {"record": _answer(saved)}


STEPS: dict[str, Callable[[Request], Request]] = {
    "preflight": preflight,
    "prepare": prepare,
    "install": install,
    "start": start,
    "layout": layout,
    "closable": closable,
    "remove_film": remove_film,
    "archive": archive,
}


def main(argv: list[str]) -> int:
    try:
        if len(argv) != 1 or argv[0] not in STEPS:
            raise Refusal("session_step_invalid")
        raw = sys.stdin.buffer.read(REQUEST_LIMIT + 1)
        request = json.loads(raw) if len(raw) <= REQUEST_LIMIT else None
        if not isinstance(request, dict):
            raise Refusal("session_step_invalid")
        answer = STEPS[argv[0]](request)
    except (Refusal, LifetimeRefusal) as error:
        print(json.dumps({"refused": str(error)}))
        return 1
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        print(json.dumps({"refused": "session_step_failed"}))
        return 1
    print(json.dumps(answer))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
