"""Delete the film of a closing session on a temporary installation, with interruptions."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

import local_retrieval as runtime
import pytest
import retrieval_session_files as files
import retrieval_session_film as films
from retrieval_config import Refusal
from retrieval_dispatch import operator_database
from retrieval_relocation import RelocationDestination
from test_retrieval_session_files import RATE, Installation


class Film:
    """One recorded film, as the engine leaves it in the storage and in the journal."""

    def __init__(self, base: Path, content: bytes = b"video" * 1000) -> None:
        self.item = Installation(base)
        self.root = self.item.root
        files.prepare(self.root, RATE, lambda: True)
        self.raw = self.item.record()
        self.generation = str(uuid4())
        self.downloads = self.root / "transfer/downloads"
        self.folder = self.downloads / self.generation
        self.payload = self.folder / films.PAYLOAD
        self.folder.mkdir(mode=0o700)
        self.write(content)
        self.record(self.identity())

    def write(self, content: bytes) -> None:
        self.payload.unlink(missing_ok=True)
        self.payload.write_bytes(content)
        self.payload.chmod(0o600)

    def identity(self) -> str:
        return RelocationDestination(
            self.generation,
            self.payload.stat().st_dev,
            self.payload.stat().st_ino,
            self.folder.stat().st_ino,
        ).encode()

    def record(self, destination: str | None) -> None:
        with operator_database(self.root) as db:
            db.execute("DELETE FROM films")
            db.execute(
                "INSERT INTO films VALUES ('attempt','binding',?,?)",
                (self.generation, destination),
            )

    def remove(self) -> int:
        return films.remove_film(self.root, self.item.token, self.generation)

    def refused(self, reason: str) -> None:
        with pytest.raises(Refusal, match=f"^{reason}$"):
            self.remove()


@pytest.fixture
def film(tmp_path: Path) -> Film:
    return Film(tmp_path)


def test_the_exact_film_is_deleted_and_the_space_measured(film: Film) -> None:
    held = films.held_film(film.root)
    assert held is not None
    assert (held.generation, held.size) == (film.generation, 5000)
    inode = film.payload.stat().st_ino
    assert film.remove() > 0
    assert list(film.downloads.iterdir()) == []
    assert films.held_film(film.root) is None
    evidence = json.loads((film.item.folder / films.FILM).read_text())
    assert (evidence["generation"], evidence["inode"]) == (film.generation, inode)
    # A second run only measures again, and the session can then be archived.
    assert film.remove() > 0
    assert files.archive(film.root, film.item.token, film.raw) == film.raw
    assert film.remove() > 0


@pytest.mark.parametrize("content", [b"", None])
def test_an_interrupted_creation_is_deleted_too(
    film: Film, content: bytes | None
) -> None:
    film.write(b"")
    if content is None:
        film.payload.unlink()
    film.record(None)
    film.remove()
    assert not film.folder.exists()


@pytest.mark.parametrize("call", ["rename", "unlink", "rmdir"])
@pytest.mark.parametrize("late", [False, True])
def test_an_interrupted_removal_is_finished_by_a_second_run(
    film: Film, monkeypatch: pytest.MonkeyPatch, call: str, late: bool
) -> None:
    real: Callable[..., None] = getattr(os, call)

    def interrupted(*args: object, **options: object) -> None:
        # Path.unlink also ends here, without a directory: only the film's own calls count.
        if call != "rename" and "dir_fd" not in options:
            return real(*args, **options)
        if late:
            real(*args, **options)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(os, call, interrupted)
        with pytest.raises(KeyboardInterrupt):
            film.remove()
    assert film.payload.exists() == (call == "rename" or (call, late) == ("unlink", 0))
    film.remove()
    assert list(film.downloads.iterdir()) == []


def _second_film(film: Film) -> None:
    (film.downloads / str(uuid4())).mkdir(mode=0o700)


def _extra_file(film: Film) -> None:
    (film.folder / "subtitles.srt").write_text("x")


def _foreign_name(film: Film) -> None:
    film.folder.rename(film.downloads / "film")


def _loose_file(film: Film) -> None:
    (film.downloads / "file").write_text("x")


def _old_folder(film: Film) -> None:
    film.folder.rename(film.root / "downloads" / film.generation)


@pytest.mark.parametrize(
    "change", [_second_film, _extra_file, _foreign_name, _loose_file, _old_folder]
)
def test_an_unknown_entry_is_refused(
    film: Film, change: Callable[[Film], None]
) -> None:
    change(film)
    before = sorted(film.root.rglob("*"))
    with pytest.raises(Refusal, match="^session_holds_files$"):
        films.held_film(film.root)
    film.refused("session_holds_files")
    assert sorted(film.root.rglob("*")) == before


def _symlink(film: Film) -> None:
    film.payload.rename(film.root / "elsewhere")
    film.payload.symlink_to(film.root / "elsewhere")


def _hard_link(film: Film) -> None:
    os.link(film.payload, film.root / "elsewhere")


def _open_mode(film: Film) -> None:
    film.payload.chmod(0o644)


@pytest.mark.parametrize("change", [_symlink, _hard_link, _open_mode])
def test_an_unsafe_file_is_refused(film: Film, change: Callable[[Film], None]) -> None:
    change(film)
    film.refused("session_file_unsafe")
    assert film.payload.exists()


def _replaced(film: Film) -> None:
    # The old file is kept, so its inode number cannot be used again.
    film.payload.rename(film.root / "elsewhere")
    film.write(b"other")


def _replaced_folder(film: Film) -> None:
    film.folder.rename(film.root / "elsewhere")
    film.folder.mkdir(mode=0o700)
    (film.root / "elsewhere/payload").rename(film.payload)


def _written_before_its_identity(film: Film) -> None:
    film.record(None)


@pytest.mark.parametrize(
    "change", [_replaced, _replaced_folder, _written_before_its_identity]
)
def test_a_changed_film_is_never_deleted(
    film: Film, change: Callable[[Film], None]
) -> None:
    change(film)
    film.refused("session_film_changed")
    assert film.payload.exists()


def test_a_second_run_never_deletes_another_film(film: Film) -> None:
    known = films.held_film(film.root)
    assert known is not None
    films._intend(film.root, film.item.token, known)
    _replaced(film)
    film.record(film.identity())
    film.refused("session_film_changed")
    assert film.payload.exists()


def test_only_the_named_film_is_deleted(film: Film) -> None:
    with pytest.raises(Refusal, match="^session_film_mismatch$"):
        films.remove_film(film.root, film.item.token, str(uuid4()))
    assert film.payload.exists()


def test_a_film_without_its_journal_is_refused(film: Film) -> None:
    with operator_database(film.root) as db:
        db.execute("DELETE FROM films")
    film.refused("session_film_unknown")
    (film.root / "dispatch").rename(film.root / "elsewhere")
    film.refused("session_film_unknown")
    assert film.payload.exists()


def test_a_damaged_journal_is_refused(film: Film) -> None:
    for path in (film.root / "dispatch").iterdir():
        path.write_bytes(b"damaged" * 1000)
    film.refused("session_film_unconfirmed")
    assert film.payload.exists()


def test_a_missing_downloads_folder_is_refused(film: Film) -> None:
    (film.root / "downloads").rmdir()
    film.refused("session_downloads_missing")


def test_a_busy_installation_is_refused(film: Film) -> None:
    with runtime.locked(film.root):
        film.refused("installation_busy")
    assert film.payload.exists()


@pytest.fixture
def broken_sync(monkeypatch: pytest.MonkeyPatch) -> set[int]:
    """Folders, by inode, that cannot be made durable for now."""
    broken: set[int] = set()
    genuine = os.fsync

    def _fsync(fd: int) -> None:
        if os.fstat(fd).st_ino in broken:
            raise OSError("synthetic durability failure")
        genuine(fd)

    monkeypatch.setattr(os, "fsync", _fsync)
    return broken


@pytest.mark.parametrize("which", ["folder", "parent"])
def test_nothing_is_deleted_until_the_intent_is_durable(
    film: Film, broken_sync: set[int], which: str
) -> None:
    folder = film.item.folder
    folder.mkdir(mode=0o700, parents=True)
    folder.parent.chmod(0o700)
    broken_sync.add((folder if which == "folder" else folder.parent).stat().st_ino)
    for _attempt in range(2):
        with pytest.raises(OSError, match="synthetic durability"):
            film.remove()
        assert (folder / films.FILM).exists()
        assert film.payload.exists()
    broken_sync.clear()
    assert film.remove() > 0
    assert not film.folder.exists()


def test_a_removal_is_not_reported_until_it_is_durable(
    film: Film, broken_sync: set[int]
) -> None:
    broken_sync.add(film.downloads.stat().st_ino)
    for _attempt in range(2):
        with pytest.raises(OSError, match="synthetic durability"):
            film.remove()
        assert not film.folder.exists()
    # The archive runs without naming the film, so it checks this too.
    with pytest.raises(OSError, match="synthetic durability"):
        files.archive(film.root, film.item.token, film.raw)
    assert (film.root / "tracked.json").exists()
    broken_sync.clear()
    assert film.remove() > 0
    assert files.archive(film.root, film.item.token, film.raw) == film.raw


def test_an_archive_ends_only_when_its_moves_are_durable(
    film: Film, broken_sync: set[int]
) -> None:
    film.remove()
    broken_sync.add(film.root.stat().st_ino)
    for _attempt in range(4):
        with pytest.raises(OSError, match="synthetic durability"):
            files.archive(film.root, film.item.token, film.raw)
    broken_sync.clear()
    assert files.archive(film.root, film.item.token, film.raw) == film.raw


def test_a_partial_archive_ends_only_when_its_record_is_durable(
    film: Film, broken_sync: set[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    film.remove()
    (film.root / "tracked.json").unlink()
    for name in files.STATE:
        (film.root / name).rename(film.item.folder / name)
    record = b'{"kind": "partial-install-v1"}'
    # The moves pass, then the record itself cannot be made durable.
    monkeypatch.setattr(files, "_move", lambda *_args, **_options: None)
    broken_sync.add(film.item.folder.stat().st_ino)
    for _attempt in range(2):
        with pytest.raises(OSError, match="synthetic durability"):
            files.archive(film.root, film.item.token, record, partial=True)
    assert (film.item.folder / files.PARTIAL).exists()
    broken_sync.clear()
    done = files.archive(film.root, film.item.token, record, partial=True)
    assert done == record


class Disk:
    """Remember every folder changed since its last durable write, and fail one of them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.changed: set[int] = set()
        self.before_deletion: tuple[Path, ...] = ()
        self.synced = 0
        self.fail = 0
        self._genuine = {
            name: getattr(os, name)
            for name in ("fsync", "open", "mkdir", "rename", "unlink", "rmdir")
        }
        for name in self._genuine:
            monkeypatch.setattr(os, name, getattr(self, name))

    def _parent(self, path: str | Path, dir_fd: int | None) -> int:
        return (
            os.stat(Path(path).parent).st_ino
            if dir_fd is None
            else os.fstat(dir_fd).st_ino
        )

    def fsync(self, fd: int) -> None:
        self.synced += 1
        if self.synced == self.fail:
            raise OSError("synthetic durability failure")
        self._genuine["fsync"](fd)
        self.changed.discard(os.fstat(fd).st_ino)

    def open(
        self,
        path: str | Path,
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        if flags & os.O_CREAT and not os.path.lexists(path):
            self.changed.add(self._parent(path, dir_fd))
        fd: int = self._genuine["open"](path, flags, mode, dir_fd=dir_fd)
        return fd

    def mkdir(self, path: str | Path, mode: int = 0o777) -> None:
        self._genuine["mkdir"](path, mode)
        self.changed.add(self._parent(path, None))

    def rename(self, source: Path, target: Path) -> None:
        self._genuine["rename"](source, target)
        self.changed |= {self._parent(source, None), self._parent(target, None)}

    def unlink(self, path: str | Path, *, dir_fd: int | None = None) -> None:
        if path == films.PAYLOAD:
            intent = {folder.stat().st_ino for folder in self.before_deletion}
            assert not intent & self.changed
        self._genuine["unlink"](path, dir_fd=dir_fd)
        self.changed.add(self._parent(path, dir_fd))

    def rmdir(self, path: str | Path, *, dir_fd: int | None = None) -> None:
        gone = os.stat(path, dir_fd=dir_fd).st_ino
        self._genuine["rmdir"](path, dir_fd=dir_fd)
        self.changed.discard(gone)
        self.changed.add(self._parent(path, dir_fd))


@pytest.mark.parametrize("named", [True, False])
@pytest.mark.parametrize("kind", ["film", "tracked", "empty", "partial"])
def test_a_close_never_ends_before_every_change_is_durable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, named: bool
) -> None:
    """Fail each durable write in turn, then run the same step again."""
    attempt, reached = 0, True
    while reached:
        attempt += 1
        base = tmp_path / str(attempt)
        base.mkdir()
        film = Film(base)
        record: bytes | None = film.raw
        if kind != "film":
            film.payload.unlink()
            film.folder.rmdir()
        if kind in ("empty", "partial"):
            (film.root / "tracked.json").unlink()
            record = b'{"kind": "partial-install-v1"}' if kind == "partial" else None

        def _close(film: Film, record: bytes | None, *, name_it: bool) -> None:
            if name_it:
                film.remove()
            files.archive(film.root, film.item.token, record, partial=kind == "partial")

        with monkeypatch.context() as patch:
            disk = Disk(patch)
            disk.fail = attempt
            disk.before_deletion = (
                film.item.folder,
                film.item.folder.parent,
                film.root,
            )
            with suppress(OSError):
                _close(film, record, name_it=kind == "film")
            reached = disk.synced >= attempt
            disk.fail = 0
            _close(film, record, name_it=film.folder.exists() or named)
            kept = {
                path.stat().st_ino for path in film.root.rglob("*") if path.is_dir()
            }
            assert not disk.changed & {film.root.stat().st_ino, *kept}
    assert attempt > 3
