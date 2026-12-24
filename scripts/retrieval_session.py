"""Start or close one retrieval session on the Pi (owner-run as root; #564, S1-S8, S10-S14).

`python3 -I -B /opt/popcorntv/scripts/retrieval_session.py plan`
`... start --generation <hex> --storage <path> --media-root <path or none>`
`... close --generation <hex> --storage <path> [--delete-film <film>]`

Root holds the session lock, the systemd units, the mounts and the durable markers. Every file of
the storage is read and moved by a separate uid 1000 process. A start that fails after its issued
marker spends the session: only `close` may follow. An interrupted close is finished by running
the same command again. Closing deletes only the exact containers of the session, and the film
that the owner names (#580).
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
import signal
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from types import FrameType
from uuid import uuid4

import retrieval_lifetime as lifetime
from retrieval_config import Refusal
from retrieval_session_config import (
    OPERATOR_FILES,
    SERVER_FILE,
    SessionTemplate,
    load_template,
    publish,
    server_client,
    staged_name,
)
from retrieval_session_containers import (
    docker_group,
    project_running,
)
from retrieval_session_engine import require_loaded, start_engine, withdraw_engine
from retrieval_session_layout import apply_installation_layout, apply_runtime_layout
from retrieval_session_store import (
    ConfirmationNeeded,
    SessionStore,
    close_generation,
    create_store,
    held_lock,
    session_lock,
)

_ROOT = Path("/")
STAGING_PROJECT = "popcorntv-pi-staging"
STEPS = Path(__file__).with_name("retrieval_session_steps.py")
_ANSWER_LIMIT = 64 * 1024
_END_SECONDS = 60
_ENDINGS = (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)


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
            # The operator's own Docker context must never choose another daemon.
            "DOCKER_HOST": "unix:///var/run/docker.sock",
            "TRIVY_OUT": home + "/.cache/popcorntv-trivy",
        }
        with subprocess.Popen(
            ["/usr/bin/python3", "-I", "-B", str(STEPS), name],
            user=1000,
            group=1000,
            extra_groups=[group],
            env=env,
            cwd="/",
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            # If this command is killed, the lock still lasts as long as its step.
            pass_fds=held_lock(),
        ) as process:
            code, raw = _exchange(process, json.dumps(request).encode(), seconds)
    except (KeyError, OSError, subprocess.SubprocessError):
        raise Refusal("session_step_unconfirmed") from None
    return _step_answer(code, raw)


def _hang_up(_number: int, _frame: FrameType | None) -> None:
    """The first signal ends the command. Later ones must not cut its cleanup short."""
    for number in _ENDINGS:
        signal.signal(number, signal.SIG_IGN)
    raise KeyboardInterrupt


@contextmanager
def _deaf() -> Iterator[None]:
    previous = {number: signal.signal(number, signal.SIG_IGN) for number in _ENDINGS}
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def _exchange(
    process: subprocess.Popen[bytes], request: bytes, seconds: int
) -> tuple[int, bytes]:
    """Let an interrupted step stop its own containers before it ends."""
    try:
        raw, _errors = process.communicate(request, timeout=seconds)
    except BaseException:
        with _deaf():
            try:
                process.send_signal(signal.SIGINT)
                process.wait(_END_SECONDS)
            finally:
                process.kill()
        raise
    return process.returncode, raw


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
            draft = staged_name(SERVER_FILE, generation)
            moves = (
                {draft: ".server-draft.json"} if lifetime._exists(parent, draft) else {}
            )
            if (
                lifetime._exists(parent, SERVER_FILE)
                and server_client(parent) == client
            ):
                moves[SERVER_FILE] = ".server-closed.json"
            for name, suffix in moves.items():
                if lifetime._exists(closed, generation + suffix):
                    raise Refusal("session_server_file_conflict")
                os.rename(
                    name, generation + suffix, src_dir_fd=parent, dst_dir_fd=closed
                )
            os.fsync(closed)
            os.fsync(parent)
    except (OSError, ValueError, RecursionError, lifetime.LifetimeRefusal):
        raise Refusal("session_server_file_unconfirmed") from None


class FilmConfirmationNeeded(Refusal):
    """The owner must name this exact film before the session can delete it."""

    def __init__(self, film: dict[str, object]) -> None:
        super().__init__("session_film_confirmation_required")
        self.film = film


class _Close:
    """The three callbacks of one close, bound to one storage and generation."""

    def __init__(self, generation: str, storage: Path, film: str | None) -> None:
        self._storage, self._film = storage, film
        self.available: object = None
        self._request: dict[str, object] = {
            "generation": generation,
            "storage": str(storage),
        }
        self._tracked = False

    def read(self) -> tuple[str, bytes | None, dict[str, object] | None]:
        answer = _step("closable", self._request)
        identity, film = answer.get("identity"), answer.get("film", 0)
        if not isinstance(identity, str) or not (
            film is None or isinstance(film, dict)
        ):
            raise Refusal("session_step_unconfirmed")
        return identity, _record(answer), film

    def stopped_server_record(self, _generation: str) -> bytes | None:
        if project_running(STAGING_PROJECT):
            raise Refusal("session_server_running")
        _identity, record, film = self.read()
        if film is not None and film.get("generation") != self._film:
            raise FilmConfirmationNeeded(film)
        self._tracked = record is not None
        return record

    def archive(self, generation: str, record: bytes | None) -> bytes:
        apply_installation_layout(self._storage)
        if self._film is not None:
            answer = _step(
                "remove_film", {**self._request, "film": self._film}, seconds=300
            )
            self.available = answer.get("availableBytes")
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


def close_session(
    generation: str,
    storage: Path,
    confirmed: dict[str, str] | None,
    film: str | None = None,
) -> dict[str, object]:
    """Close once, or say exactly what the owner must confirm. Safe to run again."""
    close = _Close(generation, storage, film)
    try:
        close_generation(
            generation,
            close.read()[0],
            stopped_server_record=close.stopped_server_record,
            withdraw_engine=withdraw_engine,
            archive=close.archive,
            confirmed=confirmed,
        )
    except ConfirmationNeeded as error:
        return {"refused": str(error), "containers": error.containers}
    except FilmConfirmationNeeded as error:
        return {"refused": str(error), "film": error.film}
    result: dict[str, object] = {"generation": generation, "closed": True}
    return result if film is None else {**result, "availableBytes": close.available}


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
        self._request.update(
            clientImageId=template.client_image,
            prowlarrImageId=template.prowlarr_image,
        )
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
            qualificationDigest=template.qualification,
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
        closed = session.closed_containers()
        publish(template, ids["client"], ids["gateway"], namespace, closed)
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
    except KeyboardInterrupt:
        return {"refused": "session_interrupted", "close_required": spent}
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
    parser.add_argument("--delete-film", metavar="FILM", dest="film")
    args = parser.parse_args(argv)
    for number in _ENDINGS:
        # `nohup` ignores the hangup on purpose.
        if number != signal.SIGHUP or signal.getsignal(number) != signal.SIG_IGN:
            signal.signal(number, _hang_up)
    try:
        confirmed = _confirmed(args.confirmed)
        if args.operation == "plan":
            result = plan()
        elif (
            re.fullmatch(r"[0-9a-f]{32}", args.generation) is None
            or args.storage is None
            or (args.operation == "start" and (confirmed or not args.media_root))
            or (args.film is not None and args.operation != "close")
        ):
            raise Refusal("session_arguments_invalid")
        elif args.operation == "start":
            result = start_session(args.generation, args.storage, args.media_root)
        else:
            result = close_session(args.generation, args.storage, confirmed, args.film)
    except (Refusal, lifetime.LifetimeRefusal) as error:
        result = {"refused": str(error)}
    except (OSError, ValueError, KeyError, TypeError):
        result = {"refused": "session_command_failed"}
    except KeyboardInterrupt:
        result = {"refused": "session_interrupted"}
    print(json.dumps(result, sort_keys=True))
    return 1 if "refused" in result else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
