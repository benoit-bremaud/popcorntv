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
from retrieval_tracked import RECORD_KIND, TrackedIds

_ROOT = Path("/")
_DIRECTORY = "var/lib/popcorntv/retrieval-sessions"
_LOCK = "session.lock"


_STEP = re.compile(r"(?:closing|removing|removed)-[0-9a-f]{64}|stopped")
Inspect = Callable[[str], Literal["stopped", "absent", "running", "unknown"]]


def _record(raw: bytes) -> tuple[str, ...]:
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
    return (ids.prowlarr, ids.client, ids.gateway)


def _history(parent: int, generation: str) -> tuple[set[str], str | None, set[str]]:
    steps: set[str] = set()
    tracked: set[str] = set()
    issued: set[str] = set()
    closed: set[str] = set()
    for name in os.listdir(parent):
        if name == _LOCK:
            continue
        token, _, kind = name.partition(".")
        lifetime.generation_path(token)
        if kind not in ("issued", "closed") and not _STEP.fullmatch(kind):
            raise Refusal("session_record_invalid")
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        lifetime._owned(info, directory=False, device=os.fstat(parent).st_dev)
        if info.st_size or stat.S_IMODE(info.st_mode) != 0o600:
            raise Refusal("session_record_invalid")
        if kind in ("issued", "closed"):
            (issued if kind == "issued" else closed).add(token)
        else:
            tracked.add(token)
            if token == generation:
                steps.add(kind)
    pending = issued - closed
    if (closed | tracked) - issued or len(pending) > 1:
        raise Refusal("session_history_uncertain")
    return issued, next(iter(pending), None), steps


class SessionStore:
    """One transition per command. A failed start must use a separate close command."""

    def __init__(
        self, parent: int, generation: str, closing: bool, steps: set[str]
    ) -> None:
        self._parent: int | None = parent
        self._generation = generation
        self._closing = closing
        self._steps = steps
        self._ids: tuple[str, ...] = ()
        self._tracking_attempted = False
        self._confirmed = False

    def issue(self) -> None:
        """Call after preflight, before any installation change or permit creation."""
        self._mark(False)

    def begin_close(self, raw: bytes) -> None:
        """Bind the tracked record before revocation, including retries from an archive."""
        if not self._closing or self._parent is None:
            raise Refusal("session_transition_invalid")
        self._confirmed = False
        self._tracking_attempted = True
        self._ids = ()
        ids = _record(raw)
        digest = "closing-" + hashlib.sha256(raw).hexdigest()
        sequence = [digest, "stopped"]
        for identifier in ids:
            sequence.extend([f"removing-{identifier}", f"removed-{identifier}"])
        if self._steps != set(sequence[: len(self._steps)]):
            raise Refusal("session_tracking_changed")
        self._ensure(digest)
        self._ids = ids

    def remove_stopped(self, inspect: Inspect, remove: Callable[[str], None]) -> None:
        """After unit shutdown, prove all remaining IDs stopped before removing any."""
        if not self._ids or self._parent is None:
            raise Refusal("session_transition_invalid")
        self._confirmed = False
        for identifier in self._ids:
            state = inspect(identifier)
            if f"removed-{identifier}" in self._steps:
                if state != "absent":
                    raise Refusal("session_container_returned")
            elif state != "stopped" and not (
                state == "absent" and f"removing-{identifier}" in self._steps
            ):
                raise Refusal("session_stop_unconfirmed")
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
        if state == "stopped":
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
        if "closing-" + hashlib.sha256(archived_record).hexdigest() not in self._steps:
            raise Refusal("session_archive_mismatch")
        self._mark(True)

    def finish_empty_close(
        self, inventory: Callable[[str], tuple[str, ...] | None]
    ) -> None:
        """Only for a failed installation proven to have created no containers or record.

        The operator adapter must return None on uncertainty, including missing history.
        """
        if self._parent is None or not self._closing:
            raise Refusal("session_transition_invalid")
        if self._steps or self._tracking_attempted or inventory(self._generation) != ():
            raise Refusal("session_empty_unconfirmed")
        self._mark(True)

    def _mark(self, closing: bool) -> None:
        parent = self._parent
        if parent is None or closing != self._closing:
            raise Refusal("session_transition_invalid")
        self._write("closed" if closing else "issued")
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
            issued, pending, steps = _history(parent, generation)
            # A previous command may have exited between creating a marker and syncing it.
            os.fsync(parent)
        except (OSError, lifetime.LifetimeRefusal):
            raise Refusal("session_store_unavailable") from None
        if closing:
            if pending != generation:
                raise Refusal("session_close_mismatch")
        elif pending or generation in issued:
            raise Refusal("session_start_refused")
        store = SessionStore(parent, generation, closing, steps)
        try:
            yield store
        finally:
            store._parent = None
