"""Install the native engine from a verified archive (owner-run as root; ADR-0053, C2).

`python3 -I scripts/install_retrieval_engine.py --archive <tar> --sha256 <hex> --generation <hex>`

The archive is an uncompressed `git archive` of the reviewed commit. Only the fixed
`ENGINE_FILES` members are read; every other member is ignored. The tree goes to
`/opt/popcorntv` (root, directories 0755, files 0444) through one atomic rename; an identical
installed tree is kept, a different one is refused (`replace_retrieval_engine.py` replaces it). The generation's lifetime package is then
built by the installed builder itself, so the printed digest is the one the engine measures.
The helper and unit files are created exclusively, never overwritten. Nothing is enabled,
started or reloaded, and no key, VPN file or service is touched.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).absolute().parent))

import argparse
import hashlib
import hmac
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
from collections.abc import Callable, Sequence

from retrieval_lifetime import exact_modes
from retrieval_service import (
    ENGINE_FILE_LIMIT,
    ENGINE_FILES,
    ENGINE_ROOT,
    PYTHON_PATH,
)

ARCHIVE_LIMIT = 256 * 1024 * 1024
_ROOT_UID = 0
UNIT_ROOTS = ("etc/systemd/system/", "usr/local/libexec/popcorntv/")

Build = Callable[[Path, str], dict[str, object]]
Chown = Callable[[str | int, int, int], None]


class InstallRefusal(Exception):
    """A categorical refusal; the reason never carries a path or a key."""


def _chown(path: str | int, uid: int, gid: int) -> None:
    if isinstance(path, int):
        os.fchown(path, uid, gid)
    else:
        os.chown(path, uid, gid, follow_symlinks=False)


def build_installed(root: Path, generation: str) -> dict[str, object]:
    """Run the installed builder, so the digest comes from the code the engine runs."""
    return build_tree(root / ENGINE_ROOT, generation)


def build_tree(tree: Path, generation: str) -> dict[str, object]:
    """Run the builder of one engine tree on its own files."""
    builder = tree / "scripts/retrieval_service.py"
    result = subprocess.run(
        # -B: root must not leave unmeasured bytecode inside the installed tree.
        [PYTHON_PATH, "-I", "-B", str(builder), "--generation", generation],
        capture_output=True,
        timeout=60,
        check=False,
        env={"LC_ALL": "C"},
    )
    if result.returncode:
        raise InstallRefusal("install_package_unavailable")
    package = json.loads(result.stdout)
    if not isinstance(package, dict):
        raise InstallRefusal("install_package_unavailable")
    return package


def read_archive(path: Path, digest: str) -> dict[str, bytes]:
    """Return the engine members of a verified archive, by relative path."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise InstallRefusal("install_archive_invalid")
    with os.fdopen(fd, "rb") as stream:
        raw = stream.read(ARCHIVE_LIMIT + 1)
    if len(raw) > ARCHIVE_LIMIT:
        raise InstallRefusal("install_archive_invalid")
    if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), digest):
        raise InstallRefusal("install_archive_digest_mismatch")
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
            members = archive.getmembers()
            files: dict[str, bytes] = {}
            for relative in ENGINE_FILES:
                found = [member for member in members if member.name == relative]
                if (
                    len(found) != 1
                    or not found[0].isreg()
                    or not 0 < found[0].size <= ENGINE_FILE_LIMIT
                ):
                    raise InstallRefusal("install_archive_member_invalid")
                member = archive.extractfile(found[0])
                if member is None:
                    raise InstallRefusal("install_archive_member_invalid")
                files[relative] = member.read(ENGINE_FILE_LIMIT + 1)
    except tarfile.TarError:
        raise InstallRefusal("install_archive_invalid") from None
    return files


def _root_directory(path: Path) -> None:
    info = os.lstat(path)
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != _ROOT_UID
        or info.st_mode & 0o022
    ):
        raise InstallRefusal("install_destination_unsafe")


def _ancestors(root: Path, relative: str) -> None:
    current = root
    _root_directory(current)
    for part in Path(relative).parts:
        current = current / part
        _root_directory(current)


def _write(path: Path, content: bytes, chown: Chown) -> None:
    fd = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o444,
    )
    try:
        os.write(fd, content)
        os.fchmod(fd, 0o444)
        chown(fd, 0, 0)
        os.fsync(fd)
    finally:
        os.close(fd)


def read_tree(destination: Path) -> dict[str, bytes]:
    """Return every file of an installed tree, or refuse one that root did not write alone."""
    files: dict[str, bytes] = {}
    for path in (destination, *destination.rglob("*")):
        info = os.lstat(path)
        if stat.S_ISDIR(info.st_mode):
            # The engine runs as uid 1000: it must be able to enter every folder.
            if (
                info.st_uid != _ROOT_UID
                or info.st_mode & 0o022
                or info.st_mode & 0o555 != 0o555
            ):
                raise InstallRefusal("install_engine_unsafe")
            continue
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != _ROOT_UID
            or stat.S_IMODE(info.st_mode) != 0o444
            or info.st_nlink != 1
            or info.st_size > ENGINE_FILE_LIMIT
        ):
            raise InstallRefusal("install_engine_unsafe")
        files[path.relative_to(destination).as_posix()] = path.read_bytes()
    return files


def _same_tree(destination: Path, files: dict[str, bytes]) -> bool:
    try:
        return read_tree(destination) == files
    except InstallRefusal:
        return False


def write_tree(staging: Path, files: dict[str, bytes], chown: Chown) -> None:
    """Fill an empty private folder, then open it for reading. The caller renames it."""
    for relative, content in files.items():
        target = staging / relative
        for directory in reversed(target.relative_to(staging).parents[:-1]):
            folder = staging / directory
            if not folder.exists():
                folder.mkdir(mode=0o755)
                chown(str(folder), 0, 0)
        _write(target, content, chown)
    # Root-owned install directory: traversable and readable, writable by root only.
    os.chmod(staging, 0o755)  # fmt: skip  # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions
    chown(str(staging), 0, 0)


def install_tree(root: Path, files: dict[str, bytes], chown: Chown) -> bool:
    """Place the tree atomically; True when installed now, False when already identical."""
    parent = root / Path(ENGINE_ROOT).parent
    destination = root / ENGINE_ROOT
    _ancestors(root, Path(ENGINE_ROOT).parent.as_posix())
    try:
        os.lstat(destination)
    except FileNotFoundError:
        pass
    else:
        _root_directory(destination)
        if not _same_tree(destination, files):
            raise InstallRefusal("install_engine_differs")
        return False
    staging = Path(tempfile.mkdtemp(prefix=".popcorntv-", dir=parent))
    try:
        write_tree(staging, files, chown)
        os.rename(staging, destination)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return True


def install_units(
    root: Path,
    generation: str,
    package: dict[str, object],
    files: dict[str, bytes],
    chown: Chown,
) -> None:
    """Check everything first, then create the helper and unit files exclusively."""
    entries = package.get("files")
    if (
        package.get("generation") != generation
        or package.get("kind") != "popcorntv-lifetime-service-package-v2"
        or not isinstance(entries, list)
    ):
        raise InstallRefusal("install_package_unavailable")
    engine: dict[str, bytes] = {}
    units: list[tuple[str, bytes]] = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("mode") != "0444":
            raise InstallRefusal("install_package_unavailable")
        path, content = entry.get("path"), entry.get("content")
        if not isinstance(path, str) or not isinstance(content, str):
            raise InstallRefusal("install_package_unavailable")
        if path.startswith(ENGINE_ROOT + "/"):
            engine[path.removeprefix(ENGINE_ROOT + "/")] = content.encode()
        elif path.startswith(UNIT_ROOTS) and ".." not in Path(path).parts:
            units.append((path, content.encode()))
        else:
            raise InstallRefusal("install_package_unavailable")
    if engine != files:
        raise InstallRefusal("install_package_mismatch")
    pending: list[tuple[str, bytes]] = []
    for path, content in units:
        try:
            existing = os.lstat(root / path)
        except FileNotFoundError:
            pending.append((path, content))
            continue
        # One helper serves every generation; an identical root-owned copy is kept.
        if not (
            path.startswith(UNIT_ROOTS[1])
            and stat.S_ISREG(existing.st_mode)
            and existing.st_uid == _ROOT_UID
            and stat.S_IMODE(existing.st_mode) == 0o444
            and (root / path).read_bytes() == content
        ):
            raise InstallRefusal("install_unit_exists")
    for path, content in pending:
        _ancestors(root, Path(path).parts[0])
        for directory in reversed(Path(path).parents[:-1]):
            folder = root / directory
            if not folder.exists():
                folder.mkdir(mode=0o755)
                chown(str(folder), 0, 0)
            _root_directory(folder)
        _write(root / path, content, chown)


@exact_modes()
def install(
    root: Path,
    archive: Path,
    digest: str,
    generation: str,
    *,
    build: Build = build_installed,
    chown: Chown | None = None,
    euid: Callable[[], int] = lambda: os.geteuid(),
) -> dict[str, object]:
    """Install the tree and one generation's units; return the digest to configure."""
    chown = chown or _chown
    if euid() != 0:
        raise InstallRefusal("install_root_required")
    files = read_archive(archive, digest)
    installed = install_tree(root, files, chown)
    package = build(root, generation)
    install_units(root, generation, package, files, chown)
    value = package.get("package_digest")
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise InstallRefusal("install_package_unavailable")
    return {
        "generation": generation,
        "package_digest": value,
        "engine_installed": installed,
        "next": "systemctl daemon-reload",
    }


def main(argv: Sequence[str], *, root: Path = Path("/")) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--generation", required=True)
    try:
        args = parser.parse_args(list(argv))
    except SystemExit:
        return 2
    if (
        re.fullmatch(r"[0-9a-f]{64}", args.sha256) is None
        or re.fullmatch(r"[0-9a-f]{32}", args.generation) is None
    ):
        print(json.dumps({"refused": "install_arguments_invalid"}))
        return 2
    try:
        result = install(root, args.archive, args.sha256, args.generation)
    except InstallRefusal as error:
        print(json.dumps({"refused": str(error)}))
        return 1
    except (OSError, ValueError, subprocess.SubprocessError):
        print(json.dumps({"refused": "install_unavailable"}))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
