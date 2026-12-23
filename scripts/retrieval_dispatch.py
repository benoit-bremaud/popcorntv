"""Persist operator registration uncertainty without guessing that a crashed writer settled."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import UUID

from local_retrieval import installation_manifest, locked
from retrieval_client import PrivateClientSession, RegistrationWireReceipt
from retrieval_config import Refusal

JOURNAL_DIRECTORY = "dispatch"
DATABASE = "state.sqlite3"
MAX_DATABASE_BYTES = 10 * 1024 * 1024
MAX_PAGES = MAX_DATABASE_BYTES // 4096
TEXT_FIELDS = (
    "installation_id",
    "client_id",
    "namespace_id",
    "storage_id",
    "attempt_id",
    "source_id",
    "source_name",
    "reference",
    "layout_fingerprint",
    "metainfo_digest",
)


@dataclass(frozen=True, repr=False)
class DispatchBinding:
    """Exact private registration identity; no credential or torrent bytes are persisted."""

    installation_id: str
    client_id: str
    namespace_id: str
    storage_id: str
    attempt_id: str
    source_id: str
    source_name: str
    reference: str
    layout_fingerprint: str
    metainfo_digest: str
    expected_bytes: int

    def validate(self) -> None:
        """Reject foreign namespaces and malformed identities before any file or client mutation."""
        if any(
            not isinstance(getattr(self, name), str) or len(getattr(self, name)) > 512
            for name in TEXT_FIELDS
        ):
            raise Refusal("dispatch_binding_invalid")
        try:
            for name in TEXT_FIELDS:
                getattr(self, name).encode("utf-8")
            storage = str(UUID(self.storage_id))
            attempt = UUID(self.attempt_id)
            source_size = len(self.source_name.encode("utf-8"))
        except (ValueError, UnicodeError):
            raise Refusal("dispatch_binding_invalid") from None
        if (
            re.fullmatch(r"[0-9a-f]{16}", self.installation_id) is None
            or re.fullmatch(r"[0-9a-f]{64}", self.client_id) is None
            or storage != self.storage_id
            or str(attempt) != self.attempt_id
            or attempt.version != 4
            or re.fullmatch(r"[0-9a-f]{40}", self.reference) is None
            or any(
                re.fullmatch(r"[0-9a-f]{64}", value) is None
                for value in (self.layout_fingerprint, self.metainfo_digest)
            )
            or not 1 <= len(self.namespace_id) <= 128
            or not 1 <= len(self.source_id) <= 256
            or not 1 <= source_size <= 255
            or self.source_name in (".", "..")
            or any(char in self.source_name for char in "/\\:")
            or any(
                ord(char) < 32 or 127 <= ord(char) <= 159
                for value in (self.namespace_id, self.source_id, self.source_name)
                for char in value
            )
            or type(self.expected_bytes) is not int
            or not 1 <= self.expected_bytes <= 9007199254740991
        ):
            raise Refusal("dispatch_binding_invalid")

    def encode(self) -> str:
        """Canonical private binding, independent of dictionary order or caller mutation."""
        self.validate()
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True, repr=False)
class DispatchReceipt:
    """Completed operator dispatch only; live transfer and payload proofs remain separate."""

    binding: DispatchBinding
    observed_at_ms: int


class RegistrationDispatch:
    """Narrow one-shot writes; retained or inherited capabilities become unusable."""

    def __init__(
        self, binding: DispatchBinding, authorized: Callable[[], bool]
    ) -> None:
        self._binding = binding
        self._authorized = authorized
        self._pid = os.getpid()
        self._active = True
        self._attempts = 0
        self._successful = 0
        self._excluded = False
        self._inflight = False
        self._unused_permit = False
        self._token: object | None = None
        self._permit_lock = threading.Lock()
        self._write_lock = threading.Lock()

    def add(self, client: PrivateClientSession, metainfo: bytes) -> None:
        """Dispatch the bound admitted bytes once; an unsuccessful attempt cannot be retried."""
        permit = self._enter(client, 0)
        try:
            if (
                type(metainfo) is not bytes
                or hashlib.sha256(metainfo).hexdigest() != self._binding.metainfo_digest
            ):
                raise Refusal("dispatch_metainfo_mismatch")
            receipt = client.add_stopped(
                self._binding.attempt_id,
                metainfo,
                permit,
                reference=self._binding.reference,
            )
            self._confirm(
                receipt,
                "add",
                self._binding.attempt_id,
                self._binding.metainfo_digest,
                permit,
            )
        finally:
            self._finish_operation()

    def exclude(self, client: PrivateClientSession, indices: tuple[int, ...]) -> None:
        """Allow one stopped priority change between add and rename."""
        permit = self._enter(client, 1)
        try:
            if self._successful != 1 or not self._binding.source_name.endswith(".mp4"):
                raise Refusal("dispatch_sequence_invalid")
            receipt = client.exclude_registration_files(
                self._binding.reference, indices, permit
            )
            self._confirm(
                receipt,
                "exclude",
                self._binding.reference,
                "|".join(map(str, indices)),
                permit,
            )
            self._excluded = True
        finally:
            self._finish_operation()

    def rename(self, client: PrivateClientSession) -> None:
        """Map the bound source basename to payload once after successful stopped add."""
        position = 2 if self._excluded else 1
        permit = self._enter(client, position)
        try:
            if self._successful != position or self._binding.source_name == "payload":
                raise Refusal("dispatch_sequence_invalid")
            receipt = client.rename_registration_file(
                self._binding.reference, self._binding.source_name, permit
            )
            self._confirm(
                receipt,
                "rename",
                self._binding.reference,
                self._binding.source_name,
                permit,
            )
        finally:
            self._finish_operation()

    def revoke(self) -> None:
        """Withdraw every future use, including callbacks retained after an uncertain result."""
        with self._permit_lock:
            self._active = False
            self._unused_permit = False
            self._token = None

    def seal(self) -> None:
        """Revoke before readback; normal callback return alone does not establish success."""
        self.revoke()
        if os.getpid() != self._pid:
            raise Refusal("dispatch_capability_unavailable")
        if not self._write_lock.acquire(blocking=False):
            raise Refusal("dispatch_foreground_unconfirmed")
        expected = (
            1 if self._binding.source_name == "payload" else 2 + int(self._excluded)
        )
        try:
            if (
                self._inflight
                or self._successful != expected
                or self._attempts != expected
            ):
                raise Refusal("dispatch_foreground_unconfirmed")
        finally:
            self._write_lock.release()

    def _enter(self, client: PrivateClientSession, position: int) -> Callable[[], bool]:
        if not self._write_lock.acquire(blocking=False):
            raise Refusal("dispatch_capability_unavailable")
        with self._permit_lock:
            if (
                not self._active
                or os.getpid() != self._pid
                or self._inflight
                or self._attempts != position
                or client.container_id != self._binding.client_id
            ):
                self._write_lock.release()
                raise Refusal("dispatch_capability_unavailable")
            self._attempts += 1
            self._inflight = True
            self._unused_permit = True
            token = object()
            self._token = token
        return lambda: self._permit(token)

    def _permit(self, token: object) -> bool:
        # Consume under a short lock before calling external policy code. Never hold the
        # lock across that callback: recursive/concurrent requests must simply refuse.
        with self._permit_lock:
            if (
                not self._active
                or token is not self._token
                or os.getpid() != self._pid
                or not self._inflight
                or not self._unused_permit
            ):
                return False
            self._unused_permit = False
        allowed = self._authorized() is True
        with self._permit_lock:
            return (
                allowed
                and self._active
                and token is self._token
                and self._inflight
                and os.getpid() == self._pid
            )

    def _finish_operation(self) -> None:
        with self._permit_lock:
            self._token = None
            self._unused_permit = False
            self._inflight = False
        self._write_lock.release()

    def _confirm(
        self,
        receipt: RegistrationWireReceipt,
        operation: str,
        selector: str,
        value: str,
        permit: Callable[[], bool],
    ) -> None:
        if (
            not isinstance(receipt, RegistrationWireReceipt)
            or receipt.container_id != self._binding.client_id
            or receipt.operation != operation
            or receipt.selector != selector
            or receipt.binding_value != value
            or receipt.permit is not permit
            or self._unused_permit
        ):
            raise Refusal("dispatch_foreground_unconfirmed")
        self._successful += 1


def _directory(path: Path) -> None:
    if path.absolute() != path.resolve():
        raise Refusal("dispatch_directory_unsafe")
    info = path.stat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise Refusal("dispatch_directory_unsafe")


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def operator_database(
    root: Path, *, readonly: bool = False
) -> Iterator[sqlite3.Connection]:
    """Open bounded private operator state; the caller must hold the lifecycle lock."""
    directory = root / JOURNAL_DIRECTORY
    _directory(directory)
    for item in directory.iterdir():
        if item.name not in (DATABASE, DATABASE + "-journal"):
            raise Refusal("dispatch_database_artifact")
        info = item.lstat()
        maximum = (
            MAX_DATABASE_BYTES
            if item.name == DATABASE
            else MAX_DATABASE_BYTES + 2 * 1024 * 1024
        )
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1
            or info.st_size > maximum
        ):
            raise Refusal("dispatch_database_unsafe")
    path = directory / DATABASE
    fd = os.open(
        path, (os.O_RDONLY if readonly else os.O_RDWR) | os.O_NOFOLLOW | os.O_NONBLOCK
    )
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1
            or info.st_size > MAX_DATABASE_BYTES
        ):
            raise Refusal("dispatch_database_unsafe")
        with closing(
            sqlite3.connect(
                path.as_uri() + ("?mode=ro" if readonly else "?mode=rw"),
                uri=True,
                timeout=0,
                isolation_level=None,
            )
        ) as db:
            current = path.stat(follow_symlinks=False)
            if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
                raise Refusal("dispatch_database_changed")
            if db.execute(
                "PRAGMA journal_mode" if readonly else "PRAGMA journal_mode=DELETE"
            ).fetchone() != ("delete",):
                raise Refusal("dispatch_durability_unavailable")
            if db.execute("PRAGMA page_size").fetchone() != (4096,):
                raise Refusal("dispatch_database_budget")
            if readonly:
                db.execute("PRAGMA query_only=ON")
            else:
                db.execute("PRAGMA synchronous=EXTRA")
                if db.execute("PRAGMA synchronous").fetchone() != (3,):
                    raise Refusal("dispatch_durability_unavailable")
                if db.execute(f"PRAGMA max_page_count={MAX_PAGES}").fetchone() != (
                    MAX_PAGES,
                ):
                    raise Refusal("dispatch_database_budget")
            if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise Refusal("dispatch_database_invalid")
            yield db
    finally:
        os.close(fd)


def initialize_dispatch_journal(
    root: Path, qualified_preflight: Callable[[], bool]
) -> None:
    """Create a new private journal once; a partial/missing history is never reset implicitly."""
    root = root.absolute()
    try:
        with locked(root):
            manifest = installation_manifest(root)
            directory = root / JOURNAL_DIRECTORY
            if directory.exists() or directory.is_symlink():
                raise Refusal("dispatch_already_initialized")
            if qualified_preflight() is not True:
                raise Refusal("dispatch_initialization_unqualified")
            directory.mkdir(mode=0o700)
            _sync_directory(root)
            fd = os.open(
                directory / DATABASE,
                os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
            )
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            _sync_directory(directory)
            with operator_database(root) as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "CREATE TABLE runtime (id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL CHECK(version=1), installation TEXT NOT NULL, storage TEXT NOT NULL)"
                )
                db.execute(
                    "CREATE TABLE dispatches (attempt TEXT PRIMARY KEY, binding TEXT NOT NULL CHECK(length(binding)<=4096), state TEXT NOT NULL CHECK(state IN ('started','complete','retired')), slot INTEGER NOT NULL DEFAULT 1 CHECK(slot=1))"
                )
                db.execute(
                    "CREATE TABLE writer_fences (client TEXT PRIMARY KEY, parent TEXT NOT NULL UNIQUE, anchor TEXT NOT NULL CHECK(length(anchor)<=4096), state TEXT NOT NULL CHECK(state IN ('prepared','starting','running','fencing','fenced','retiring','retired')), launch_state TEXT NOT NULL DEFAULT 'unissued' CHECK(launch_state IN ('unissued','uncertain','settled')), launch_pid INTEGER, launch_ticks INTEGER, removal_requested_ns INTEGER, removal_daemon_id TEXT, removal_daemon_version TEXT, removal_event_ns INTEGER, removal_fingerprint TEXT, removal_evidence TEXT CHECK(removal_evidence IN ('foreground','event')), CHECK(state NOT IN ('retiring','retired') OR (removal_requested_ns IS NOT NULL AND removal_requested_ns>0 AND removal_daemon_id IS NOT NULL AND removal_daemon_version IS NOT NULL)), CHECK(state<>'retired' OR (removal_evidence IS NOT NULL AND removal_fingerprint IS NOT NULL AND length(removal_fingerprint)=64 AND ((removal_evidence='foreground' AND removal_event_ns IS NULL) OR (removal_evidence='event' AND removal_event_ns IS NOT NULL AND removal_event_ns>=removal_requested_ns)))), CHECK((launch_pid IS NULL AND launch_ticks IS NULL) OR (launch_pid IS NOT NULL AND launch_ticks IS NOT NULL AND launch_pid>0 AND launch_ticks>0)), CHECK(state<>'running' OR (launch_state='settled' AND launch_pid IS NOT NULL AND launch_ticks IS NOT NULL)), CHECK(state<>'fenced' OR launch_state<>'uncertain'))"
                )
                db.execute(
                    "CREATE TABLE provider_retirements (client TEXT PRIMARY KEY, anchor TEXT NOT NULL CHECK(length(anchor)<=4096), binding TEXT NOT NULL CHECK(length(binding)<=4096), state TEXT NOT NULL CHECK(state IN ('archiving','complete')))"
                )
                db.execute(
                    "CREATE TABLE relocations (attempt TEXT PRIMARY KEY, binding TEXT NOT NULL CHECK(length(binding)<=4096), destination TEXT NOT NULL CHECK(length(destination)<=1024), state TEXT NOT NULL CHECK(state IN ('started','complete')), slot INTEGER NOT NULL DEFAULT 1 CHECK(slot=1))"
                )
                db.execute(
                    "CREATE UNIQUE INDEX one_pending_relocation ON relocations(slot) WHERE state='started'"
                )
                db.execute(
                    "CREATE TABLE controls (request TEXT PRIMARY KEY, binding TEXT NOT NULL CHECK(length(binding)<=4096), destination TEXT NOT NULL CHECK(length(destination)<=1024), operation TEXT NOT NULL CHECK(operation IN ('stop','start','set_rate')), rate INTEGER, state TEXT NOT NULL CHECK(state IN ('started','complete')), slot INTEGER NOT NULL DEFAULT 1 CHECK(slot=1), CHECK((operation='set_rate' AND rate IS NOT NULL AND rate BETWEEN 1 AND 2147483647) OR (operation<>'set_rate' AND rate IS NULL)))"
                )
                db.execute(
                    "CREATE UNIQUE INDEX one_pending_control ON controls(slot) WHERE state='started'"
                )
                db.execute(
                    "CREATE TABLE promotions (client TEXT PRIMARY KEY, binding TEXT NOT NULL CHECK(length(binding)<=4096), destination TEXT NOT NULL CHECK(length(destination)<=1024), policy TEXT NOT NULL CHECK(length(policy)<=8192), origin TEXT NOT NULL CHECK(length(origin)<=8192), grant TEXT NOT NULL CHECK(length(grant)<=2048), state TEXT NOT NULL CHECK(state IN ('started','complete')))"
                )
                db.execute(
                    "CREATE TABLE films (attempt TEXT PRIMARY KEY, binding TEXT NOT NULL CHECK(length(binding)<=4096), generation TEXT NOT NULL UNIQUE CHECK(length(generation)=36), destination TEXT CHECK(length(destination)<=1024))"
                )
                db.execute(
                    "CREATE UNIQUE INDEX one_pending_dispatch ON dispatches(slot) WHERE state='started'"
                )
                db.execute(
                    "INSERT INTO runtime VALUES (1, 1, ?, ?)",
                    (manifest["identity"], manifest["storage_uuid"]),
                )
                db.execute("COMMIT")
            _sync_directory(directory)
    except (OSError, sqlite3.Error):
        raise Refusal("dispatch_journal_unavailable") from None


class DispatchJournal:
    """Serialize registration dispatch and durable receipts under the installation lifecycle lock."""

    def __init__(
        self,
        root: Path,
        authorized: Callable[[DispatchBinding], bool],
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
    ) -> None:
        self._root = root.absolute()
        self._authorized = authorized
        self._now = now
        self._pid = os.getpid()

    def dispatch(
        self,
        binding: DispatchBinding,
        write: Callable[[RegistrationDispatch], None],
        qualifies: Callable[[], bool],
        *,
        permit: Callable[[], bool],
    ) -> DispatchReceipt:
        """Issue exact writes once, retaining uncertainty after every abnormal outcome."""
        self._process()
        encoded = binding.encode()
        try:
            with self._scope(binding) as db:
                self._authority(db, binding)
                existing = db.execute(
                    "SELECT binding,state FROM dispatches WHERE attempt=?",
                    (binding.attempt_id,),
                ).fetchone()
                if (
                    db.execute(
                        "SELECT 1 FROM dispatches WHERE state='started' LIMIT 1"
                    ).fetchone()
                    is not None
                ):
                    raise Refusal("dispatch_recovery_required")
                if existing is not None:
                    if existing != (encoded, "complete"):
                        raise Refusal("dispatch_recovery_required")
                    return self._receipt(binding)
                if permit() is not True:
                    raise Refusal("dispatch_permit_unavailable")
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "INSERT INTO dispatches(attempt,binding,state) VALUES (?,?,'started')",
                    (binding.attempt_id, encoded),
                )
                db.execute("COMMIT")
                lease = RegistrationDispatch(
                    binding,
                    lambda: self._authorized(binding) is True and permit() is True,
                )
                try:
                    write(lease)
                    lease.seal()
                finally:
                    lease.revoke()
                if qualifies() is not True:
                    raise Refusal("dispatch_readback_unconfirmed")
                self._authority(db, binding)
                db.execute("BEGIN IMMEDIATE")
                changed = db.execute(
                    "UPDATE dispatches SET state='complete' WHERE attempt=? AND binding=? AND state='started'",
                    (binding.attempt_id, encoded),
                ).rowcount
                if changed != 1:
                    raise Refusal("dispatch_state_changed")
                db.execute("COMMIT")
                return self._receipt(binding)
        except (OSError, sqlite3.Error):
            raise Refusal("dispatch_journal_unavailable") from None

    def receipt(
        self, binding: DispatchBinding, readback: Callable[[], bool] | None = None
    ) -> DispatchReceipt | None:
        """Reobserve completion without dispatching, guessing remote state or adopting new authority."""
        self._process()
        encoded = binding.encode()
        try:
            with self._scope(binding) as db:
                self._authority(db, binding)
                if (
                    db.execute(
                        "SELECT 1 FROM dispatches WHERE state='started' LIMIT 1"
                    ).fetchone()
                    is not None
                ):
                    return None
                row = db.execute(
                    "SELECT binding,state FROM dispatches WHERE attempt=?",
                    (binding.attempt_id,),
                ).fetchone()
                if row != (encoded, "complete") or (
                    readback is not None and readback() is not True
                ):
                    return None
                self._authority(db, binding)
                return self._receipt(binding)
        except (OSError, sqlite3.Error):
            raise Refusal("dispatch_journal_unavailable") from None

    def pending(self) -> DispatchBinding | None:
        """Discover the old unresolved binding even when its client is no longer live.

        This grants no receipt, adoption, retry or permission to contact that authority.
        """
        self._process()
        try:
            with locked(self._root), operator_database(self._root) as db:
                manifest = installation_manifest(self._root)
                expected = (1, manifest["identity"], manifest["storage_uuid"])
                if (
                    db.execute(
                        "SELECT version,installation,storage FROM runtime WHERE id=1"
                    ).fetchone()
                    != expected
                ):
                    raise Refusal("dispatch_authority_unavailable")
                row = db.execute(
                    "SELECT binding FROM dispatches WHERE state='started' LIMIT 1"
                ).fetchone()
                if row is None:
                    return None
                binding = _decode_binding(row[0])
                if (
                    binding.installation_id != manifest["identity"]
                    or binding.storage_id != manifest["storage_uuid"]
                ):
                    raise Refusal("dispatch_binding_invalid")
                return binding
        except (OSError, sqlite3.Error):
            raise Refusal("dispatch_journal_unavailable") from None

    def _process(self) -> None:
        if os.getpid() != self._pid:
            raise Refusal("dispatch_capability_unavailable")

    def _authority(self, db: sqlite3.Connection, binding: DispatchBinding) -> None:
        self._binding_authority(binding)
        if (
            db.execute(
                "SELECT 1 FROM promotions WHERE state='started' LIMIT 1"
            ).fetchone()
            is not None
        ):
            raise Refusal("dispatch_promotion_unsettled")
        if (
            db.execute(
                "SELECT 1 FROM provider_retirements WHERE client=?",
                (binding.client_id,),
            ).fetchone()
            is not None
        ):
            raise Refusal("dispatch_client_retired")
        if (
            db.execute("SELECT 1 FROM provider_retirements LIMIT 1").fetchone()
            is not None
        ):
            raise Refusal("dispatch_configuration_rotation_required")
        if (
            db.execute(
                "SELECT 1 FROM relocations WHERE state='started' LIMIT 1"
            ).fetchone()
            is not None
        ):
            raise Refusal("dispatch_relocation_unsettled")
        if (
            db.execute(
                "SELECT 1 FROM controls WHERE state='started' LIMIT 1"
            ).fetchone()
            is not None
        ):
            raise Refusal("dispatch_control_unsettled")
        expected = (1, binding.installation_id, binding.storage_id)
        if (
            db.execute(
                "SELECT version,installation,storage FROM runtime WHERE id=1"
            ).fetchone()
            != expected
        ):
            raise Refusal("dispatch_authority_unavailable")

    def _binding_authority(self, binding: DispatchBinding) -> None:
        self._process()
        manifest = installation_manifest(self._root)
        if (
            manifest["identity"] != binding.installation_id
            or manifest["storage_uuid"] != binding.storage_id
            or self._authorized(binding) is not True
        ):
            raise Refusal("dispatch_authority_unavailable")

    @contextmanager
    def _scope(self, binding: DispatchBinding) -> Iterator[sqlite3.Connection]:
        with locked(self._root):
            # Prove the current storage/client authority before SQLite can recover sidecars.
            self._binding_authority(binding)
            with operator_database(self._root) as db:
                yield db

    def _receipt(self, binding: DispatchBinding) -> DispatchReceipt:
        observed = self._now()
        if type(observed) is not int or not 0 <= observed <= 9007199254740991:
            raise Refusal("dispatch_clock_invalid")
        return DispatchReceipt(binding, observed)


def _decode_binding(encoded: object) -> DispatchBinding:
    if not isinstance(encoded, str) or len(encoded) > 4096:
        raise Refusal("dispatch_binding_invalid")
    try:
        value: object = json.loads(encoded)
    except (ValueError, RecursionError):
        raise Refusal("dispatch_binding_invalid") from None
    if not isinstance(value, dict) or set(value) != {*TEXT_FIELDS, "expected_bytes"}:
        raise Refusal("dispatch_binding_invalid")
    fields: dict[str, str] = {}
    for key in TEXT_FIELDS:
        item: object = value[key]
        if not isinstance(item, str):
            raise Refusal("dispatch_binding_invalid")
        fields[key] = item
    size: object = value["expected_bytes"]
    if type(size) is not int:
        raise Refusal("dispatch_binding_invalid")
    binding = DispatchBinding(
        installation_id=fields["installation_id"],
        client_id=fields["client_id"],
        namespace_id=fields["namespace_id"],
        storage_id=fields["storage_id"],
        attempt_id=fields["attempt_id"],
        source_id=fields["source_id"],
        source_name=fields["source_name"],
        reference=fields["reference"],
        layout_fingerprint=fields["layout_fingerprint"],
        metainfo_digest=fields["metainfo_digest"],
        expected_bytes=size,
    )
    binding.validate()
    if binding.encode() != encoded:
        raise Refusal("dispatch_binding_invalid")
    return binding
