"""Serialize owner commands and remember every issued generation across reboots."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Literal

import retrieval_lifetime as lifetime
from retrieval_config import Refusal
from retrieval_session_containers import SessionContainers, installation_inventory
from retrieval_tracked import RECORD_KIND, TrackedIds

_ROOT = Path("/")
_held: list[int] = []
_DIRECTORY = "var/lib/popcorntv/retrieval-sessions"
_LOCK = "session.lock"


_STEP = re.compile(
    r"(?:closing|removing|removed|missing)-[0-9a-f]{64}|stopped"
    r"|confirmed(?:-[0-9a-f]{64}){1,3}"
)
_ROLES = ("gluetun", "client", "prowlarr")
# The server file names the containers of the latest closed sessions, within its size.
CLOSED_LIMIT = 192
_PHASE = re.compile(r"installing|installed-[0-9a-f]{64}")
Inspect = Callable[[str], Literal["stopped", "absent", "running", "unknown"]]


class ConfirmationNeeded(Refusal):
    """The owner must check these exact containers, then name them to continue."""

    def __init__(self, reason: str, containers: dict[str, str]) -> None:
        super().__init__(reason)
        self.containers = containers


def _digest(raw: bytes) -> str:
    return "closing-" + hashlib.sha256(raw).hexdigest()


def _partial(identity: str, containers: dict[str, str]) -> bytes:
    return json.dumps(
        {
            "kind": "partial-install-v1",
            "installation": identity,
            "containers": containers,
        },
        sort_keys=True,
    ).encode("ascii")


def _record(raw: bytes) -> TrackedIds:
    """Accept only the exact serialization emitted by retrieval_tracked.write_record."""
    try:
        if not 0 < len(raw) <= 4096:
            raise ValueError
        value = json.loads(raw.decode("ascii"))
        if not isinstance(value, dict) or value.pop("kind") != RECORD_KIND:
            raise ValueError
        ids = TrackedIds(**value)
        ids.validate()
        if (
            json.dumps({"kind": RECORD_KIND, **value}, sort_keys=True).encode("ascii")
            != raw
        ):
            raise ValueError
    except (ValueError, KeyError, TypeError, RecursionError):
        raise Refusal("session_tracking_invalid") from None
    return ids


def _history(
    parent: int, generation: str
) -> tuple[dict[str, str], str | None, set[str], str]:
    steps: set[str] = set()
    phases: dict[str, set[str]] = {}
    tracked: set[str] = set()
    issued: dict[str, str] = {}
    closed: set[str] = set()
    for name in os.listdir(parent):
        if name == _LOCK:
            continue
        token, _, kind = name.partition(".")
        lifetime.generation_path(token)
        marker = re.fullmatch(r"issued-([0-9a-f]{16})", kind)
        phase = _PHASE.fullmatch(kind)
        if not (marker or phase or kind == "closed" or _STEP.fullmatch(kind)):
            raise Refusal("session_record_invalid")
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        lifetime._owned(info, directory=False, device=os.fstat(parent).st_dev)
        if info.st_size or stat.S_IMODE(info.st_mode) != 0o600:
            raise Refusal("session_record_invalid")
        if marker:
            if token in issued:
                raise Refusal("session_identity_ambiguous")
            issued[token] = marker[1]
        elif kind == "closed":
            closed.add(token)
        elif phase:
            phases.setdefault(token, set()).add(kind)
        else:
            tracked.add(token)
            if token == generation:
                steps.add(kind)
    pending = issued.keys() - closed
    if (closed | tracked | phases.keys()) - issued.keys() or len(pending) > 1:
        raise Refusal("session_history_uncertain")
    # One installation per generation, always begun before it is confirmed.
    if any("installing" not in found or len(found) > 2 for found in phases.values()):
        raise Refusal("session_history_uncertain")
    current = max(phases.get(generation, set()), default="", key=len)
    return issued, next(iter(pending), None), steps, current


class SessionStore:
    """Forward-only markers. A failed start must use a separate close command."""

    def __init__(
        self,
        parent: int,
        generation: str,
        closing: bool,
        steps: set[str],
        installation: str | None,
        phase: str,
    ) -> None:
        self._phase = phase
        self._parent: int | None = parent
        self._generation = generation
        self._closing = closing
        self._steps = steps
        self._installation = installation
        self._names: dict[str, str] = {}
        self._ids: tuple[str, ...] = ()
        self._may_miss = False
        self._tracking_attempted = False
        self._confirmed = False
        self._attempted = installation is not None

    def issue(self, installation: str) -> None:
        """Call after preflight, before any installation change or permit creation."""
        if not re.fullmatch(r"[0-9a-f]{16}", installation):
            raise Refusal("session_installation_invalid")
        self._attempted = True
        self._advance(None, "issued-" + installation)
        self._installation = installation

    @property
    def issued(self) -> bool:
        """True as soon as an issued marker may exist, even when its write is uncertain."""
        return self._attempted

    @property
    def containers(self) -> dict[str, str]:
        """The exact containers bound to this close, by role."""
        return dict(self._names)

    def closed_containers(self) -> list[str]:
        """Containers proven removed by closed sessions, latest first.

        Earlier installations count too: a new one keeps the same server database.
        """
        if self._parent is None:
            raise Refusal("session_transition_invalid")
        sessions = []
        removed: dict[str, list[str]] = {}
        for name in sorted(os.listdir(self._parent)):
            token, _, kind = name.partition(".")
            if kind.startswith("removed-"):
                removed.setdefault(token, []).append(kind.removeprefix("removed-"))
            elif kind == "closed":
                info = os.stat(name, dir_fd=self._parent, follow_symlinks=False)
                sessions.append((info.st_mtime_ns, token))
        found = [
            identifier
            for _closed_at, token in sorted(sessions, reverse=True)
            for identifier in removed.get(token, [])
        ]
        return found[:CLOSED_LIMIT]

    def installing(self) -> None:
        """Call before the first container: from here, an empty Docker list proves less."""
        self._advance("", "installing")

    def installed(self, raw: bytes) -> None:
        """Bind the exact tracked record as soon as the installation returns."""
        _record(raw)
        self._advance("installing", "installed-" + hashlib.sha256(raw).hexdigest())

    def _advance(self, expected: str | None, marker: str) -> None:
        """Only the start command moves forward; `None` means not issued yet."""
        reached = None if self._installation is None else self._phase
        if self._closing or reached != expected:
            raise Refusal("session_transition_invalid")
        self._write(marker)
        self._phase = "" if expected is None else marker

    def require_installation(self, identity: str) -> None:
        if not self._closing or self._installation != identity:
            raise Refusal("session_installation_mismatch")

    def begin_close(
        self, raw: bytes, confirmed: dict[str, str] | None = None
    ) -> TrackedIds:
        """Bind the tracked record before revocation, including retries from an archive.

        The start may stop between the record and its marker. The owner then confirms the ids,
        once. Naming them also accepts a container that something else has removed.
        """
        self._reset_close()
        record = _record(raw)
        names = record.by_role()
        if self._phase == "installing":
            known = _digest(raw) in self._steps
        elif self._phase == "installed-" + hashlib.sha256(raw).hexdigest():
            known = True
        else:
            raise Refusal("session_tracking_changed")
        if confirmed != names and not (known and confirmed is None):
            raise ConfirmationNeeded("session_confirmation_mismatch", names)
        self._bind(raw, names, confirmed is not None)
        return record

    def remembered(self, identity: str) -> dict[str, str] | None:
        """The list that the owner confirmed for the partial close already begun, if any."""
        for step in self._steps:
            if step.startswith("confirmed-"):
                names = dict(zip(_ROLES, step.split("-")[1:], strict=False))
                if _digest(_partial(identity, names)) in self._steps:
                    return names
        return None

    def begin_partial_close(
        self, identity: str, confirmed: dict[str, str] | None
    ) -> bytes:
        """Only for a proven interrupted install. A retry finds the confirmed list again."""
        self._reset_close()
        self.require_installation(identity)
        if self._phase != "installing":
            raise Refusal("session_tracking_missing")
        remembered = self.remembered(identity)
        names = remembered or installation_inventory(identity)
        if set(names) != set(_ROLES[: len(names)]):
            raise Refusal("session_partial_invalid")
        if confirmed != names and not (confirmed is None and remembered):
            reason = "required" if confirmed is None else "mismatch"
            raise ConfirmationNeeded("session_confirmation_" + reason, names)
        raw = _partial(identity, names)
        self._ensure("-".join(["confirmed", *(names[r] for r in _ROLES if r in names)]))
        self._bind(raw, names, confirmed is not None)
        return raw

    def _steps_of(self, *kinds: str) -> set[str]:
        return {step for step in self._steps if step.partition("-")[0] in kinds}

    def _reset_close(self) -> None:
        if not self._closing or self._parent is None:
            raise Refusal("session_transition_invalid")
        self._confirmed = self._may_miss = False
        self._tracking_attempted = True
        self._ids = ()

    def _bind(self, raw: bytes, names: dict[str, str], may_miss: bool) -> None:
        ids = tuple(names[role] for role in reversed(_ROLES) if role in names)
        digest = _digest(raw)
        sequence = [digest, "stopped"]
        for identifier in ids:
            sequence.extend([f"removing-{identifier}", f"removed-{identifier}"])
        done = self._steps - self._steps_of("missing", "confirmed")
        missing = {f"missing-{identifier}" for identifier in ids}
        if (
            done != set(sequence[: len(done)])
            or not self._steps_of("missing") <= missing
            or (self._steps_of("missing") and not done)
        ):
            raise Refusal("session_tracking_changed")
        self._ensure(digest)
        self._names, self._ids, self._may_miss = names, ids, may_miss

    def stop_and_remove(self, containers: SessionContainers) -> None:
        """Never mask a restarted container after durable stop confirmation."""
        if self._parent is None or not self._ids:
            raise Refusal("session_transition_invalid")
        self.require_installation(containers.identity)
        if "stopped" not in self._steps:
            for identifier in self._ids:
                containers.stop(identifier)
        self.remove_stopped(containers.inspect, containers.remove)

    def remove_stopped(self, inspect: Inspect, remove: Callable[[str], None]) -> None:
        """After unit shutdown, prove all remaining IDs stopped before removing any.

        A container that something else removed needs the owner's confirmation, kept durably.
        """
        if not self._ids or self._parent is None:
            raise Refusal("session_transition_invalid")
        self._confirmed = False
        missing: list[str] = []
        for identifier in self._ids:
            state = inspect(identifier)
            if {f"removed-{identifier}", f"missing-{identifier}"} & self._steps:
                if state != "absent":
                    raise Refusal("session_container_returned")
            elif state == "absent":
                if f"removing-{identifier}" not in self._steps:
                    missing.append(identifier)
            elif state != "stopped":
                raise Refusal("session_stop_unconfirmed")
        if missing and not self._may_miss:
            raise ConfirmationNeeded("session_container_missing", self._names)
        for identifier in missing:
            self._ensure(f"missing-{identifier}")
        self._ensure("stopped")
        for identifier in self._ids:
            self._remove_one(identifier, inspect, remove)
        if any(inspect(identifier) != "absent" for identifier in self._ids):
            raise Refusal("session_removal_unconfirmed")
        self._confirmed = True

    def _remove_one(
        self, identifier: str, inspect: Inspect, remove: Callable[[str], None]
    ) -> None:
        intent = f"removing-{identifier}"
        done = f"removed-{identifier}"
        if done in self._steps:
            return
        state = inspect(identifier)
        if state == "absent" and f"missing-{identifier}" in self._steps:
            self._ensure(intent)
        elif state == "stopped":
            self._ensure(intent)
            remove(identifier)
            state = inspect(identifier)
        if state != "absent" or intent not in self._steps:
            raise Refusal("session_removal_unconfirmed")
        self._ensure(done)

    def _ensure(self, step: str) -> None:
        if step not in self._steps:
            self._write(step)
            self._steps.add(step)

    def finish_close(self, archived_record: bytes) -> None:
        """Only the archived bytes of the exact tracked installation complete removal."""
        if not self._confirmed:
            raise Refusal("session_removal_unconfirmed")
        if _digest(archived_record) not in self._steps:
            raise Refusal("session_archive_mismatch")
        self._mark_closed()

    def require_empty(self, inventory: Callable[[str], tuple[str, ...] | None]) -> None:
        """Only for a start that ended before any container or tracked record existed.

        The operator adapter must return None on uncertainty, including missing history.
        """
        if self._parent is None or not self._closing:
            raise Refusal("session_transition_invalid")
        if (
            self._steps - self._steps_of("confirmed")
            or self._tracking_attempted
            or self._phase not in ("", "installing")
            or inventory(self._generation) != ()
        ):
            raise Refusal("session_empty_unconfirmed")

    def finish_empty_close(
        self, inventory: Callable[[str], tuple[str, ...] | None]
    ) -> None:
        """Prove the emptiness again, after the permit is revoked and the files archived."""
        self.require_empty(inventory)
        self._mark_closed()

    def _mark_closed(self) -> None:
        self._write("closed")
        self._parent = None

    def _write(self, suffix: str) -> None:
        parent = self._parent
        if parent is None:
            raise Refusal("session_transition_invalid")
        try:
            fd = os.open(
                f"{self._generation}.{suffix}",
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=parent,
            )
            try:
                os.fchmod(fd, 0o600)
                os.fsync(fd)
            finally:
                os.close(fd)
            os.fsync(parent)
        except OSError:
            self._parent = None
            raise Refusal("session_commit_uncertain") from None


def _create_folder(relative: str, mode: int) -> None:
    above, _separator, name = relative.rpartition("/")
    with lifetime._directory(_ROOT, above) as folder:
        if not lifetime._exists(folder, name):
            os.mkdir(name, mode, dir_fd=folder)
            os.fsync(folder)


def held_lock() -> tuple[int, ...]:
    """The session lock of this process, for the step that must not outlive it."""
    return tuple(_held)


@lifetime.exact_modes()
def create_store() -> None:
    """Create the empty durable folders once. Existing ones are only checked, never repaired."""
    if os.geteuid() != lifetime._ROOT_UID:
        raise Refusal("session_store_untrusted")
    records = lifetime._RECORD_DIRECTORY
    try:
        for relative in (records.rpartition("/")[0], records):
            _create_folder(relative, 0o755)
        with lifetime._directory(_ROOT, records):
            pass
        _create_folder(_DIRECTORY.rpartition("/")[0], 0o755)
        _create_folder(_DIRECTORY, 0o700)
        with lifetime._directory(_ROOT, _DIRECTORY) as store:
            # A lost lock next to a history is a damage, not a first use.
            if not lifetime._exists(store, _LOCK) and not os.listdir(store):
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                os.close(os.open(_LOCK, flags, 0o600, dir_fd=store))
                os.fsync(store)
            if not lifetime._exists(store, _LOCK):
                raise Refusal("session_history_uncertain")
    except (OSError, lifetime.LifetimeRefusal):
        raise Refusal("session_store_unavailable") from None


@contextmanager
def session_lock(generation: str, *, closing: bool) -> Iterator[SessionStore]:
    """Hold the installation-independent lock for the entire start or close operation."""
    with ExitStack() as stack:
        try:
            lifetime.generation_path(generation)
            parent = stack.enter_context(lifetime._directory(_ROOT, _DIRECTORY))
            lock = stack.enter_context(
                lifetime._file(parent, _LOCK, device=os.fstat(parent).st_dev)
            )
            info = os.fstat(lock)
            if (
                os.geteuid() != lifetime._ROOT_UID
                or stat.S_IMODE(os.fstat(parent).st_mode) != 0o700
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_size
            ):
                raise Refusal("session_store_untrusted")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Refusal("session_busy") from None
            _held.append(lock)
            stack.callback(_held.remove, lock)
            issued, pending, steps, phase = _history(parent, generation)
            # A previous command may have exited between creating a marker and syncing it.
            os.fsync(parent)
        except (OSError, lifetime.LifetimeRefusal):
            raise Refusal("session_store_unavailable") from None
        if closing:
            if pending != generation:
                raise Refusal("session_close_mismatch")
        elif pending or generation in issued:
            raise Refusal("session_start_refused")
        store = SessionStore(
            parent, generation, closing, steps, issued.get(generation), phase
        )
        try:
            yield store
        finally:
            store._parent = None


def close_generation(
    generation: str,
    identity: str,
    *,
    stopped_server_record: Callable[[str], bytes | None],
    withdraw_engine: Callable[[str], bool],
    archive: Callable[[str, bytes | None], bytes],
    confirmed: dict[str, str] | None = None,
) -> None:
    """Keep the global lock through withdrawal, exact removal and verified archival.

    The first callback proves staging is down and reads this generation's current or archived
    tracking record. None never means "no container" by itself: Docker must show none, or the
    owner confirms the exact list. The last callback deletes only the film that the
    owner named, archives the supplied evidence and refuses any other file.
    """

    def inventory(_generation: str) -> tuple[str, ...]:
        return tuple(installation_inventory(identity).values())

    def withdraw() -> None:
        if withdraw_engine(generation) is not True:
            raise Refusal("session_engine_unconfirmed")

    with session_lock(generation, closing=True) as session:
        session.require_installation(identity)
        raw = stopped_server_record(generation)
        if (
            raw is None
            and confirmed is None
            and session.remembered(identity) is None
            and not inventory(generation)
        ):
            # Refuse a lost record before anything moves.
            session.require_empty(inventory)
            withdraw()
            archive(generation, None)
            session.finish_empty_close(inventory)
            return
        if raw is None:
            raw = session.begin_partial_close(identity, confirmed)
        else:
            session.begin_close(raw, confirmed)
        withdraw()
        session.stop_and_remove(SessionContainers(identity, session.containers))
        session.finish_close(archive(generation, raw))
