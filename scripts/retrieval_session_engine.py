"""Start one engine generation, or prove that it can no longer run (#564, S3, S4, S7).

Root only. The engine starts the client itself; this module only gives it the permit, the writer
group and the ownership record. Stopping signals the engine process and never stops its unit
first: systemd would remove the writer group before the engine has confirmed the client's exit.
"""

from __future__ import annotations

import contextlib
import os
import re
import stat
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import retrieval_lifetime as lifetime
from retrieval_config import Refusal
from retrieval_session_config import OPERATOR_FILES

_ROOT = Path("/")
_SOCKETS = ("control.sock", "search.sock")
_SOCKET_DIRECTORY = "run/popcorntv-retrieval"
_ENGINE_UID = 1000
_LISTENING = 0x10000
_SOCKET_ROW = re.compile(r"\S+: \S+ \S+ ([0-9A-Fa-f]{8}) \S+ \S+ +\d+ (/.*)")
READY_SECONDS = 60.0
STOP_SECONDS = 60.0
FIELDS = ("Id", "LoadState", "ActiveState", "Job")

Systemctl = Callable[[list[str]], str]


def _systemctl(arguments: list[str]) -> str:
    try:
        return subprocess.run(
            ["/usr/bin/systemctl", "--system", "--no-pager", *arguments],
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=30,
            check=True,
        ).stdout
    except (OSError, UnicodeError, subprocess.SubprocessError):
        raise Refusal("session_systemd_unconfirmed") from None


def _units(generation: str) -> tuple[str, str]:
    slice_name = lifetime.generation_path(generation).rsplit("/", 1)[1]
    return f"retrieval-native-{generation}.service", slice_name


def _state(systemctl: Systemctl, unit: str) -> dict[str, str]:
    # systemd gives no MainPID for a slice, and leaves the line out.
    fields = FIELDS if unit.endswith(".slice") else (*FIELDS, "MainPID")
    rows = systemctl(["show", "--property=" + ",".join(fields), unit]).splitlines()
    pairs = [row.partition("=") for row in rows]
    values = {key: value for key, _separator, value in pairs}
    if (
        len(pairs) != len(fields)
        or set(values) != set(fields)
        or values["Id"] != unit
        or values["LoadState"] not in ("loaded", "not-found")
        or not values.setdefault("MainPID", "0").isdecimal()
    ):
        raise Refusal("session_systemd_unconfirmed")
    return values


def require_loaded(generation: str, *, systemctl: Systemctl = _systemctl) -> None:
    """Prove, before a session is spent, that the engine's folder and units are in place."""
    records = lifetime._RECORD_DIRECTORY
    for folder in (records.rpartition("/")[0], records, OPERATOR_FILES):
        try:
            with lifetime._directory(_ROOT, folder) as found:
                mode = os.fstat(found).st_mode
        except (OSError, lifetime.LifetimeRefusal):
            raise Refusal("session_plan_required") from None
        if mode & 0o005 != 0o005:
            raise Refusal("session_folder_closed")
    for unit in _units(generation):
        rows = systemctl(["show", "--property=Id,LoadState,NeedDaemonReload", unit])
        expected = {f"Id={unit}", "LoadState=loaded", "NeedDaemonReload=no"}
        if len(rows.splitlines()) != 3 or set(rows.splitlines()) != expected:
            raise Refusal("session_units_not_loaded")


def _ended(state: dict[str, str]) -> bool:
    return (
        state["ActiveState"] in ("inactive", "failed")
        and state["MainPID"] == "0"
        and state["Job"] == ""
    )


def _publish(binding: lifetime.LifetimeBinding) -> None:
    """Let the waiting engine see the whole record or none, and never replace one."""
    content = binding.encode().encode("ascii")
    name = binding.generation + ".json"
    staged = "." + name + ".new"
    with lifetime._directory(_ROOT, lifetime._RECORD_DIRECTORY) as parent:
        lifetime._create(parent, staged, content)
        if lifetime._exists(parent, name):
            raise Refusal("session_record_exists")
        os.rename(staged, name, src_dir_fd=parent, dst_dir_fd=parent)
        os.fsync(parent)


def _listening() -> set[str]:
    """A bound socket is not enough: the engine listens only after its first supervision."""
    # Any process may choose a strange socket name: a row that does not fit is ignored.
    rows = (_ROOT / "proc/net/unix").read_text("utf-8", "surrogateescape").split("\n")
    found = [match for row in rows if (match := _SOCKET_ROW.fullmatch(row))]
    return {match[2] for match in found if int(match[1], 16) & _LISTENING}


def _sockets_ready() -> bool:
    for name in _SOCKETS:
        try:
            info = os.lstat(_ROOT / _SOCKET_DIRECTORY / name)
        except FileNotFoundError:
            return False
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != _ENGINE_UID:
            raise Refusal("session_socket_unsafe")
        # The engine binds first, then closes the mode: too open means "not ready yet".
        if stat.S_IMODE(info.st_mode) != 0o600:
            return False
    expected = {f"/{_SOCKET_DIRECTORY}/{name}" for name in _SOCKETS}
    return expected <= _listening()


def start_engine(
    permit: lifetime.EnginePermit,
    *,
    systemctl: Systemctl = _systemctl,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Start once. Any failure leaves a spent session, which only a close command may end."""
    native, writer = _units(permit.generation)
    if not _ended(_state(systemctl, native)) or not _ended(_state(systemctl, writer)):
        raise Refusal("session_engine_active")
    try:
        lifetime.issue_permit(permit, _root=_ROOT)
        # Returns once the root helper has spent the permit, or fails at once.
        systemctl(["start", native])
        systemctl(["start", writer])
        with lifetime._directory(
            _ROOT,
            lifetime._CGROUP_DIRECTORY + lifetime.generation_path(permit.generation),
        ) as group:
            info = os.fstat(group)
        _publish(
            lifetime.LifetimeBinding(
                permit.generation,
                permit.installation_id,
                permit.storage_id,
                permit.client_id,
                permit.boot_id,
                str(info.st_dev),
                str(info.st_ino),
            )
        )
    except (OSError, lifetime.LifetimeRefusal):
        raise Refusal("session_engine_unconfirmed") from None
    deadline = monotonic() + READY_SECONDS
    while True:
        # Unit first: a socket left by a dead engine must never count as ready.
        ready = _sockets_ready()
        state = _state(systemctl, native)
        if state["ActiveState"] != "active":
            raise Refusal("session_engine_failed")
        if ready:
            return
        if monotonic() >= deadline:
            raise Refusal("session_engine_timeout")
        sleep(0.25)


def withdraw_engine(
    generation: str,
    *,
    systemctl: Systemctl = _systemctl,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Revoke the permit, ask a running engine to stop, and wait until nothing can start.

    A queued start is cancelled. A start that has begun cannot be: its own permit check refuses
    it, and this waits for that end. False means that a close must be run again later.
    """
    native, writer = _units(generation)
    try:
        lifetime.revoke_admission(generation, _root=_ROOT)
    except lifetime.LifetimeRefusal:
        raise Refusal("session_permit_unconfirmed") from None
    deadline = monotonic() + STOP_SECONDS
    signalled = cancelled = ""
    while True:
        state = _state(systemctl, native)
        if _ended(state):
            break
        pid, job = state["MainPID"], state["Job"]
        if state["ActiveState"] in ("inactive", "failed") and job not in (
            "",
            cancelled,
        ):
            cancelled = job
            # The job may have just begun or ended. Only the next reading decides.
            with contextlib.suppress(Refusal):
                systemctl(["cancel", job])
        if state["ActiveState"] == "active" and pid not in ("0", signalled):
            # The engine may have just ended. Only the next reading decides.
            with contextlib.suppress(Refusal):
                systemctl(["kill", "--kill-whom=main", "--signal=SIGTERM", native])
                signalled = pid
        if monotonic() >= deadline:
            return False
        sleep(0.25)
    # The slice is bound to the engine, so systemd stops it. It is only observed here.
    while not _ended(_state(systemctl, writer)):
        if monotonic() >= deadline:
            return False
        sleep(0.25)
    return True
