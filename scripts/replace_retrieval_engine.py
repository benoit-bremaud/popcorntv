"""Replace the installed native engine, or put the previous one back (owner-run as root; #643).

`python3 -I -B scripts/replace_retrieval_engine.py replace --archive <tar> --sha256 <hex>
[--delete-damaged]`
`python3 -I -B scripts/replace_retrieval_engine.py restore [--engine <hex>]`

Both refuse while a retrieval session is open, and hold the session lock to the end. The new tree
is written and checked beside `/opt/popcorntv` first. Two renames then keep the old tree as
`/opt/popcorntv-previous` and show the new one. The lifetime helper follows its engine. Between
the two renames no engine is installed, so nothing can start: the same command, run again,
finishes the work. No unit, record, key, film or service is touched.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).absolute().parent))

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from uuid import uuid4

import install_retrieval_engine as installer
from install_retrieval_engine import Chown, InstallRefusal
from retrieval_config import Refusal
from retrieval_lifetime import exact_modes
from retrieval_service import ENGINE_ROOT, HELPER_PATH
from retrieval_session_store import create_store, session_lock

PREVIOUS_ROOT = ENGINE_ROOT + "-previous"
# The older previous engine, set aside for one instant. A cut there must not lose it.
_OLDER = "opt/.popcorntv-older"
# Fixed names: whatever an interrupted command left there is rubbish, never an engine to keep.
_NEXT = "opt/.popcorntv-next"
_DISCARDED = "opt/.popcorntv-discarded"
_NEXT_STEP = "plan a new generation, then install its units"

Files = dict[str, bytes]
Build = Callable[[Path, str], dict[str, object]]


class EngineConfirmationNeeded(InstallRefusal):
    """The owner must name the exact engine to put back."""

    def __init__(self, engine: str) -> None:
        super().__init__("replace_confirmation_required")
        self.engine = engine


def engine_digest(files: Files) -> str:
    """Name one engine by the paths and the bytes of all its files."""
    named = {path: hashlib.sha256(raw).hexdigest() for path, raw in files.items()}
    return hashlib.sha256(json.dumps(named, sort_keys=True).encode()).hexdigest()


@contextmanager
def _no_session() -> Iterator[None]:
    """Keep every start and close out until the engine and its helper agree again."""
    create_store()
    with ExitStack() as stack:
        try:
            # A new generation can take the lock for a start only when no session is open.
            stack.enter_context(session_lock(uuid4().hex, closing=False))
        except Refusal as error:
            if str(error) == "session_start_refused":
                raise InstallRefusal("replace_session_open") from None
            raise
        yield


def _sync(folder: Path) -> None:
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class _Engines:
    """The engine trees of one host, moved only by renames inside `/opt`."""

    def __init__(self, root: Path, build: Build, chown: Chown) -> None:
        self._root, self._build, self._chown = root, build, chown
        installer._ancestors(root, Path(ENGINE_ROOT).parent.as_posix())
        self._helper = root / HELPER_PATH
        self._staged_helper = self._helper.with_name(f".{self._helper.name}.new")
        self._require_helper()
        self._staged_helper.unlink(missing_ok=True)
        for name in (_NEXT, _DISCARDED):
            self.delete(name)
        if self.exists(_OLDER) and not self.exists(PREVIOUS_ROOT):
            self.move(_OLDER, PREVIOUS_ROOT)
        self.delete(_OLDER)
        for name in (ENGINE_ROOT, PREVIOUS_ROOT):
            self._forget_bytecode(name)

    def _require_helper(self) -> None:
        """Before any change: the helper must be absent, or a file that root wrote."""
        if not os.path.lexists(self._helper):
            return
        installer._ancestors(self._root, Path(HELPER_PATH).parent.as_posix())
        info = os.lstat(self._helper)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != installer._ROOT_UID:
            raise InstallRefusal("replace_helper_unsafe")

    def _forget_bytecode(self, name: str) -> None:
        """Running an engine as root without `-B` leaves bytecode, which is not the engine."""
        tree = self._root / name
        if tree.is_dir() and not tree.is_symlink():
            for folder in list(tree.rglob("__pycache__")):
                if folder.is_dir() and not folder.is_symlink():
                    shutil.rmtree(folder)

    def exists(self, name: str) -> bool:
        return os.path.lexists(self._root / name)

    def delete(self, name: str) -> None:
        path = self._root / name
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif self.exists(name):
            shutil.rmtree(path)

    def move(self, source: str, target: str) -> None:
        if self.exists(target):
            raise InstallRefusal("replace_destination_exists")
        os.rename(self._root / source, self._root / target)
        _sync(self._root / Path(ENGINE_ROOT).parent)

    def read(self, name: str) -> Files | None:
        """Return the files of a proven engine. None proves nothing, so it never allows a deletion."""
        try:
            installer._root_directory(self._root / name)
            files = installer.read_tree(self._root / name)
            self.helper_of(name, files)
        except (OSError, ValueError, subprocess.SubprocessError, InstallRefusal):
            return None
        return files

    def helper_of(self, name: str, files: Files) -> bytes:
        """Let the tree's own builder prove that it lists exactly these files."""
        package = self._build(self._root / name, uuid4().hex)
        entries = package.get("files")
        content: Files = {}
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                raise InstallRefusal("replace_engine_incomplete")
            path, text = entry.get("path"), entry.get("content")
            if not isinstance(path, str) or not isinstance(text, str):
                raise InstallRefusal("replace_engine_incomplete")
            content[path] = text.encode()
        prefix = ENGINE_ROOT + "/"
        engine = {
            path.removeprefix(prefix): raw
            for path, raw in content.items()
            if path.startswith(prefix)
        }
        if engine != files or HELPER_PATH not in content:
            raise InstallRefusal("replace_engine_incomplete")
        return content[HELPER_PATH]

    def stage(self, files: Files) -> None:
        """Write and check the whole new tree, durably, before anything moves."""
        staging = self._root / _NEXT
        staging.mkdir(mode=0o700)
        installer.write_tree(staging, files, self._chown)
        for path in (staging, *staging.rglob("*")):
            if path.is_dir():
                _sync(path)
        try:
            self.helper_of(_NEXT, files)
        except InstallRefusal:
            raise InstallRefusal("replace_engine_incomplete") from None

    def publish_helper(self, files: Files) -> None:
        """Give an installed helper the bytes of the engine. The installer creates a missing one."""
        content = self.helper_of(ENGINE_ROOT, files)
        if not os.path.lexists(self._helper):
            return
        info = os.lstat(self._helper)
        if (
            stat.S_IMODE(info.st_mode) == 0o444
            and info.st_nlink == 1
            and self._helper.read_bytes() == content
        ):
            return
        installer._write(self._staged_helper, content, self._chown)
        os.rename(self._staged_helper, self._helper)
        _sync(self._helper.parent)


def replace(
    engines: _Engines, files: Files, *, delete_damaged: bool = False
) -> dict[str, object]:
    """Show the new engine and keep the old one. Only the owner lets go of an unproven one."""
    current = engines.read(ENGINE_ROOT)
    unproven = current is None and engines.exists(ENGINE_ROOT)
    if unproven and not delete_damaged:
        raise InstallRefusal("replace_engine_damaged")
    replaced = current != files
    if replaced:
        try:
            engines.stage(files)
        except BaseException:
            engines.delete(_NEXT)
            raise
        if unproven:
            engines.move(ENGINE_ROOT, _DISCARDED)
        elif current is not None:
            if engines.exists(PREVIOUS_ROOT):
                engines.move(PREVIOUS_ROOT, _OLDER)
            engines.move(ENGINE_ROOT, PREVIOUS_ROOT)
        engines.move(_NEXT, ENGINE_ROOT)
    engines.publish_helper(files)
    for name in (_DISCARDED, _OLDER):
        engines.delete(name)
    previous = engines.read(PREVIOUS_ROOT)
    return {
        "engine": engine_digest(files),
        "engine_replaced": replaced,
        "previous_engine": None if previous is None else engine_digest(previous),
        "next": _NEXT_STEP,
    }


def restore(engines: _Engines, engine: str | None) -> dict[str, object]:
    """Put the named previous engine back and delete the one that it replaces."""
    files = engines.read(ENGINE_ROOT)
    restored = files is None or engine_digest(files) != engine
    if files is None or restored:
        files = engines.read(PREVIOUS_ROOT)
        if files is None:
            raise InstallRefusal("replace_previous_unusable")
        if engine_digest(files) != engine:
            raise EngineConfirmationNeeded(engine_digest(files))
        if engines.exists(ENGINE_ROOT):
            engines.move(ENGINE_ROOT, _DISCARDED)
        engines.move(PREVIOUS_ROOT, ENGINE_ROOT)
    engines.publish_helper(files)
    engines.delete(_DISCARDED)
    return {"engine": engine, "engine_restored": restored, "next": _NEXT_STEP}


@exact_modes()
def run(
    args: argparse.Namespace,
    root: Path,
    *,
    build: Build = installer.build_tree,
    chown: Chown | None = None,
    euid: Callable[[], int] = lambda: os.geteuid(),
) -> dict[str, object]:
    if euid() != 0:
        raise InstallRefusal("install_root_required")
    files = (
        installer.read_archive(args.archive, args.sha256)
        if args.operation == "replace"
        else None
    )
    with _no_session():
        engines = _Engines(root, build, chown or installer._chown)
        if files is None:
            return restore(engines, args.engine)
        return replace(engines, files, delete_damaged=args.delete_damaged)


def _arguments(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    operations = parser.add_subparsers(dest="operation", required=True)
    new = operations.add_parser("replace", allow_abbrev=False)
    new.add_argument("--archive", required=True, type=Path)
    new.add_argument("--sha256", required=True)
    new.add_argument("--delete-damaged", action="store_true")
    old = operations.add_parser("restore", allow_abbrev=False)
    old.add_argument("--engine")
    return parser.parse_args(list(argv))


def main(argv: Sequence[str], *, root: Path = Path("/")) -> int:
    try:
        args = _arguments(argv)
    except SystemExit as error:
        return 0 if error.code == 0 else 2
    named = args.sha256 if args.operation == "replace" else args.engine
    if named is not None and re.fullmatch(r"[0-9a-f]{64}", named) is None:
        print(json.dumps({"refused": "install_arguments_invalid"}))
        return 2
    try:
        result = run(args, root)
    except EngineConfirmationNeeded as error:
        result = {"refused": str(error), "previous_engine": error.engine}
    except (InstallRefusal, Refusal) as error:
        result = {"refused": str(error)}
    except (OSError, ValueError, subprocess.SubprocessError):
        result = {"refused": "replace_unavailable"}
    except KeyboardInterrupt:
        result = {"refused": "replace_interrupted"}
    if (
        "refused" in result
        and os.path.lexists(root / PREVIOUS_ROOT)
        and not os.path.lexists(root / ENGINE_ROOT)
    ):
        # The owner must know that nothing can start until this command, or `restore`, ends.
        result["engine_missing"] = True
    print(json.dumps(result, sort_keys=True))
    return 1 if "refused" in result else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
