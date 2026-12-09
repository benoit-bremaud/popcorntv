"""Compose exact object retirement and preserved configuration into operator dispatch finality."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import local_retrieval as runtime
from retrieval_archive import archive_configuration, observe_archived_configuration
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding, operator_database
from retrieval_removal import WriterDaemonIdentity
from retrieval_writer import (
    WriterAnchor,
    WriterLifecycle,
    WriterObjectRetiredObservation,
)


@dataclass(frozen=True, repr=False)
class RetirementApplicationContext:
    """Original application association, echoed only after exact operator finality."""

    attempt_id: str
    target_id: str
    dispatched_at_ms: int


@dataclass(frozen=True, repr=False)
class DispatchRetirementReceipt:
    """Provider finality for one exact binding, never application acceptance or cache release."""

    binding: DispatchBinding
    writer: WriterObjectRetiredObservation
    observed_at_ms: int

    def transport_packet(
        self, context: RetirementApplicationContext, now: int
    ) -> bytes:
        """Encode a fresh bounded internal receipt; it does not authenticate its own channel."""
        self.binding.validate()
        for value in (context.attempt_id, context.target_id):
            if (
                not isinstance(value, str)
                or re.fullmatch(
                    r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}",
                    value,
                )
                is None
                or str(UUID(value)) != value
            ):
                raise Refusal("retirement_application_context_invalid")
        binding, anchor = self.binding, self.writer.anchor
        if (
            context.attempt_id != binding.attempt_id
            or type(context.dispatched_at_ms) is not int
            or type(self.observed_at_ms) is not int
            or type(self.writer.observed_at_ms) is not int
            or type(now) is not int
            or not 0
            <= context.dispatched_at_ms
            <= self.observed_at_ms
            <= now
            <= 9007199254740991
            or self.writer.observed_at_ms != self.observed_at_ms
            or now - self.observed_at_ms > 5000
            or (anchor.installation_id, anchor.client_id, anchor.storage_id)
            != (binding.installation_id, binding.client_id, binding.storage_id)
        ):
            raise Refusal("retirement_application_receipt_invalid")
        plan = {
            "attemptId": binding.attempt_id,
            "targetId": context.target_id,
            "installationId": binding.installation_id,
            "clientId": binding.client_id,
            "namespaceId": binding.namespace_id,
            "storageId": binding.storage_id,
            "reference": binding.reference,
            "sourceId": binding.source_id,
            "sourceName": binding.source_name,
            "expectedBytes": binding.expected_bytes,
            "layoutFingerprint": binding.layout_fingerprint,
            "state": "uncertain",
            "dispatchedAtMs": context.dispatched_at_ms,
        }
        packet = json.dumps(
            {
                "kind": "registration-retired",
                "version": 1,
                "observedAtMs": self.observed_at_ms,
                "plan": plan,
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        if len(packet) > 16 * 1024:
            raise Refusal("retirement_packet_budget")
        return packet


class RegistrationRetirement:
    """Archive the sole unresolved client's original state without enabling another incarnation."""

    def __init__(
        self,
        root: Path,
        writer: WriterLifecycle,
        authorized: Callable[[DispatchBinding], bool],
        permit_remove: Callable[[WriterAnchor, WriterDaemonIdentity], bool],
        permit_archive: Callable[[DispatchBinding, WriterAnchor], bool],
        *,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        """Require independent alias/writer/provisioning, storage and application-owner policy.

        The archive permit must exclude accepted application/cache owners and configuration
        reuse outside this lifecycle. No runtime default or remote attestation supplies it.
        """
        self._root, self._writer = root.absolute(), writer
        self._authorized = authorized
        self._permit_remove, self._permit_archive = permit_remove, permit_archive
        self._now, self._clock, self._pid = now, monotonic, os.getpid()

    def _authorize(self, binding: DispatchBinding) -> None:
        binding.validate()
        manifest = runtime.installation_manifest(self._root)
        if (
            os.getpid() != self._pid
            or self._writer.installation_root != self._root
            or manifest["identity"] != binding.installation_id
            or manifest["storage_uuid"] != binding.storage_id
            or self._authorized(binding) is not True
        ):
            raise Refusal("retirement_authority_unavailable")

    def _observe(
        self, binding: DispatchBinding, deadline: float
    ) -> WriterObjectRetiredObservation:
        self._authorize(binding)
        result = self._writer.observe_retired_locked(
            binding.client_id, permit_remove=self._permit_remove
        )
        anchor = result.anchor
        if (anchor.installation_id, anchor.client_id, anchor.storage_id) != (
            binding.installation_id,
            binding.client_id,
            binding.storage_id,
        ) or self._permit_archive(binding, anchor) is not True:
            raise Refusal("retirement_archive_unqualified")
        self._authorize(binding)
        # A permit may await/re-enter local policy; refresh real kernel/daemon evidence after it.
        current = self._writer.observe_retired_locked(
            binding.client_id, permit_remove=self._permit_remove
        )
        if current.anchor != anchor or current.daemon != result.daemon:
            raise Refusal("retirement_writer_changed")
        self._fresh(current.observed_at_ms)
        if self._clock() > deadline:
            raise Refusal("retirement_observation_timeout")
        return current

    def _fresh(self, stamp: int) -> None:
        now = self._now()
        if (
            type(stamp) is not int
            or type(now) is not int
            or not 0 <= stamp <= now <= 9007199254740991
            or now - stamp > 5000
        ):
            raise Refusal("retirement_observation_stale")

    @staticmethod
    def _history(db: sqlite3.Connection, binding: DispatchBinding) -> str:
        if db.execute(
            "SELECT version,installation,storage FROM runtime WHERE id=1"
        ).fetchone() != (1, binding.installation_id, binding.storage_id):
            raise Refusal("retirement_authority_unavailable")
        row = db.execute(
            "SELECT binding,state FROM dispatches WHERE attempt=?",
            (binding.attempt_id,),
        ).fetchone()
        if row not in ((binding.encode(), "started"), (binding.encode(), "retired")):
            raise Refusal("retirement_dispatch_mismatch")
        if (
            db.execute(
                "SELECT 1 FROM writer_fences WHERE client<>? AND state NOT IN ('fenced','retired') LIMIT 1",
                (binding.client_id,),
            ).fetchone()
            is not None
        ):
            raise Refusal("retirement_other_writer")
        if (
            db.execute(
                "SELECT 1 FROM dispatches WHERE attempt<>? AND state<>'retired' LIMIT 1",
                (binding.attempt_id,),
            ).fetchone()
            is not None
        ):
            raise Refusal("retirement_other_registration")
        return str(row[1])

    def reconcile(self, binding: DispatchBinding) -> DispatchRetirementReceipt:
        """Resume the same write-ahead archive or reobserve durable positive finality.

        Call only after explicit object retirement. This operation never removes/stops a
        container, contacts a provider, creates fresh configuration or releases payload bytes.
        """
        try:
            self._authorize(binding)
            with runtime.locked(self._root):
                self._authorize(binding)
                with operator_database(self._root) as db:
                    state = self._history(db, binding)
                    deadline = self._clock() + 30
                    observed = self._observe(binding, deadline)
                    anchor = observed.anchor
                    record = db.execute(
                        "SELECT anchor,binding,state FROM provider_retirements WHERE client=?",
                        (binding.client_id,),
                    ).fetchone()
                    if record is None:
                        if state != "started":
                            raise Refusal("retirement_history_invalid")
                        db.execute("BEGIN IMMEDIATE")
                        db.execute(
                            "INSERT INTO provider_retirements VALUES (?,?,?,'archiving')",
                            (binding.client_id, anchor.encode(), binding.encode()),
                        )
                        db.execute("COMMIT")
                        record = (anchor.encode(), binding.encode(), "archiving")
                    if record not in (
                        (anchor.encode(), binding.encode(), "archiving"),
                        (anchor.encode(), binding.encode(), "complete"),
                    ) or (state == "retired") != (record[2] == "complete"):
                        raise Refusal("retirement_history_invalid")
                    identity = (anchor.config_device, anchor.config_inode)
                    if record[2] == "archiving":
                        self._observe(binding, deadline)
                        archive_configuration(self._root, binding.client_id, identity)
                    observed = self._observe(binding, deadline)
                    observe_archived_configuration(
                        self._root, binding.client_id, identity
                    )
                    if state == "started":
                        db.execute("BEGIN IMMEDIATE")
                        if self._history(db, binding) != "started":
                            raise Refusal("retirement_history_invalid")
                        if (
                            db.execute(
                                "UPDATE dispatches SET state='retired' WHERE attempt=? AND binding=? AND state='started'",
                                (binding.attempt_id, binding.encode()),
                            ).rowcount
                            != 1
                            or db.execute(
                                "UPDATE provider_retirements SET state='complete' WHERE client=? AND anchor=? AND binding=? AND state='archiving'",
                                (binding.client_id, anchor.encode(), binding.encode()),
                            ).rowcount
                            != 1
                        ):
                            raise Refusal("retirement_history_invalid")
                        db.execute("COMMIT")
                    observed = self._observe(binding, deadline)
                    observe_archived_configuration(
                        self._root, binding.client_id, identity
                    )
                    self._fresh(observed.observed_at_ms)
                    if self._clock() > deadline:
                        raise Refusal("retirement_observation_timeout")
                    return DispatchRetirementReceipt(
                        binding, observed, observed.observed_at_ms
                    )
        except (OSError, sqlite3.Error, ValueError, UnicodeError, TypeError, KeyError):
            raise Refusal("retirement_state_unavailable") from None
