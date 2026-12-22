"""Interpret complete Linux mount snapshots without filesystem or process access."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

from retrieval_config import Refusal

MAX_MOUNTS = 512


def _path(raw: str) -> str:
    # mountinfo escapes exactly these characters, including backslash itself.
    replacements = {"040": " ", "011": "\t", "012": "\n", "134": "\\"}
    if re.search(r"\\(?!040|011|012|134)", raw):
        raise Refusal("view_mount_invalid")
    value = re.sub(r"\\(040|011|012|134)", lambda match: replacements[match[1]], raw)
    if (
        not value.startswith("/")
        or value.startswith("//")
        or str(PurePosixPath(value)) != value
        or ".." in PurePosixPath(value).parts
    ):
        raise Refusal("view_mount_invalid")
    return value


def _overlaps(left: str, right: str) -> bool:
    first, second = PurePosixPath(left), PurePosixPath(right)
    return first == second or first in second.parents or second in first.parents


@dataclass(frozen=True)
class _Mount:
    identifier: int
    device: str
    root: str
    target: str
    options: frozenset[str]
    filesystem: str
    optional_fields: bool


def _mounts(raw: str) -> list[_Mount]:
    """Validate the entire snapshot before interpreting any mount as read-only."""
    lines = raw.splitlines()
    if not 1 <= len(lines) <= MAX_MOUNTS:
        raise Refusal("view_mount_budget")
    identifiers: set[int] = set()
    mounts: list[_Mount] = []
    for line in lines:
        columns = line.split(" ")
        if "-" not in columns:
            raise Refusal("view_mount_invalid")
        separator = columns.index("-")
        if (
            separator < 6
            or len(columns) != separator + 4
            or any(not part for part in columns)
        ):
            raise Refusal("view_mount_invalid")
        if (
            any(re.fullmatch(r"[1-9][0-9]*", value) is None for value in columns[:2])
            or re.fullmatch(r"[0-9]+:[0-9]+", columns[2]) is None
        ):
            raise Refusal("view_mount_invalid")
        identifier = int(columns[0])
        if identifier in identifiers:
            raise Refusal("view_mount_invalid")
        identifiers.add(identifier)
        root, target = _path(columns[3]), _path(columns[4])
        options = columns[5].split(",")
        if (
            any(not option for option in options)
            or len(set(options)) != len(options)
            or ("ro" in options) == ("rw" in options)
        ):
            raise Refusal("view_mount_invalid")
        mounts.append(
            _Mount(
                identifier,
                columns[2],
                root,
                target,
                frozenset(options),
                columns[separator + 1],
                separator > 6,
            )
        )
    return mounts


_DOWNLOADS = "/retrieval/transfer/downloads"


def payload_access(raw: str, device: int) -> Literal["absent", "ro", "rw"]:
    """Include writable aliases of the payload, its ancestors and its descendants.

    Any host process is scanned, so a line on another device is skipped unparsed (a
    `//deleted` root or a long table elsewhere must not block retrieval). A payload-device
    line that cannot be read counts as writable, the safe answer.
    """
    expected = f"{os.major(device)}:{os.minor(device)}"
    lines = raw.splitlines()
    if not lines:
        return "rw"
    access: Literal["absent", "ro", "rw"] = "absent"
    identifiers: set[str] = set()
    for line in lines:
        columns = line.split(" ")
        if (
            len(columns) < 3
            or columns[0] in identifiers
            or re.fullmatch(r"[0-9]+:[0-9]+", columns[2]) is None
        ):
            return "rw"
        identifiers.add(columns[0])
        if columns[2] != expected:
            continue
        try:
            (mount,) = _mounts(line)
        except Refusal:
            return "rw"
        if _overlaps(mount.root, _DOWNLOADS):
            if "rw" in mount.options:
                return "rw"
            access = "ro"
    return access


def verify_payload_mounts(
    raw: str, device: int, *, client: bool, writable: bool = False
) -> int:
    """Require the requested private kernel phase with no alternate payload-tree exposure."""
    if type(writable) is not bool or (writable and not client):
        raise Refusal("view_mount_phase_invalid")
    expected_device = f"{os.major(device)}:{os.minor(device)}"
    expected_root = _DOWNLOADS
    found: list[int] = []
    roots = 0
    for mount in _mounts(raw):
        root, target, options = mount.root, mount.target, mount.options
        payload_target = target == "/data" or target.startswith("/data/")
        alias = mount.device == expected_device and _overlaps(
            root, "/retrieval/transfer"
        )
        if payload_target or alias:
            if (
                not client
                or target != "/data"
                or root != expected_root
                or mount.device != expected_device
                or mount.filesystem not in ("ext4", "xfs")
            ):
                raise Refusal("view_payload_alias_or_submount")
            if (
                not {"rw" if writable else "ro", "nosuid", "nodev", "noexec"}.issubset(
                    options
                )
                or mount.optional_fields
            ):
                raise Refusal(
                    "view_payload_not_private_writable"
                    if writable
                    else "view_payload_not_private_readonly"
                )
            found.append(mount.identifier)
        if target == "/":
            roots += 1
            if "ro" not in options:
                raise Refusal("view_root_writable")
    if roots != 1:
        raise Refusal("view_root_mount_missing_or_stacked")
    if client and len(found) != 1:
        raise Refusal("view_payload_mount_missing_or_stacked")
    return found[0] if client else 0
