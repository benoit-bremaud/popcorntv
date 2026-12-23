"""Switch the dedicated storage between its installation and runtime mounts (#564).

Installation: one writable mount, without submounts. Runtime: the same mount read-only for this
host, with the fixed self-binds left writable. The filesystem itself stays writable. Every step
is safe to repeat, so an interrupted change is finished by running the same command again.
"""

from __future__ import annotations

import subprocess
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from retrieval_config import RUNTIME_WRITABLE_ROOTS, Refusal

FLAGS = "nosuid,nodev,noexec"
Mount = Callable[[list[str]], None]
Mounted = Callable[[], list[Path]]


def _run(arguments: list[str]) -> None:
    try:
        subprocess.run(
            arguments,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        raise Refusal("session_layout_unconfirmed") from None


def mount_points(proc: Path = Path("/proc")) -> list[Path]:
    """List every mount of this namespace; a hidden or doubled mount appears twice."""
    rows = (proc / "self/mountinfo").read_text("utf-8").splitlines()
    return [Path(row.split(" ")[4]) for row in rows]


def _binds(storage: Path) -> list[Path]:
    return [storage / root[1:] for root in sorted(RUNTIME_WRITABLE_ROOTS)]


def _submounts(storage: Path, mounted: Mounted) -> list[Path]:
    """Refuse a path that needs escaping, any foreign submount and any stacked mount."""
    text = str(storage)
    if (
        not storage.is_absolute()
        or storage != storage.resolve()
        or any(character in text for character in " \t\n\\$,")
    ):
        raise Refusal("session_storage_invalid")
    found = mounted()
    inside = [path for path in found if storage in path.parents]
    if (
        found.count(storage) != 1
        or len(set(inside)) != len(inside)
        or not set(inside) <= set(_binds(storage))
    ):
        raise Refusal("session_layout_foreign")
    return inside


def _remount(run: Mount, path: Path, access: str) -> None:
    run(["mount", "-o", f"remount,bind,{access},{FLAGS}", str(path)])


def _bind(path: Path, run: Mount, mounted: Mounted) -> None:
    """Bind a path onto itself, never through a link of the uid 1000 owner."""
    if path != path.resolve():
        raise Refusal("session_layout_unsafe")
    before = Counter(mounted())
    run(["mount", "--bind", str(path), str(path)])
    added = list((Counter(mounted()) - before).elements())
    if added != [path]:
        # The path changed under the command: undo exactly what it did.
        for found in added:
            run(["umount", str(found)])
        raise Refusal("session_layout_unconfirmed")


def apply_runtime_layout(
    storage: Path, *, run: Mount = _run, mounted: Mounted = mount_points
) -> None:
    """Keep only the self-binds writable. The caller checks the result with `check_layout`."""
    present = _submounts(storage, mounted)
    for path in _binds(storage):
        if path not in present:
            _bind(path, run, mounted)
        run(["mount", "--make-private", str(path)])
        # The parent turns read-only last, so an interruption never blocks the journal.
        _remount(run, path, "rw")
    _remount(run, storage, "ro")
    if len(_submounts(storage, mounted)) != len(_binds(storage)):
        raise Refusal("session_layout_unconfirmed")


def apply_installation_layout(
    storage: Path, *, run: Mount = _run, mounted: Mounted = mount_points
) -> None:
    """Remove the self-binds, then make the mount writable again. A busy bind is a refusal."""
    for path in reversed(_submounts(storage, mounted)):
        run(["umount", str(path)])
    _remount(run, storage, "rw")
    if _submounts(storage, mounted):
        raise Refusal("session_layout_unconfirmed")
