"""Close one retrieval session on the Pi (owner-run as root; #564, S1, S7, S10-S13).

`python3 -I -B /opt/popcorntv/scripts/retrieval_session.py close --generation <hex> --storage <path>`

Root holds the session lock, the systemd units, the mounts and the durable markers. Every file of
the storage is read and moved by a separate uid 1000 process. An interrupted close is finished by
running the same command again. This version refuses a session that holds a film, and deletes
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
import re
import subprocess

import retrieval_lifetime as lifetime
from retrieval_config import Refusal
from retrieval_session_containers import (
    docker_group,
    installation_inventory,
    project_running,
)
from retrieval_session_engine import withdraw_engine
from retrieval_session_layout import apply_installation_layout
from retrieval_session_store import close_tracked_session, session_lock

_ROOT = Path("/")
_OPERATOR_FILES = "etc/popcorntv/retrieval-native"
_SERVER_FILE = "retrieval-server.json"
STAGING_PROJECT = "popcorntv-pi-staging"
STEPS = Path(__file__).with_name("retrieval_session_steps.py")
_ANSWER_LIMIT = 64 * 1024
# Both codes mean that the owner must name the exact containers.
_CONFIRM = ("session_confirmation_required", "session_confirmation_mismatch")


def _step(name: str, request: dict[str, object]) -> dict[str, object]:
    """Run one fixed step as uid 1000. Its answer is data, never a path or a command."""
    group = docker_group()
    try:
        result = subprocess.run(
            ["/usr/bin/python3", "-I", "-B", str(STEPS), name],
            user=1000,
            group=1000,
            extra_groups=[group],
            env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LC_ALL": "C"},
            cwd="/",
            input=json.dumps(request).encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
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
            lifetime._directory(_ROOT, _OPERATOR_FILES) as closed,
        ):
            if not lifetime._exists(parent, _SERVER_FILE):
                return
            value = json.loads(lifetime._read(parent, _SERVER_FILE))
            if not isinstance(value, dict) or value.get("clientId") != client:
                return
            target = generation + ".server-closed.json"
            if lifetime._exists(closed, target):
                raise Refusal("session_server_file_conflict")
            os.rename(_SERVER_FILE, target, src_dir_fd=parent, dst_dir_fd=closed)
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
    parser.add_argument("operation", choices=("close",))
    parser.add_argument("--generation", required=True)
    parser.add_argument("--storage", required=True, type=Path)
    parser.add_argument(
        "--confirm-container", action="append", metavar="ROLE=ID", dest="confirmed"
    )
    args = parser.parse_args(argv)
    try:
        if re.fullmatch(r"[0-9a-f]{32}", args.generation) is None:
            raise Refusal("session_arguments_invalid")
        result = close_session(
            args.generation, args.storage, _confirmed(args.confirmed)
        )
    except (Refusal, lifetime.LifetimeRefusal) as error:
        result = {"refused": str(error)}
    print(json.dumps(result, sort_keys=True))
    return 1 if "refused" in result else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
