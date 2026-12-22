"""Preserve an exact private client-state directory without overwriting or reading its contents."""

from __future__ import annotations

import ctypes
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from retrieval_config import Refusal


def _private(info: os.stat_result, device: int) -> tuple[int, int]:
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
        or info.st_dev != device
    ):
        raise Refusal("retirement_config_unsafe")
    return info.st_dev, info.st_ino


@contextmanager
def _root(root: Path) -> Iterator[int]:
    if root.absolute() != root.resolve():
        raise Refusal("retirement_root_changed")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        _private(info, info.st_dev)
        yield fd
        current = root.lstat()
        if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
            raise Refusal("retirement_root_changed")
    finally:
        os.close(fd)


def _entry(fd: int, name: str) -> tuple[int, int] | None:
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    return _private(info, os.fstat(fd).st_dev)


def configuration_identity(root: Path) -> tuple[int, int]:
    """Capture the private same-device config identity before its tracked client can start."""
    with _root(root) as fd:
        result = _entry(fd, "config")
        if result is None:
            raise Refusal("retirement_config_missing")
        return result


def _name(client: str) -> str:
    if not isinstance(client, str) or re.fullmatch(r"[0-9a-f]{64}", client) is None:
        raise Refusal("retirement_client_invalid")
    return "retired-config-" + client


def _rename(fd: int, target: str) -> None:
    # Linux/glibc renameat2 with RENAME_NOREPLACE, never copy/delete or overwrite fallback.
    try:
        function = ctypes.CDLL(None, use_errno=True).renameat2
    except AttributeError:
        raise Refusal("retirement_atomic_archive_unavailable") from None
    function.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    function.restype = ctypes.c_int
    result: object = function(fd, b"config", fd, target.encode("ascii"), 1)
    if type(result) is not int or result != 0:
        raise Refusal("retirement_archive_unconfirmed")


def _observed(fd: int, target: str, expected: tuple[int, int]) -> None:
    if _entry(fd, "config") is not None or _entry(fd, target) != expected:
        raise Refusal("retirement_archive_changed")


def observe_archived_configuration(
    root: Path, client: str, expected: tuple[int, int]
) -> None:
    """Require positive original-inode archive plus absent source under the caller-held lock."""
    with _root(root) as fd:
        _observed(fd, _name(client), expected)


def archive_configuration(root: Path, client: str, expected: tuple[int, int]) -> None:
    """Move only after durable intent and qualified writer retirement under a held lock.

    The caller must independently exclude other writers, aliases and provisioning. Interrupted
    movement is recovered from exact endpoint identities, never absence or a partial copy.
    """
    target = _name(client)
    with _root(root) as fd:
        source, archived = _entry(fd, "config"), _entry(fd, target)
        if source == expected and archived is None:
            _rename(fd, target)
        elif source is not None or archived != expected:
            raise Refusal("retirement_archive_changed")
        _observed(fd, target, expected)
        os.fsync(fd)
        _observed(fd, target, expected)
