"""Join authenticated application selectors to persisted plans and the gated native registrar."""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import cast

import local_retrieval as runtime
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding, _decode_binding, operator_database
from retrieval_registration import StoppedRegistrationController, _record, _uuid
from retrieval_source_pin import (
    FILE,
    LEDGER_WAIT,
    MAX_DATABASE_BYTES,
    _directory,
    _private,
)

SELECTOR_KEYS = {
    "attemptId",
    "dispatchedAtMs",
    "expectedBytes",
    "layoutFingerprint",
    "reference",
    "sourceId",
    "sourceName",
    "targetId",
}
CLIENT_KEYS = {"clientId", "installationId", "namespaceId", "storageId"}


class NativeRegistrationBridge:
    """Fixed readonly application ledger; requests cannot supply policy/barrier attestations."""

    def __init__(
        self,
        root: Path,
        database: Path,
        controller: StoppedRegistrationController,
        *,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if (
            not root.is_absolute()
            or not database.is_absolute()
            or root != Path(os.path.normpath(root))
            or database != Path(os.path.normpath(database))
            or not isinstance(controller, StoppedRegistrationController)
            or controller.installation_root != root
        ):
            raise Refusal("native_registration_configuration")
        self._root, self._database, self._controller = root, database, controller
        self._now, self._clock, self._pid = now, monotonic, os.getpid()

    @property
    def installation_root(self) -> Path:
        return self._root

    def _plan(
        self,
        client: dict[str, object],
        selected: dict[str, object],
        *,
        dispatch: bool,
    ) -> None:
        """Read the actual WAL-aware plan with bounded work and bracketed database identity."""
        if set(client) != CLIENT_KEYS or set(selected) != SELECTOR_KEYS:
            raise Refusal("native_registration_selector")
        if (
            any(
                not isinstance(item, str) or not 1 <= len(item) <= 128
                for item in client.values()
            )
            or type(selected["expectedBytes"]) is not int
            or type(selected["dispatchedAtMs"]) is not int
            or any(
                not isinstance(selected[key], str)
                for key in ("layoutFingerprint", "reference", "sourceId", "sourceName")
            )
        ):
            raise Refusal("native_registration_selector")
        _uuid(cast(str, selected["attemptId"]))
        _uuid(cast(str, selected["targetId"]))
        deadline = self._clock() + 1
        if self._pid != os.getpid():
            raise Refusal("native_registration_process")
        with _directory(self._database.parent) as parent:
            _private(os.fstat(parent), True)
            if self._database.parent.resolve() != self._database.parent:
                raise Refusal("native_registration_database_changed")
            before = os.stat(self._database.name, dir_fd=parent, follow_symlinks=False)
            _private(before, False)
            if not 0 < before.st_size <= MAX_DATABASE_BYTES:
                raise Refusal("native_registration_database")
            fd = os.open(self._database.name, FILE, dir_fd=parent)
            try:
                opened = os.fstat(fd)
                if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                    raise Refusal("native_registration_database_changed")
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
                    row = db.execute(
                        """SELECT a.target_id,a.state,a.backend,a.upstream_reference,
                        s.reference,s.source_id,s.source_name,s.expected_bytes,s.layout_fingerprint,
                        s.installation_id,s.client_id,s.namespace_id,s.storage_id,s.dispatched_at_ms,
                        t.kind,t.resolution,t.observed_at_ms,t.valid_until_ms
                        FROM preparation_attempts a
                        JOIN retrieval_registrations s ON s.attempt_id=a.id
                        JOIN preparation_targets t ON t.id=a.target_id WHERE a.id=?""",
                        (selected["attemptId"],),
                    ).fetchone()
                    stamp = self._now()
                    if (
                        row is None
                        or row[0] != selected["targetId"]
                        or row[1]
                        not in (
                            ("uncertain",) if dispatch else ("uncertain", "accepted")
                        )
                        or row[2] != "qbittorrent"
                        or (row[1] == "accepted" and row[3] != selected["reference"])
                        or tuple(row[4:14])
                        != (
                            selected["reference"],
                            selected["sourceId"],
                            selected["sourceName"],
                            selected["expectedBytes"],
                            selected["layoutFingerprint"],
                            client["installationId"],
                            client["clientId"],
                            client["namespaceId"],
                            client["storageId"],
                            selected["dispatchedAtMs"],
                        )
                        or type(row[7]) is not int
                        or type(row[13]) is not int
                        or not 0 <= row[13] <= stamp
                        or row[14] != "movie"
                        or (
                            dispatch
                            and (
                                row[15] != "needs_preparation"
                                or type(row[16]) is not int
                                or type(row[17]) is not int
                                or not 0 <= row[16] <= stamp < row[17]
                            )
                        )
                    ):
                        raise Refusal("native_registration_plan_changed")
                after = os.stat(
                    self._database.name, dir_fd=parent, follow_symlinks=False
                )
                _private(after, False)
                if (
                    (after.st_dev, after.st_ino) != (opened.st_dev, opened.st_ino)
                    or self._database.parent.resolve() != self._database.parent
                    or self._clock() >= deadline
                ):
                    raise Refusal("native_registration_database_changed")
            finally:
                os.close(fd)

    def exchange(
        self,
        value: dict[str, object],
        permit: Callable[[], bool],
    ) -> bytes | None:
        """Dispatch once through the native journal or observe only existing completed history."""
        client, selected = _record(value.get("client")), _record(value.get("binding"))
        operation, artifact = value.get("operation"), value.get("artifact")
        dispatch = operation == "register"
        if (
            operation not in ("register", "read_registration")
            or value.get("rate") is not None
        ):
            raise Refusal("native_registration_operation")
        self._plan(client, selected, dispatch=dispatch)
        if dispatch:
            if not isinstance(artifact, str) or not 1 <= len(artifact) <= 2_796_204:
                raise Refusal("native_registration_artifact")
            try:
                metainfo = base64.b64decode(artifact, validate=True)
            except (ValueError, binascii.Error):
                raise Refusal("native_registration_artifact") from None
            if (
                not 1 <= len(metainfo) <= 2 * 1024 * 1024
                or base64.b64encode(metainfo).decode("ascii") != artifact
            ):
                raise Refusal("native_registration_artifact")
            binding = DispatchBinding(
                cast(str, client["installationId"]),
                cast(str, client["clientId"]),
                cast(str, client["namespaceId"]),
                cast(str, client["storageId"]),
                cast(str, selected["attemptId"]),
                cast(str, selected["sourceId"]),
                cast(str, selected["sourceName"]),
                cast(str, selected["reference"]),
                cast(str, selected["layoutFingerprint"]),
                hashlib.sha256(metainfo).hexdigest(),
                cast(int, selected["expectedBytes"]),
            )
            binding.validate()

            def current() -> bool:
                if not permit():
                    return False
                self._plan(client, selected, dispatch=True)
                return permit()

            packet = self._controller.register(binding, metainfo, current)
            self._plan(client, selected, dispatch=True)
            if not permit():
                raise Refusal("native_registration_withdrawn")
            return packet
        if artifact is not None:
            raise Refusal("native_registration_artifact")
        with (
            runtime.locked(self._root),
            operator_database(self._root, readonly=True) as db,
        ):
            row = db.execute(
                "SELECT binding FROM dispatches WHERE attempt=? AND state='complete'",
                (selected["attemptId"],),
            ).fetchone()
            if row is None:
                return None
            binding = _decode_binding(row[0])
        expected = (
            client["installationId"],
            client["clientId"],
            client["namespaceId"],
            client["storageId"],
            selected["attemptId"],
            selected["sourceId"],
            selected["sourceName"],
            selected["reference"],
            selected["layoutFingerprint"],
            selected["expectedBytes"],
        )
        if (
            expected
            != (
                binding.installation_id,
                binding.client_id,
                binding.namespace_id,
                binding.storage_id,
                binding.attempt_id,
                binding.source_id,
                binding.source_name,
                binding.reference,
                binding.layout_fingerprint,
                binding.expected_bytes,
            )
            or not permit()
        ):
            raise Refusal("native_registration_history_changed")
        packet = self._controller.observe(binding)
        self._plan(client, selected, dispatch=False)
        if not permit():
            raise Refusal("native_registration_withdrawn")
        return packet
