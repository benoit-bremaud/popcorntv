"""Read accepted application source/pin state against actual cache descriptors, never request proofs."""

from __future__ import annotations

import ctypes
import os
import re
import sqlite3
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding
from retrieval_registration import _record, _uuid
from retrieval_relocation import RelocationDestination
from retrieval_view import _json

DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK
FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
MAX_DATABASE_BYTES = 2 * 1024**3
# A server that opens or closes its database locks it for a moment.
LEDGER_WAIT = 0.25


class _Timestamp(ctypes.Structure):
    _fields_ = [
        ("seconds", ctypes.c_int64),
        ("nanos", ctypes.c_uint32),
        ("reserved", ctypes.c_int32),
    ]


class _Statx(ctypes.Structure):
    # Linux's fixed 256-byte ABI: retain reserved/new fields without interpreting them.
    _fields_ = [
        ("mask", ctypes.c_uint32),
        ("block_size", ctypes.c_uint32),
        ("attributes", ctypes.c_uint64),
        ("links", ctypes.c_uint32),
        ("uid", ctypes.c_uint32),
        ("gid", ctypes.c_uint32),
        ("mode", ctypes.c_uint16),
        ("reserved", ctypes.c_uint16),
        ("inode", ctypes.c_uint64),
        ("size", ctypes.c_uint64),
        ("blocks", ctypes.c_uint64),
        ("attributes_mask", ctypes.c_uint64),
        ("access", _Timestamp),
        ("birth", _Timestamp),
        ("change", _Timestamp),
        ("modify", _Timestamp),
        ("rdev_major", ctypes.c_uint32),
        ("rdev_minor", ctypes.c_uint32),
        ("dev_major", ctypes.c_uint32),
        ("dev_minor", ctypes.c_uint32),
        ("tail", ctypes.c_ubyte * 112),
    ]


def descriptor_birth_ns(fd: int) -> int:
    """Require actual Linux birth time for an already open descriptor; no ctime fallback."""
    if ctypes.sizeof(_Statx) != 256 or _Statx.birth.offset != 80:
        raise Refusal("source_pin_statx_unavailable")
    try:
        library = ctypes.CDLL(None, use_errno=True)
        call = library.statx
        call.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.POINTER(_Statx),
        ]
        call.restype = ctypes.c_int
        value = _Statx()
        if call(fd, b"", 0x1000, 0xFFF, ctypes.byref(value)) != 0:
            raise Refusal("source_pin_statx_unavailable")
    except (AttributeError, OSError):
        raise Refusal("source_pin_statx_unavailable") from None
    info = os.fstat(fd)
    if (
        value.mask & 0x900 != 0x900
        or (value.dev_major, value.dev_minor, value.inode)
        != (os.major(info.st_dev), os.minor(info.st_dev), info.st_ino)
        or value.birth.seconds <= 0
        or not 0 <= value.birth.nanos < 1_000_000_000
    ):
        raise Refusal("source_pin_birth_unavailable")
    return int(value.birth.seconds) * 1_000_000_000 + int(value.birth.nanos)


@dataclass(frozen=True, repr=False)
class SourcePinObservation:
    """Instant source/object/deletion-barrier observation, never quota or continuous lease authority."""

    binding: DispatchBinding
    destination: RelocationDestination
    observed_at_ms: int
    epoch: str
    pins: tuple[str, ...]
    writer_token: str
    root_device: int
    root_inode: int
    reserved_bytes: int


@contextmanager
def _directory(path: Path) -> Iterator[int]:
    if not path.is_absolute() or path != Path(os.path.normpath(path)):
        raise Refusal("source_pin_path_invalid")
    with ExitStack() as stack:
        fd = os.open("/", DIRECTORY)
        stack.callback(os.close, fd)
        for part in path.parts[1:]:
            fd = os.open(part, DIRECTORY, dir_fd=fd)
            stack.callback(os.close, fd)
        yield fd


def _private(info: os.stat_result, directory: bool) -> None:
    if (
        info.st_uid != 1000
        or stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600)
        or (
            not stat.S_ISDIR(info.st_mode)
            if directory
            else not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
        )
    ):
        raise Refusal("source_pin_object_unsafe")


class SourcePinInspector:
    """Inspect fixed operator-configured paths, without application mutations, schema migration or startup activation."""

    def __init__(
        self,
        root: Path,
        database: Path,
        *,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if (
            not root.is_absolute()
            or not database.is_absolute()
            or database.name in {"", ".", ".."}
        ):
            raise Refusal("source_pin_path_invalid")
        self._root, self._database, self._now, self._clock = (
            root,
            database,
            now,
            monotonic,
        )
        self._pid = os.getpid()

    @property
    def application_database(self) -> Path:
        """Fixed operator path shared by qualified readers; never supplied by a socket request."""
        return self._database

    @property
    def installation_root(self) -> Path:
        return self._root

    def _budget(self, deadline: float) -> None:
        if self._pid != os.getpid() or self._clock() >= deadline:
            raise Refusal("source_pin_deadline")

    def _snapshot(
        self,
        parent: int,
        expected: os.stat_result,
        binding: DispatchBinding,
        destination: RelocationDestination,
        deadline: float,
    ) -> tuple[str, str, tuple[str, ...], str, int]:
        self._budget(deadline)
        # Do not use immutable=1: the live WAL and recent unpin/epoch updates must be visible.
        with closing(
            sqlite3.connect(
                self._database.as_uri() + "?mode=ro",
                uri=True,
                timeout=LEDGER_WAIT,
                isolation_level=None,
            )
        ) as db:
            steps = 0

            def bounded() -> int:
                nonlocal steps
                steps += 1
                return int(steps > 500 or self._clock() >= deadline)

            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 64 * 1024)
            db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 16 * 1024)
            db.set_progress_handler(bounded, 1000)
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA mmap_size=0")
            db.execute("BEGIN")
            current = os.stat(self._database.name, dir_fd=parent, follow_symlinks=False)
            _private(current, False)
            if (current.st_dev, current.st_ino) != (expected.st_dev, expected.st_ino):
                raise Refusal("source_pin_database_changed")
            row = db.execute(
                """SELECT g.attempt_id,g.backend,g.upstream_reference,g.source_id,
                g.layout_fingerprint,g.expected_bytes,g.reserved_bytes,g.cache_object,
                g.reconciled_epoch,r.epoch,a.state,a.backend,a.upstream_reference,
                s.reference,s.source_id,s.source_name,s.expected_bytes,s.layout_fingerprint,
                s.installation_id,s.client_id,s.namespace_id,s.storage_id,s.dispatched_at_ms
                FROM retrieval_cache_generations g
                JOIN preparation_attempts a ON a.id=g.attempt_id
                JOIN retrieval_registrations s ON s.attempt_id=a.id
                JOIN retrieval_cache_runtime r ON r.id=1 WHERE g.id=?""",
                (destination.generation_id,),
            ).fetchone()
            if row is None or len(row) != 23:
                raise Refusal("source_pin_source_unavailable")
            expected_fields = (
                binding.attempt_id,
                "qbittorrent",
                binding.reference,
                binding.source_id,
                binding.layout_fingerprint,
                binding.expected_bytes,
            )
            if (
                tuple(row[:6]) != expected_fields
                or type(row[5]) is not int
                or type(row[6]) is not int
                or not binding.expected_bytes <= row[6] <= 9007199254740991
                or not isinstance(row[7], str)
                or len(row[7]) > 4096
                or not isinstance(row[8], str)
                or row[8] != row[9]
                or tuple(row[10:22])
                != (
                    "accepted",
                    "qbittorrent",
                    binding.reference,
                    binding.reference,
                    binding.source_id,
                    binding.source_name,
                    binding.expected_bytes,
                    binding.layout_fingerprint,
                    binding.installation_id,
                    binding.client_id,
                    binding.namespace_id,
                    binding.storage_id,
                )
                or type(row[16]) is not int
                or type(row[22]) is not int
                or not 0 <= row[22] <= self._now()
            ):
                raise Refusal("source_pin_source_changed")
            epoch: str = row[8]
            _uuid(epoch)
            if (
                db.execute("SELECT 1 FROM retrieval_cache_eviction LIMIT 1").fetchone()
                is not None
            ):
                raise Refusal("source_pin_eviction_pending")
            pins = db.execute(
                "SELECT token FROM retrieval_cache_pins WHERE generation_id=? ORDER BY token LIMIT 129",
                (destination.generation_id,),
            ).fetchall()
            if len(pins) > 128:
                raise Refusal("source_pin_barrier_unavailable")
            tokens: tuple[str, ...] = tuple(item[0] for item in pins)
            for token in tokens:
                _uuid(token)
            if len(set(tokens)) != len(tokens):
                raise Refusal("source_pin_barrier_unavailable")
            writer = db.execute(
                "SELECT token FROM retrieval_cache_writers WHERE generation_id=?",
                (destination.generation_id,),
            ).fetchone()
            if writer is None or not isinstance(writer[0], str):
                raise Refusal("source_pin_writer_unavailable")
            _uuid(writer[0])
            self._budget(deadline)
            return epoch, row[7], tokens, writer[0], row[6]

    def observe_locked(
        self, binding: DispatchBinding, destination: RelocationDestination
    ) -> SourcePinObservation:
        """Use under the native lifecycle lock; callers must retain their operation pin through drain."""
        binding.validate()
        destination.encode()
        stamp, deadline = self._now(), self._clock() + 2
        if (
            os.getuid() != 1000
            or os.geteuid() != 1000
            or type(stamp) is not int
            or not 0 <= stamp <= 9007199254740991
            or destination.generation_id == binding.attempt_id
        ):
            raise Refusal("source_pin_scope_invalid")
        try:
            with (
                _directory(self._database.parent) as db_parent,
                _directory(self._root) as root,
            ):
                _private(os.fstat(db_parent), True)
                _private(os.fstat(root), True)
                with ExitStack() as stack:
                    database = os.open(self._database.name, FILE, dir_fd=db_parent)
                    stack.callback(os.close, database)
                    original = os.fstat(database)
                    _private(original, False)
                    if not 1 <= original.st_size <= MAX_DATABASE_BYTES:
                        raise Refusal("source_pin_database_budget")
                    # Reject an aliased parent before SQLite performs its own pathname open.
                    if self._database.parent.resolve() != self._database.parent:
                        raise Refusal("source_pin_path_invalid")
                    first = self._snapshot(
                        db_parent, original, binding, destination, deadline
                    )
                    identity = _record(_json(first[1]))
                    if set(identity) != {
                        "device",
                        "inode",
                        "birthtimeNs",
                        "directoryInode",
                        "directoryBirthtimeNs",
                    } or any(
                        not isinstance(value, str)
                        or re.fullmatch(r"[1-9][0-9]{0,20}", value) is None
                        for value in identity.values()
                    ):
                        raise Refusal("source_pin_identity_invalid")
                    transfer = os.open("transfer", DIRECTORY, dir_fd=root)
                    stack.callback(os.close, transfer)
                    _private(os.fstat(transfer), True)
                    downloads = os.open("downloads", DIRECTORY, dir_fd=transfer)
                    stack.callback(os.close, downloads)
                    folder = os.open(
                        destination.generation_id, DIRECTORY, dir_fd=downloads
                    )
                    stack.callback(os.close, folder)
                    payload = os.open("payload", FILE, dir_fd=folder)
                    stack.callback(os.close, payload)
                    for fd in (downloads, folder):
                        _private(os.fstat(fd), True)
                    info, directory = os.fstat(payload), os.fstat(folder)
                    _private(info, False)
                    if (
                        (info.st_dev, info.st_ino, directory.st_ino)
                        != (
                            destination.device,
                            destination.inode,
                            destination.directory_inode,
                        )
                        or info.st_dev != directory.st_dev
                        or info.st_dev != os.fstat(root).st_dev
                        or not 0 <= info.st_size <= binding.expected_bytes
                        or identity
                        != {
                            "device": str(info.st_dev),
                            "inode": str(info.st_ino),
                            "birthtimeNs": str(descriptor_birth_ns(payload)),
                            "directoryInode": str(directory.st_ino),
                            "directoryBirthtimeNs": str(descriptor_birth_ns(folder)),
                        }
                    ):
                        raise Refusal("source_pin_payload_changed")
                    # New SQLite connection observes unpin/epoch changes during filesystem inspection.
                    second = self._snapshot(
                        db_parent, original, binding, destination, deadline
                    )
                    if (first[0], first[1], first[3], first[4]) != (
                        second[0],
                        second[1],
                        second[3],
                        second[4],
                    ):
                        raise Refusal("source_pin_snapshot_changed")
                    for parent, name, descriptor in (
                        (root, "transfer", transfer),
                        (transfer, "downloads", downloads),
                        (downloads, destination.generation_id, folder),
                        (folder, "payload", payload),
                    ):
                        named, opened = (
                            os.stat(name, dir_fd=parent, follow_symlinks=False),
                            os.fstat(descriptor),
                        )
                        _private(opened, descriptor != payload)
                        if (named.st_dev, named.st_ino) != (
                            opened.st_dev,
                            opened.st_ino,
                        ):
                            raise Refusal("source_pin_payload_changed")
                    with (
                        _directory(self._root) as current_root,
                        _directory(self._database.parent) as current_parent,
                    ):
                        for first_fd, last_fd in (
                            (root, current_root),
                            (db_parent, current_parent),
                        ):
                            old, new = os.fstat(first_fd), os.fstat(last_fd)
                            _private(new, True)
                            if (old.st_dev, old.st_ino) != (new.st_dev, new.st_ino):
                                raise Refusal("source_pin_path_changed")
                        current_database = os.stat(
                            self._database.name,
                            dir_fd=current_parent,
                            follow_symlinks=False,
                        )
                        _private(current_database, False)
                        if (current_database.st_dev, current_database.st_ino) != (
                            original.st_dev,
                            original.st_ino,
                        ):
                            raise Refusal("source_pin_database_changed")
                    if not 0 <= os.fstat(payload).st_size <= binding.expected_bytes:
                        raise Refusal("source_pin_payload_changed")
                    self._budget(deadline)
                    if not stamp <= self._now() <= stamp + 2000:
                        raise Refusal("source_pin_deadline")
                    return SourcePinObservation(
                        binding,
                        destination,
                        stamp,
                        first[0],
                        second[2],
                        first[3],
                        os.fstat(downloads).st_dev,
                        os.fstat(downloads).st_ino,
                        first[4],
                    )
        except (OSError, sqlite3.Error, ValueError, UnicodeError, TypeError, KeyError):
            raise Refusal("source_pin_unavailable") from None
