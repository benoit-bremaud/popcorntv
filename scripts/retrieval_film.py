"""Create the empty film file of one reserved generation through the fixed client helper."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

import local_retrieval as runtime
from retrieval_client import Executor, bounded_exchange
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding, _decode_binding, operator_database
from retrieval_registration import _fresh, _record
from retrieval_relocation import RelocationDestination
from retrieval_source_pin import DIRECTORY, FILE, _directory, _private
from retrieval_view import RegistrationViewObservation, _json

HELPER = "/usr/local/bin/client-film-create"
SAFE_INTEGER = 9007199254740991


@dataclass(frozen=True, repr=False)
class FilmAuthority:
    """One fresh qualified read-only view of the client and the project of its film folder."""

    view: RegistrationViewObservation
    project_id: int
    observed_at_ms: int


def _identity(value: object) -> int:
    if not isinstance(value, str) or re.fullmatch(r"[1-9][0-9]{0,19}", value) is None:
        raise Refusal("film_receipt_invalid")
    number = int(value)
    if number >= 2**64:
        raise Refusal("film_receipt_invalid")
    return number


class FilmFileController:
    """The generation is the durable key: a repeat returns the same empty file or refuses."""

    def __init__(
        self,
        root: Path,
        authority: Callable[[DispatchBinding], FilmAuthority],
        *,
        execute: Executor = bounded_exchange,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._root, self._authority, self._execute = root, authority, execute
        self._now, self._clock, self._pid = now, monotonic, os.getpid()

    @property
    def installation_root(self) -> Path:
        return self._root

    def create(self, value: dict[str, object]) -> tuple[RelocationDestination, int]:
        """Resolve the completed registration, record the intent, create, then read the file back."""
        deadline = self._clock() + 25
        if os.getpid() != self._pid:
            raise Refusal("film_scope_unavailable")
        with runtime.locked(self._root):
            binding, generation = self._resolve(value)
            before = self._observe(binding)
            recorded = self._intent(binding, generation)
            self._budget(deadline)
            directory, inode = self._run(binding, generation, before)
            after = self._observe(binding)
            if (
                after.project_id != before.project_id
                or replace(after.view, observed_at_ms=before.view.observed_at_ms)
                != before.view
            ):
                raise Refusal("film_view_changed")
            destination = RelocationDestination(
                generation, before.view.device, inode, directory
            )
            encoded = destination.encode()
            if recorded is not None and recorded != encoded:
                raise Refusal("film_identity_changed")
            self._read_back(destination, before.view.inode)
            self._budget(deadline)
            if recorded is None:
                self._complete(binding, encoded)
            _fresh(after.observed_at_ms, self._now())
            return destination, after.observed_at_ms

    def _budget(self, deadline: float) -> None:
        if self._clock() >= deadline:
            raise Refusal("film_deadline")

    def _observe(self, binding: DispatchBinding) -> FilmAuthority:
        proof = self._authority(binding)
        if (
            not isinstance(proof, FilmAuthority)
            or not isinstance(proof.view, RegistrationViewObservation)
            or type(proof.project_id) is not int
            or not 1 <= proof.project_id <= 0xFFFFFFFF
        ):
            raise Refusal("film_authority_invalid")
        _fresh(proof.observed_at_ms, self._now())
        _fresh(proof.view.observed_at_ms, self._now())
        return proof

    def _resolve(self, value: dict[str, object]) -> tuple[DispatchBinding, str]:
        """The request only selects a completed registration, it never supplies one."""
        selected, client = _record(value.get("binding")), _record(value.get("client"))
        generation = selected.get("generationId")
        with operator_database(self._root, readonly=True) as db:
            row = db.execute(
                "SELECT binding FROM dispatches WHERE attempt=? AND state='complete'",
                (selected.get("attemptId"),),
            ).fetchone()
        if row is None or not isinstance(generation, str):
            raise Refusal("film_registration_unavailable")
        binding = _decode_binding(row[0])
        if (
            generation == binding.attempt_id
            or client
            != {
                "clientId": binding.client_id,
                "installationId": binding.installation_id,
                "namespaceId": binding.namespace_id,
                "storageId": binding.storage_id,
            }
            or selected
            != {
                "attemptId": binding.attempt_id,
                "backend": "qbittorrent",
                "expectedBytes": binding.expected_bytes,
                "generationId": generation,
                "layoutFingerprint": binding.layout_fingerprint,
                "sourceId": binding.source_id,
                "upstreamReference": binding.reference,
            }
        ):
            raise Refusal("film_binding_changed")
        return binding, generation

    def _intent(self, binding: DispatchBinding, generation: str) -> str | None:
        """Commit one generation per attempt before the helper runs. Return its known identity."""
        with operator_database(self._root) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                for query, parameters in (
                    (
                        "SELECT 1 FROM promotions WHERE client=?",
                        (binding.client_id,),
                    ),
                    (
                        "SELECT 1 FROM provider_retirements WHERE client=?",
                        (binding.client_id,),
                    ),
                    (
                        "SELECT 1 FROM relocations WHERE attempt=?",
                        (binding.attempt_id,),
                    ),
                ):
                    if db.execute(query, parameters).fetchone() is not None:
                        raise Refusal("film_history_unqualified")
                row = db.execute(
                    "SELECT binding,generation,destination FROM films WHERE attempt=?",
                    (binding.attempt_id,),
                ).fetchone()
                if row is None:
                    # The unique generation also refuses one that another attempt already uses.
                    db.execute(
                        "INSERT INTO films(attempt,binding,generation) VALUES (?,?,?)",
                        (binding.attempt_id, binding.encode(), generation),
                    )
                    db.execute("COMMIT")
                    return None
                if row[:2] != (binding.encode(), generation):
                    raise Refusal("film_generation_conflict")
                recorded: str | None = row[2]
                return recorded
            except sqlite3.IntegrityError:
                raise Refusal("film_generation_conflict") from None
            finally:
                if db.in_transaction:
                    db.execute("ROLLBACK")

    def _complete(self, binding: DispatchBinding, destination: str) -> None:
        with operator_database(self._root) as db:
            changed = db.execute(
                "UPDATE films SET destination=? WHERE attempt=? AND destination IS NULL",
                (destination, binding.attempt_id),
            ).rowcount
            if changed != 1:
                raise Refusal("film_history_conflict")

    def _run(
        self, binding: DispatchBinding, generation: str, proof: FilmAuthority
    ) -> tuple[int, int]:
        """Run the helper once. An unknown outcome is refused, and a later request reads it again."""
        stamp, view = self._now(), proof.view
        if type(stamp) is not int or not 0 <= stamp <= SAFE_INTEGER - 5000:
            raise Refusal("film_time_invalid")
        request = {
            "generationId": generation,
            "grant": {
                "device": str(view.device),
                "inode": str(view.inode),
                "issuedAtMs": stamp,
                "mountId": view.payload_mount_id,
                "mountNamespace": view.mount_namespace,
                "networkNamespace": binding.namespace_id,
                "projectId": proof.project_id,
                "requestId": str(uuid4()),
                "uid": 1000,
                "validUntilMs": stamp + 5000,
                "version": 1,
            },
        }

        def canonical(item: object) -> bytes:
            return json.dumps(item, sort_keys=True, separators=(",", ":")).encode(
                "ascii"
            )

        arguments = ["docker", "exec", "--privileged", "--user", "0:0", "-i"]
        raw = self._execute(
            [*arguments, binding.client_id, HELPER], canonical(request), 4096
        )
        if not 1 <= len(raw) <= 4096:
            raise Refusal("film_receipt_invalid")
        receipt = _record(_json(raw.decode("ascii")))
        if (
            set(receipt) != {"directoryInode", "inode", "request"}
            or canonical(receipt) != raw
            or canonical(receipt["request"]) != canonical(request)
        ):
            raise Refusal("film_receipt_invalid")
        if not stamp <= self._now() < stamp + 5000:
            raise Refusal("film_receipt_expired")
        return _identity(receipt["directoryInode"]), _identity(receipt["inode"])

    def _read_back(self, destination: RelocationDestination, parent: int) -> None:
        """Trust the file seen through the engine's own view, never the receipt alone."""
        with (
            _directory(self._root / "transfer/downloads") as downloads,
            ExitStack() as stack,
        ):
            folder = os.open(destination.generation_id, DIRECTORY, dir_fd=downloads)
            stack.callback(os.close, folder)
            payload = os.open("payload", FILE, dir_fd=folder)
            stack.callback(os.close, payload)
            root, directory, info = (
                os.fstat(fd) for fd in (downloads, folder, payload)
            )
            _private(directory, True)
            _private(info, False)
            if (
                info.st_size != 0
                or os.listdir(folder) != ["payload"]
                or {root.st_dev, directory.st_dev, info.st_dev} != {destination.device}
                or (root.st_ino, directory.st_ino, info.st_ino)
                != (parent, destination.directory_inode, destination.inode)
            ):
                raise Refusal("film_read_back_changed")
