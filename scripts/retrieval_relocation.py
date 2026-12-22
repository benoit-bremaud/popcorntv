"""Relocate one accepted stopped source to an already owned generation without granting writes."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import local_retrieval as runtime
from retrieval_client import (
    Executor,
    PrivateClientSession,
    RegistrationWireReceipt,
    bounded_exchange,
)
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding, operator_database
from retrieval_registration import (
    RegistrationAuthority,
    StoppedRegistrationController,
    StoppedRegistrationObservation,
)

if TYPE_CHECKING:
    from retrieval_source_pin import SourcePinInspector


@dataclass(frozen=True, repr=False)
class RelocationDestination:
    """Pinned generation identity from the owned cache, never a browser pathname."""

    generation_id: str
    device: int
    inode: int
    directory_inode: int

    def encode(self) -> str:
        """Bound the one fixed destination and exact inode identities before persistence."""
        if (
            not isinstance(self.generation_id, str)
            or re.fullmatch(
                r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}",
                self.generation_id,
            )
            is None
            or any(
                type(value) is not int or not 0 < value < 2**64
                for value in (self.device, self.inode, self.directory_inode)
            )
        ):
            raise Refusal("relocation_destination_invalid")
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True, repr=False)
class StoppedRelocationReceipt:
    """Completed fixed-location change only; no writable view, payload or transfer-start grant."""

    binding: DispatchBinding
    destination: RelocationDestination
    observed_at_ms: int
    client_json: bytes


class StoppedRelocationController:
    def __init__(
        self,
        root: Path,
        authority: Callable[[DispatchBinding], RegistrationAuthority],
        password: Callable[[], str],
        permit: Callable[[DispatchBinding, RelocationDestination], bool],
        *,
        source: SourcePinInspector | None = None,
        execute: Executor = bounded_exchange,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Require independent accepted-source, durable pin, quota and no-other-writer policy.

        The cache must retain its generation pin throughout this call, including after public
        cancellation until the private operation drains. Path observations alone cannot prove
        birth time, quota enforcement, descriptor exclusion or application ownership.
        """
        self._root, self._authority, self._password, self._permit = (
            root.absolute(),
            authority,
            password,
            permit,
        )
        from retrieval_source_pin import SourcePinInspector

        if source is not None and (
            not isinstance(source, SourcePinInspector)
            or source.installation_root != self._root
        ):
            raise Refusal("preparation_source_scope_invalid")
        self._source = source
        self._execute, self._now, self._clock, self._pid = (
            execute,
            now,
            monotonic,
            os.getpid(),
        )
        self._reader = StoppedRegistrationController(
            root,
            authority,
            password,
            execute=execute,
            now=now,
            monotonic=monotonic,
            sleep=sleep,
        )

    @property
    def installation_root(self) -> Path:
        return self._root

    @property
    def source_inspector(self) -> SourcePinInspector | None:
        return self._source

    def _check(
        self,
        binding: DispatchBinding,
        destination: RelocationDestination,
        deadline: float,
    ) -> None:
        binding.validate()
        destination.encode()
        manifest = runtime.installation_manifest(self._root)
        if (
            os.getpid() != self._pid
            or destination.generation_id == binding.attempt_id
            or (manifest["identity"], manifest["storage_uuid"])
            != (binding.installation_id, binding.storage_id)
            or self._permit(binding, destination) is not True
            or runtime.installation_manifest(self._root) != manifest
        ):
            raise Refusal("relocation_unqualified")
        if self._source is not None:
            measured = self._source.observe_locked(binding, destination)
            if not measured.pins:
                raise Refusal("preparation_source_pin_unavailable")
        proof = self._reader.authority_locked(binding)
        if destination.generation_id in {job.directory_id for job in proof.other_jobs}:
            raise Refusal("relocation_destination_occupied")
        folder = self._root / "transfer/downloads" / destination.generation_id
        payload = folder / "payload"
        if payload.absolute() != payload.resolve():
            raise Refusal("relocation_payload_changed")
        for path, inode in (
            (folder, destination.directory_inode),
            (payload, destination.inode),
        ):
            info = path.lstat()
            directory = path == folder
            if (
                (info.st_dev, info.st_ino) != (destination.device, inode)
                or info.st_dev != self._root.stat().st_dev
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600)
                or (directory and not stat.S_ISDIR(info.st_mode))
                or (
                    not directory
                    and (
                        not stat.S_ISREG(info.st_mode)
                        or info.st_nlink != 1
                        or info.st_size != 0
                    )
                )
            ):
                raise Refusal("relocation_payload_changed")
        if self._clock() > deadline:
            raise Refusal("relocation_timeout")

    @staticmethod
    def _original(db: sqlite3.Connection, binding: DispatchBinding) -> None:
        if (
            db.execute(
                "SELECT 1 FROM promotions WHERE state='started' LIMIT 1"
            ).fetchone()
            is not None
        ):
            raise Refusal("relocation_promotion_unsettled")
        if (
            db.execute(
                "SELECT version,installation,storage FROM runtime WHERE id=1"
            ).fetchone()
            != (1, binding.installation_id, binding.storage_id)
            or db.execute(
                "SELECT binding,state FROM dispatches WHERE attempt=?",
                (binding.attempt_id,),
            ).fetchone()
            != (binding.encode(), "complete")
            or db.execute(
                "SELECT 1 FROM dispatches WHERE state='started' LIMIT 1"
            ).fetchone()
            is not None
            or db.execute("SELECT 1 FROM provider_retirements LIMIT 1").fetchone()
            is not None
            or db.execute(
                "SELECT 1 FROM controls WHERE state='started' LIMIT 1"
            ).fetchone()
            is not None
            or db.execute(
                "SELECT 1 FROM relocations WHERE attempt<>? AND state='started' LIMIT 1",
                (binding.attempt_id,),
            ).fetchone()
            is not None
        ):
            raise Refusal("relocation_original_unconfirmed")

    def _observation(
        self,
        binding: DispatchBinding,
        destination: RelocationDestination,
        deadline: float,
        *,
        pending: bool = False,
    ) -> StoppedRegistrationObservation:
        self._check(binding, destination, deadline)
        result = self._reader.observe_stopped_locked(
            binding,
            destination.generation_id,
            pending_directory_id=binding.attempt_id if pending else None,
        )
        self._check(binding, destination, deadline)
        now = self._now()
        if (
            type(now) is not int
            or not 0 <= result.observed_at_ms <= now <= 9007199254740991
            or now - result.observed_at_ms > 5000
        ):
            raise Refusal("relocation_observation_stale")
        return result

    def relocate(
        self, binding: DispatchBinding, destination: RelocationDestination
    ) -> StoppedRelocationReceipt:
        """Issue one journaled fixed-path move; existing and uncertain intents never replay."""
        try:
            binding.validate()
            destination.encode()
            if os.getpid() != self._pid:
                raise Refusal("relocation_unqualified")
            with runtime.locked(self._root):
                deadline = self._clock() + 30
                self._check(binding, destination, deadline)
                with operator_database(self._root) as db:
                    self._original(db, binding)
                    self._check(binding, destination, deadline)
                    row = db.execute(
                        "SELECT binding,destination,state FROM relocations WHERE attempt=?",
                        (binding.attempt_id,),
                    ).fetchone()
                    if row is not None:
                        if row != (binding.encode(), destination.encode(), "complete"):
                            raise Refusal("relocation_recovery_required")
                        observed = self._observation(binding, destination, deadline)
                    else:
                        self._reader.observe_stopped_locked(binding, binding.attempt_id)
                        self._check(binding, destination, deadline)
                        db.execute("BEGIN IMMEDIATE")
                        self._original(db, binding)
                        db.execute(
                            "INSERT INTO relocations(attempt,binding,destination,state) VALUES (?,?,?,'started')",
                            (
                                binding.attempt_id,
                                binding.encode(),
                                destination.encode(),
                            ),
                        )
                        db.execute("COMMIT")
                        used, active = False, True

                        def wire_permit() -> bool:
                            nonlocal used
                            if used or not active or os.getpid() != self._pid:
                                return False
                            used = True
                            self._check(binding, destination, deadline)
                            self._reader.authority_locked(binding)
                            self._original(db, binding)
                            return active and bool(
                                db.execute(
                                    "SELECT binding,destination,state FROM relocations WHERE attempt=?",
                                    (binding.attempt_id,),
                                ).fetchone()
                                == (
                                    binding.encode(),
                                    destination.encode(),
                                    "started",
                                )
                            )

                        client = PrivateClientSession(
                            binding.client_id,
                            lambda: self._reader.authority_locked(binding) is not None,
                            execute=self._execute,
                        )
                        try:
                            client.login(self._password())
                            receipt = client.relocate_stopped(
                                binding.reference,
                                destination.generation_id,
                                wire_permit,
                            )
                            if (
                                not used
                                or not isinstance(receipt, RegistrationWireReceipt)
                                or receipt.container_id != binding.client_id
                                or receipt.operation != "relocate"
                                or receipt.selector != binding.reference
                                or receipt.binding_value != destination.generation_id
                                or receipt.permit is not wire_permit
                            ):
                                raise Refusal("relocation_wire_unconfirmed")
                        finally:
                            active = False
                            client.close()
                        observed = self._observation(
                            binding, destination, deadline, pending=True
                        )
                        db.execute("BEGIN IMMEDIATE")
                        self._original(db, binding)
                        if (
                            db.execute(
                                "UPDATE relocations SET state='complete' WHERE attempt=? AND binding=? AND destination=? AND state='started'",
                                (
                                    binding.attempt_id,
                                    binding.encode(),
                                    destination.encode(),
                                ),
                            ).rowcount
                            != 1
                        ):
                            raise Refusal("relocation_history_changed")
                        db.execute("COMMIT")
                        observed = self._observation(binding, destination, deadline)
                    return StoppedRelocationReceipt(
                        binding,
                        destination,
                        observed.observed_at_ms,
                        observed.client_json,
                    )
        except (OSError, sqlite3.Error, ValueError, UnicodeError, TypeError, KeyError):
            raise Refusal("relocation_state_unavailable") from None
