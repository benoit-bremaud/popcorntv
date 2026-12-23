"""Start or close one retrieval session on the Pi (owner-run as root; #564, S1-S7, S10-S14).

`python3 -I -B /opt/popcorntv/scripts/retrieval_session.py plan`
`... start --generation <hex> --storage <path> --media-root <path or none>`
`... close --generation <hex> --storage <path>`

Root holds the session lock, the systemd units, the mounts and the durable markers. Every file of
the storage is read and moved by a separate uid 1000 process. A start that fails after its issued
marker spends the session: only `close` may follow. An interrupted close is finished by running
the same command again. This version refuses a session that holds a film, and deletes
nothing but the exact containers of the session.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__":
    # `-I` drops the script directory: add only this root-owned package directory.
    sys.path.insert(0, str(Path(__file__).absolute().parent))

import argparse
import json
import os
import pwd
import re
import subprocess
from uuid import uuid4

import retrieval_lifetime as lifetime
from retrieval_config import Refusal
from retrieval_session_config import (
    OPERATOR_FILES,
    SERVER_FILE,
    SessionTemplate,
    load_template,
    publish,
)
from retrieval_session_containers import (
    docker_group,
    installation_inventory,
    project_running,
)
from retrieval_session_engine import require_loaded, start_engine, withdraw_engine
from retrieval_session_layout import apply_installation_layout, apply_runtime_layout
from retrieval_session_store import (
    SessionStore,
    close_tracked_session,
    create_store,
    session_lock,
)

_ROOT = Path("/")
STAGING_PROJECT = "popcorntv-pi-staging"
STEPS = Path(__file__).with_name("retrieval_session_steps.py")
_ANSWER_LIMIT = 64 * 1024
# Both codes mean that the owner must name the exact containers.
_CONFIRM = ("session_confirmation_required", "session_confirmation_mismatch")


def _step(
    name: str,
    request: dict[str, object],
    *,
    media_root: str = "",
    seconds: int = 60,
) -> dict[str, object]:
    """Run one fixed step as uid 1000. Its answer is data, never a path or a command."""
    group = docker_group()
    try:
        # The image scan keeps its database and reports in the operator's own cache.
        home = pwd.getpwuid(1000).pw_dir
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": home,
            "LC_ALL": "C",
            "MEDIA_ROOT": media_root,
            "TRIVY_OUT": home + "/.cache/popcorntv-trivy",
        }
        result = subprocess.run(
            ["/usr/bin/python3", "-I", "-B", str(STEPS), name],
            user=1000,
            group=1000,
            extra_groups=[group],
            env=env,
            cwd="/",
            input=json.dumps(request).encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=seconds,
            check=False,
        )
    except (KeyError, OSError, subprocess.SubprocessError):
        raise Refusal("session_step_unconfirmed") from None
    return _step_answer(result.returncode, result.stdout)


def _step_answer(code: int, raw: bytes) -> dict[str, object]:
    try:
        answer = json.loads(raw) if len(raw) <= _ANSWER_LIMIT else None
    except (ValueError, RecursionError):
        answer = None
    if not isinstance(answer, dict):
        raise Refusal("session_step_unconfirmed")
    if code == 0 and "refused" not in answer:
        return answer
    reason = answer.get("refused")
    if isinstance(reason, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", reason):
        raise Refusal(reason)
    raise Refusal("session_step_unconfirmed")


def _record(answer: dict[str, object]) -> bytes | None:
    value = answer.get("record", 0)
    if value is None:
        return None
    if not isinstance(value, str) or not value.isascii():
        raise Refusal("session_step_unconfirmed")
    return value.encode("ascii")


def _retire_server_file(generation: str, client: str) -> None:
    """Move the server configuration of this session's client away, and leave any other."""
    try:
        with (
            lifetime._directory(_ROOT, "etc/popcorntv") as parent,
            lifetime._directory(_ROOT, OPERATOR_FILES) as closed,
        ):
            if not lifetime._exists(parent, SERVER_FILE):
                return
            value = json.loads(lifetime._read(parent, SERVER_FILE))
            named = value.get("client") if isinstance(value, dict) else None
            if not isinstance(named, dict) or named.get("clientId") != client:
                return
            target = generation + ".server-closed.json"
            if lifetime._exists(closed, target):
                raise Refusal("session_server_file_conflict")
            os.rename(SERVER_FILE, target, src_dir_fd=parent, dst_dir_fd=closed)
            os.fsync(closed)
            os.fsync(parent)
    except (OSError, ValueError, RecursionError, lifetime.LifetimeRefusal):
        raise Refusal("session_server_file_unconfirmed") from None


class _Close:
    """The three callbacks of one close, bound to one storage and generation."""

    def __init__(self, generation: str, storage: Path) -> None:
        self._storage = storage
        self._request: dict[str, object] = {
            "generation": generation,
            "storage": str(storage),
        }
        self._tracked = False

    def read(self) -> tuple[str, bytes | None]:
        answer = _step("closable", self._request)
        identity = answer.get("identity")
        if not isinstance(identity, str):
            raise Refusal("session_step_unconfirmed")
        return identity, _record(answer)

    def stopped_server_record(self, _generation: str) -> bytes | None:
        if project_running(STAGING_PROJECT):
            raise Refusal("session_server_running")
        record = self.read()[1]
        self._tracked = record is not None
        return record

    def archive(self, generation: str, record: bytes | None) -> bytes:
        apply_installation_layout(self._storage)
        saved = _record(
            _step(
                "archive",
                {
                    **self._request,
                    "record": None if record is None else record.decode("ascii"),
                    "partial": record is not None and not self._tracked,
                },
            )
        )
        if record is not None and self._tracked:
            _retire_server_file(generation, json.loads(record)["client"])
        return saved or b""


def _close_empty(generation: str, identity: str, close: _Close) -> None:
    def inventory(_generation: str) -> tuple[str, ...]:
        return tuple(installation_inventory(identity).values())

    with session_lock(generation, closing=True) as session:
        session.require_installation(identity)
        if close.stopped_server_record(generation) is not None:
            raise Refusal("session_tracking_present")
        if inventory(generation):
            raise Refusal("session_confirmation_required")
        # Refuse a lost record before anything moves.
        session.require_empty(inventory)
        if withdraw_engine(generation) is not True:
            raise Refusal("session_engine_unconfirmed")
        close.archive(generation, None)
        session.finish_empty_close(inventory)


def close_session(
    generation: str, storage: Path, confirmed: dict[str, str] | None
) -> dict[str, object]:
    """Close once, or say exactly what the owner must confirm. Safe to run again."""
    identity = ""
    try:
        close = _Close(generation, storage)
        # The choice made here is proven again under the session lock.
        identity, record = close.read()
        if record is None and confirmed is None:
            _close_empty(generation, identity, close)
        else:
            close_tracked_session(
                generation,
                identity,
                stopped_server_record=close.stopped_server_record,
                withdraw_engine=withdraw_engine,
                archive_empty_session=close.archive,
                confirmed_partial=confirmed,
            )
    except Refusal as error:
        refused: dict[str, object] = {"refused": str(error)}
        if str(error) in _CONFIRM:
            refused["containers"] = installation_inventory(identity)
        return refused
    return {"generation": generation, "closed": True}


class _Start:
    """One start. Everything before `issue` changes nothing."""

    def __init__(self, generation: str, storage: Path, media_root: str) -> None:
        self._generation, self._storage = generation, storage
        self._media_root = media_root
        self._request: dict[str, object] = {
            "generation": generation,
            "storage": str(storage),
        }

    def _run(self, name: str, seconds: int) -> dict[str, object]:
        return _step(name, self._request, media_root=self._media_root, seconds=seconds)

    def preflight(self) -> SessionTemplate:
        if project_running(STAGING_PROJECT):
            raise Refusal("session_server_running")
        template = load_template(self._generation)
        found = self._run("preflight", 600)
        for name in ("identity", "storageId"):
            if not isinstance(found.get(name), str):
                raise Refusal("session_step_unconfirmed")
            self._request[name] = found[name]
        template.require(self._storage, str(found["identity"]), str(found["storageId"]))
        require_loaded(self._generation)
        path = lifetime.generation_path(self._generation)
        self._request.update(
            maximumRate=template.maximum_rate,
            clientImageId=template.client_image,
            qualificationDigest=template.qualification,
            prowlarrImageId=template.prowlarr_image,
            cgroupPath=path,
            cgroupParent=path.rsplit("/", 1)[1],
        )
        return template

    def run(self, session: SessionStore) -> None:
        template = self.preflight()
        identity = str(self._request["identity"])
        session.issue(identity)
        apply_installation_layout(self._storage)
        self._run("prepare", 60)
        session.installing()
        raw = _record(self._run("install", 1200))
        if raw is None:
            raise Refusal("session_tracking_missing")
        session.installed(raw)
        namespace = self._run("start", 300).get("namespaceId")
        ids = json.loads(raw)
        publish(template, ids["client"], ids["gateway"], namespace)
        apply_runtime_layout(self._storage)
        self._run("layout", 60)
        boot = (_ROOT / "proc/sys/kernel/random/boot_id").read_text("ascii").strip()
        start_engine(
            lifetime.EnginePermit(
                self._generation,
                identity,
                str(self._request["storageId"]),
                ids["client"],
                boot,
            )
        )


def start_session(generation: str, storage: Path, media_root: str) -> dict[str, object]:
    """Start once. A refusal says whether the session is spent and must be closed."""
    spent = False
    try:
        with session_lock(generation, closing=False) as session:
            try:
                _Start(generation, storage, media_root).run(session)
            finally:
                spent = session.issued
    except (Refusal, lifetime.LifetimeRefusal) as error:
        return {"refused": str(error), "close_required": spent}
    except (OSError, ValueError, KeyError, TypeError):
        return {"refused": "session_start_failed", "close_required": spent}
    return {"generation": generation, "started": True}


def plan() -> dict[str, object]:
    """Name a new generation, and create the durable store the first time."""
    create_store()
    return {
        "generation": uuid4().hex,
        "next": "install the units, write the owner records, then start",
    }


def _confirmed(values: list[str] | None) -> dict[str, str] | None:
    if values is None:
        return None
    pairs = [value.partition("=") for value in values]
    result = {role: identifier for role, _separator, identifier in pairs}
    if len(result) != len(values) or not all(result.values()):
        raise Refusal("session_arguments_invalid")
    return result


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("operation", choices=("plan", "start", "close"))
    parser.add_argument("--generation", default="")
    parser.add_argument("--storage", type=Path)
    parser.add_argument("--media-root", default="")
    parser.add_argument(
        "--confirm-container", action="append", metavar="ROLE=ID", dest="confirmed"
    )
    args = parser.parse_args(argv)
    try:
        confirmed = _confirmed(args.confirmed)
        if args.operation == "plan":
            result = plan()
        elif (
            re.fullmatch(r"[0-9a-f]{32}", args.generation) is None
            or args.storage is None
            or (args.operation == "start" and confirmed is not None)
        ):
            raise Refusal("session_arguments_invalid")
        elif args.operation == "start":
            result = start_session(args.generation, args.storage, args.media_root)
        else:
            result = close_session(args.generation, args.storage, confirmed)
    except (Refusal, lifetime.LifetimeRefusal) as error:
        result = {"refused": str(error)}
    print(json.dumps(result, sort_keys=True))
    return 1 if "refused" in result else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
