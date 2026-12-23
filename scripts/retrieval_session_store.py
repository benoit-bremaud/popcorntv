"""Serialize owner commands and remember every issued generation across reboots."""

from __future__ import annotations

import fcntl
import os
import stat
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

import retrieval_lifetime as lifetime
from retrieval_config import Refusal

_ROOT = Path("/")
_DIRECTORY = "var/lib/popcorntv/retrieval-sessions"
_LOCK = "session.lock"


def _history(parent: int) -> tuple[set[str], str | None]:
    issued: set[str] = set()
    closed: set[str] = set()
    for name in os.listdir(parent):
        if name == _LOCK:
            continue
        token, _, kind = name.partition(".")
        lifetime.generation_path(token)
        if kind not in ("issued", "closed"):
            raise Refusal("session_record_invalid")
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        lifetime._owned(info, directory=False, device=os.fstat(parent).st_dev)
        if info.st_size or stat.S_IMODE(info.st_mode) != 0o600:
            raise Refusal("session_record_invalid")
        (issued if kind == "issued" else closed).add(token)
    pending = issued - closed
    if closed - issued or len(pending) > 1:
        raise Refusal("session_history_uncertain")
    return issued, next(iter(pending), None)


class SessionStore:
    """One transition per command. A failed start must use a separate close command."""

    def __init__(self, parent: int, generation: str, closing: bool) -> None:
        self._parent: int | None = parent
        self._generation = generation
        self._closing = closing

    def issue(self) -> None:
        """Call after preflight, before any installation change or permit creation."""
        self._mark(False)

    def finish_close(self) -> None:
        """Call only after external removal and archive proofs have all succeeded."""
        self._mark(True)

    def _mark(self, closing: bool) -> None:
        parent = self._parent
        if parent is None or closing != self._closing:
            raise Refusal("session_transition_invalid")
        self._parent = None
        suffix = "closed" if closing else "issued"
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
            issued, pending = _history(parent)
        except (OSError, lifetime.LifetimeRefusal):
            raise Refusal("session_store_unavailable") from None
        if closing:
            if pending != generation:
                raise Refusal("session_close_mismatch")
        elif pending or generation in issued:
            raise Refusal("session_start_refused")
        store = SessionStore(parent, generation, closing)
        try:
            yield store
        finally:
            store._parent = None
