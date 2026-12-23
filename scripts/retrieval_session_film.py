"""Delete the exact film of a retrieval session that is being closed (#580, S8).

Run as the storage owner, never as root. Listing changes nothing. Removal runs only after the
server, the engine and every container are gone, and only for the film that the owner named.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

import local_retrieval as runtime
from retrieval_config import Refusal, guarded_downloads, write_private
from retrieval_dispatch import JOURNAL_DIRECTORY, operator_database
from retrieval_session_files import (
    ARCHIVE,
    _bytes,
    _folder,
    _present,
    _private_directory,
    _sync,
)

FILM = "film.json"
PAYLOAD = "payload"
_GENERATION = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


@dataclass(frozen=True)
class HeldFilm:
    """The only film of the session. `inode` is missing once its file is deleted."""

    generation: str
    directory_inode: int
    inode: int | None
    size: int


def held_film(root: Path) -> HeldFilm | None:
    """Find the film without changing anything. Whatever is not exactly one film is refused."""
    try:
        downloads = guarded_downloads(root)
        found = [*downloads.iterdir(), *(root / "downloads").iterdir()]
    except FileNotFoundError:
        raise Refusal("session_downloads_missing") from None
    if not found:
        return None
    folder = found[0]
    if (
        len(found) > 1
        or folder.parent != downloads
        or not _GENERATION.fullmatch(folder.name)
        or not _present(folder, directory=True)
        or any(entry.name != PAYLOAD for entry in folder.iterdir())
    ):
        raise Refusal("session_holds_files")
    inode, size = None, 0
    if _present(folder / PAYLOAD, directory=False):
        info = (folder / PAYLOAD).lstat()
        inode, size = info.st_ino, info.st_size
    return HeldFilm(folder.name, folder.lstat().st_ino, inode, size)


def _require_recorded(root: Path, film: HeldFilm) -> None:
    """Only a film that the engine recorded in this session's journal may be deleted."""
    if not _present(root / JOURNAL_DIRECTORY, directory=True):
        raise Refusal("session_film_unknown")
    try:
        with operator_database(root) as db:
            row = db.execute(
                "SELECT destination FROM films WHERE generation=?", (film.generation,)
            ).fetchone()
    except (OSError, sqlite3.Error):
        raise Refusal("session_film_unconfirmed") from None
    if row is None:
        raise Refusal("session_film_unknown")
    if row[0] is None:
        # The creation was interrupted, so nothing was ever written to the file.
        if film.size:
            raise Refusal("session_film_changed")
        return
    known = json.loads(row[0])
    # The device number is left out: it can change after a reboot.
    if known["directory_inode"] != film.directory_inode or film.inode not in (
        None,
        known["inode"],
    ):
        raise Refusal("session_film_changed")


def _intend(root: Path, session: str, film: HeldFilm) -> None:
    """Write what will be deleted before deleting it. A second run must find the same film."""
    folder = _folder(root, session)
    _private_directory(root / ARCHIVE)
    _private_directory(folder)
    raw = _bytes(folder / FILM)
    if raw is None:
        draft = folder / (FILM + ".new")
        draft.unlink(missing_ok=True)
        content = json.dumps(film.__dict__, sort_keys=True)
        write_private(draft, content)
        os.rename(draft, folder / FILM)
        raw = content.encode("ascii")
    # Also on a second run: the first one may have stopped before its record was durable.
    for path in (folder, root / ARCHIVE, root):
        _sync(path)
    known = json.loads(raw)
    if (known["generation"], known["directory_inode"]) != (
        film.generation,
        film.directory_inode,
    ) or film.inode not in (None, known["inode"]):
        raise Refusal("session_film_changed")


def _delete(downloads: Path, film: HeldFilm) -> None:
    with ExitStack() as stack:
        parent = os.open(downloads, _DIRECTORY)
        stack.callback(os.close, parent)
        folder = os.open(film.generation, _DIRECTORY, dir_fd=parent)
        stack.callback(os.close, folder)
        if os.fstat(folder).st_ino != film.directory_inode:
            raise Refusal("session_film_changed")
        if film.inode is not None:
            info = os.stat(PAYLOAD, dir_fd=folder, follow_symlinks=False)
            if info.st_ino != film.inode:
                raise Refusal("session_film_changed")
            os.unlink(PAYLOAD, dir_fd=folder)
            os.fsync(folder)
        os.rmdir(film.generation, dir_fd=parent)
        os.fsync(parent)


def remove_film(root: Path, session: str, generation: str) -> int:
    """Delete the named film, then measure the free bytes of the same file tree.

    Running it again finishes an interrupted removal. A finished one only measures again.
    """
    runtime.owned_root(root)
    with runtime.locked(root):
        film = held_film(root)
        if film is not None:
            if film.generation != generation:
                raise Refusal("session_film_mismatch")
            _require_recorded(root, film)
            _intend(root, session, film)
            _delete(guarded_downloads(root), film)
            if held_film(root) is not None:
                raise Refusal("session_film_unconfirmed")
        # Also without a film: the first run may have stopped before its removal was durable.
        _sync(guarded_downloads(root))
        # Under a project quota, this folder reports the space left in the quota.
        space = os.statvfs(guarded_downloads(root))
        return space.f_bavail * space.f_frsize
