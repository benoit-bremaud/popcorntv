"""Prepare and archive the private files of one retrieval session (#564, S1, S8, S12).

Run as the storage owner, never as root, while the installation layout is applied. A session
starts from an empty journal and initial client settings. Closing moves both to
`archive/<generation>` and never reuses them. `tracked.json` moves last. Any payload file is a
refusal here: `retrieval_session_film.py` deletes the film first, and nothing else is deleted.
"""

from __future__ import annotations

import os
import secrets
import stat
from collections.abc import Callable
from pathlib import Path

import local_retrieval as runtime
from retrieval_config import (
    Refusal,
    client_settings,
    guarded_downloads,
    private_file,
    write_private,
)
from retrieval_dispatch import JOURNAL_DIRECTORY, initialize_dispatch_journal
from retrieval_lifetime import generation_path
from retrieval_tracked import RECORD

ARCHIVE = "archive"
PARTIAL = "partial.json"
STATE = (JOURNAL_DIRECTORY, "config")
_RECORD_LIMIT = 4096
_SETTINGS = "qBittorrent.conf"


def _sync(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _present(path: Path, *, directory: bool) -> bool:
    """Accept a private object of this user, or a clear absence. Links are never followed."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (
        not kind(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) & 0o077
        or (not directory and info.st_nlink != 1)
        or info.st_dev != path.parent.stat().st_dev
    ):
        raise Refusal("session_file_unsafe")
    return True


def _private_directory(path: Path) -> None:
    if not _present(path, directory=True):
        path.mkdir(mode=0o700)
        _sync(path.parent)


def _bytes(path: Path) -> bytes | None:
    if not _present(path, directory=False):
        return None
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        raw = os.read(fd, _RECORD_LIMIT + 1)
    finally:
        os.close(fd)
    if not 0 < len(raw) <= _RECORD_LIMIT:
        raise Refusal("session_tracking_invalid")
    return raw


def _folder(root: Path, generation: str) -> Path:
    generation_path(generation)
    return root / ARCHIVE / generation


def _require_no_film(root: Path) -> None:
    try:
        guarded = guarded_downloads(root)
    except FileNotFoundError:
        raise Refusal("session_downloads_missing") from None
    for path in (guarded, root / "downloads"):
        if any(path.iterdir()):
            raise Refusal("session_holds_files")


def closable_record(root: Path, generation: str) -> bytes | None:
    """Before a start: refuse any file left by an earlier session."""
    record = tracked_record(root, generation)
    _require_no_film(root)
    return record


def tracked_record(root: Path, generation: str) -> bytes | None:
    """Return the tracked record in place, or its archived copy after an interrupted close."""
    runtime.owned_root(root)
    current = _bytes(root / RECORD)
    folder = _folder(root, generation)
    archived = None
    if _present(root / ARCHIVE, directory=True) and _present(folder, directory=True):
        archived = _bytes(folder / RECORD)
    if current is not None and archived is not None:
        raise Refusal("session_archive_conflict")
    return current if archived is None else archived


def prepare(root: Path, maximum_rate: int, preflight: Callable[[], bool]) -> None:
    """Create the initial client settings, then the empty journal of a new session.

    The journal runs `preflight` under the installation lock and is not created if it fails.
    """
    runtime.owned_root(root)
    if _present(root / RECORD, directory=False):
        raise Refusal("session_not_archived")
    _require_no_film(root)
    profile = root / runtime.CLIENT_PROFILE
    if _present(root / "config", directory=True):
        # `init` leaves only this file. Anything else means that a client has already run.
        found = sorted(
            path.relative_to(root / "config").as_posix()
            for path in (root / "config").rglob("*")
        )
        if found != ["qBittorrent", "qBittorrent/" + _SETTINGS]:
            raise Refusal("session_client_state_present")
        _present(profile / _SETTINGS, directory=False)
        (profile / _SETTINGS).unlink()
    else:
        (root / "config").mkdir(mode=0o700)
        profile.mkdir(mode=0o700)
    password = private_file(root / "password")
    write_private(
        profile / _SETTINGS,
        client_settings(password, secrets.token_bytes(16), maximum_rate),
    )
    for path in (profile, root / "config", root):
        _sync(path)
    initialize_dispatch_journal(root, preflight)


def _move(root: Path, folder: Path, name: str, *, required: bool) -> None:
    source, target = root / name, folder / name
    here, there = (_present(path, directory=True) for path in (source, target))
    if here and there:
        raise Refusal("session_archive_conflict")
    if here:
        os.rename(source, target)
    elif required and not there:
        raise Refusal("session_state_missing")
    # Also when it was already moved: the first run may have stopped before it was durable.
    _sync(folder)
    _sync(root)


def archive(
    root: Path, generation: str, record: bytes | None, *, partial: bool = False
) -> bytes | None:
    """Move the state, then the record. Running it again finishes an interrupted move."""
    runtime.owned_root(root)
    folder = _folder(root, generation)
    _require_no_film(root)
    with runtime.locked(root):
        current = tracked_record(root, generation)
        if (record is None or partial) and current is not None:
            raise Refusal("session_tracking_present")
        if record is not None and not partial and current != record:
            raise Refusal("session_archive_mismatch")
        # A film removed by an interrupted run must be gone for good before the close ends.
        _sync(guarded_downloads(root))
        _private_directory(root / ARCHIVE)
        _private_directory(folder)
        _sync(root / ARCHIVE)
        for name in STATE:
            _move(root, folder, name, required=record is not None)
        if record is None:
            return None
        if partial:
            saved = _bytes(folder / PARTIAL)
            if saved is None:
                # A crash may leave a short draft, so only a complete file gets the name.
                draft = folder / (PARTIAL + ".new")
                draft.unlink(missing_ok=True)
                write_private(draft, record.decode("ascii"))
                os.rename(draft, folder / PARTIAL)
                saved = _bytes(folder / PARTIAL)
            _sync(folder)
            if saved != record:
                raise Refusal("session_archive_mismatch")
            return saved
        if _present(root / RECORD, directory=False):
            os.rename(root / RECORD, folder / RECORD)
        _sync(folder)
        _sync(root)
        return _bytes(folder / RECORD)
