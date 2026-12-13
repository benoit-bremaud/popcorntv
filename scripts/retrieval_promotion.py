"""Journal one exact payload-mount transition; unknown effects never authorize a replay."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import local_retrieval as runtime
from retrieval_client import Executor, bounded_exchange
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding, operator_database
from retrieval_registration import StoppedRegistrationController, _fresh
from retrieval_relocation import RelocationDestination
from retrieval_view import (
    GuardedClientProfile,
    RegistrationViewObservation,
    WritableViewObservation,
)
from retrieval_writer import WriterAnchor

if TYPE_CHECKING:
    from retrieval_source_pin import SourcePinInspector


@dataclass(frozen=True, repr=False)
class PromotionAuthority:
    """Independent local gates, never booleans copied from client or helper telemetry.

    The provider must freshly verify the accepted source/pin, physical enforcement,
    every payload writer, network policy and the recorded running writer incarnation.
    Constructing this value is not qualification; runtime construction remains separate.
    """

    observed_at_ms: int
    profile: GuardedClientProfile
    project_id: int
    writer: WriterAnchor
    source_and_pin_qualified: bool
    physical_quota_qualified: bool
    all_writers_guarded: bool
    network_policy_qualified: bool

    def identity(self) -> str:
        return json.dumps(
            [self.profile.fingerprint(), self.project_id, self.writer.encode()],
            separators=(",", ":"),
        )


def _origin(view: RegistrationViewObservation | WritableViewObservation) -> str:
    value = asdict(view)
    value.pop("observed_at_ms")
    value.pop("guard_profile_fingerprint", None)
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _wire(
    client: str,
    grant: bytes,
    permit: Callable[[], bool],
    execute: Executor,
    now: Callable[[], int],
) -> None:
    # This function is not a CLI: only the journaled operator controller calls it.
    if permit() is not True:
        raise Refusal("promotion_wire_denied")
    raw = execute(
        [
            "docker",
            "exec",
            "--privileged",
            "--user",
            "0:0",
            "-i",
            client,
            "/usr/local/bin/client-view-promote",
        ],
        grant,
        4096,
    )
    expected: object = json.loads(grant)
    if not isinstance(expected, dict):
        raise Refusal("promotion_grant_invalid")
    expected["writable"] = True
    canonical = json.dumps(expected, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )
    if raw != canonical:
        raise Refusal("promotion_foreground_unconfirmed")
    expiry = expected["validUntilMs"]
    stamp = now()
    if (
        type(expiry) is not int
        or type(stamp) is not int
        or not expected["issuedAtMs"] <= stamp < expiry
    ):
        raise Refusal("promotion_foreground_expired")


class MountPromotionController:
    """Compose durable intent, finite fixed helper and separate actual writable observation.

    Callbacks run under the installation lock. They must use independent qualified
    policy and the real bounded observers; neither a listener nor an activation path
    is provided here. No callback may grant authority from a helper receipt alone.
    """

    def __init__(
        self,
        root: Path,
        authority: Callable[
            [DispatchBinding, RelocationDestination], PromotionAuthority
        ],
        readonly: Callable[[DispatchBinding], RegistrationViewObservation],
        writable: Callable[[DispatchBinding], WritableViewObservation],
        stopped: StoppedRegistrationController,
        permit: Callable[[DispatchBinding, RelocationDestination], bool],
        *,
        source: SourcePinInspector | None = None,
        execute: Executor = bounded_exchange,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._root, self._provider, self._readonly, self._writable = (
            root.absolute(),
            authority,
            readonly,
            writable,
        )
        from retrieval_source_pin import SourcePinInspector

        if source is not None and (
            not isinstance(source, SourcePinInspector)
            or source.installation_root != self._root
        ):
            raise Refusal("preparation_source_scope_invalid")
        self._source = source
        self._stopped, self._permit, self._execute = stopped, permit, execute
        self._now, self._clock, self._pid = now, monotonic, os.getpid()

    @property
    def installation_root(self) -> Path:
        return self._root

    @property
    def source_inspector(self) -> SourcePinInspector | None:
        return self._source

    def _authority(
        self,
        binding: DispatchBinding,
        destination: RelocationDestination,
        deadline: float,
    ) -> PromotionAuthority:
        binding.validate()
        destination.encode()
        if os.getpid() != self._pid or self._clock() >= deadline:
            raise Refusal("promotion_scope_unavailable")
        manifest = runtime.installation_manifest(self._root)
        proof = self._provider(binding, destination)
        if (
            not isinstance(proof, PromotionAuthority)
            or not isinstance(proof.profile, GuardedClientProfile)
            or not isinstance(proof.writer, WriterAnchor)
        ):
            raise Refusal("promotion_authority_invalid")
        _fresh(proof.observed_at_ms, self._now())
        proof.identity()
        if (
            any(
                value is not True
                for value in (
                    proof.source_and_pin_qualified,
                    proof.physical_quota_qualified,
                    proof.all_writers_guarded,
                    proof.network_policy_qualified,
                )
            )
            or type(proof.project_id) is not int
            or not 1 <= proof.project_id <= 2**32 - 1
            or (
                proof.writer.installation_id,
                proof.writer.client_id,
                proof.writer.storage_id,
                proof.writer.client_image,
            )
            != (
                binding.installation_id,
                binding.client_id,
                binding.storage_id,
                proof.profile.image_id,
            )
            or destination.generation_id == binding.attempt_id
            or (manifest["identity"], manifest["storage_uuid"])
            != (binding.installation_id, binding.storage_id)
            or self._permit(binding, destination) is not True
            or runtime.installation_manifest(self._root) != manifest
            or self._clock() >= deadline
        ):
            raise Refusal("promotion_authority_unqualified")
        if self._source is not None:
            measured = self._source.observe_locked(binding, destination)
            if not measured.pins:
                raise Refusal("preparation_source_pin_unavailable")
        if self._clock() >= deadline:
            raise Refusal("promotion_scope_unavailable")
        return proof

    def _view(
        self,
        view: RegistrationViewObservation | WritableViewObservation,
        binding: DispatchBinding,
        proof: PromotionAuthority,
        *,
        writable: bool,
    ) -> None:
        expected = WritableViewObservation if writable else RegistrationViewObservation
        if not isinstance(view, expected) or view.binding != binding:
            raise Refusal("promotion_view_invalid")
        _fresh(view.observed_at_ms, self._now())
        if (
            any(
                type(value) is not int or not 0 < value < 2**64
                for value in (view.device, view.inode)
            )
            or any(
                type(value) is not int or not 0 < value <= 9007199254740991
                for value in (
                    view.payload_mount_id,
                    view.client_start_ticks,
                    view.gateway_start_ticks,
                )
            )
            or any(
                type(value) is not int or not 0 < value < 2**31
                for value in (view.client_pid, view.gateway_pid)
            )
            or re.fullmatch(r"mnt:\[[1-9][0-9]{0,19}\]", view.mount_namespace) is None
            or re.fullmatch(r"net:\[[1-9][0-9]{0,19}\]", binding.namespace_id) is None
            or re.fullmatch(r"[0-9a-f]{64}", view.gateway_id) is None
            or view.gateway_id == binding.client_id
            or (
                isinstance(view, WritableViewObservation)
                and view.guard_profile_fingerprint != proof.profile.fingerprint()
            )
        ):
            raise Refusal("promotion_view_invalid")

    @staticmethod
    def _history(
        db: sqlite3.Connection,
        binding: DispatchBinding,
        destination: RelocationDestination,
    ) -> None:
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
                "SELECT binding,destination,state FROM relocations WHERE attempt=?",
                (binding.attempt_id,),
            ).fetchone()
            != (binding.encode(), destination.encode(), "complete")
            or any(
                db.execute(
                    f"SELECT 1 FROM {table} WHERE state='started' LIMIT 1"
                ).fetchone()
                is not None
                for table in ("dispatches", "relocations", "controls")
            )
            or db.execute("SELECT 1 FROM provider_retirements LIMIT 1").fetchone()
            is not None
            or db.execute(
                "SELECT 1 FROM promotions WHERE state='started' AND client<>? LIMIT 1",
                (binding.client_id,),
            ).fetchone()
            is not None
        ):
            raise Refusal("promotion_history_unqualified")

    @staticmethod
    def _writer(
        db: sqlite3.Connection,
        binding: DispatchBinding,
        proof: PromotionAuthority,
        view: RegistrationViewObservation | WritableViewObservation,
    ) -> None:
        if db.execute(
            "SELECT anchor,state,launch_state,launch_pid,launch_ticks FROM writer_fences WHERE client=?",
            (binding.client_id,),
        ).fetchone() != (
            proof.writer.encode(),
            "running",
            "settled",
            view.client_pid,
            view.client_start_ticks,
        ):
            raise Refusal("promotion_writer_unqualified")
        if (
            db.execute(
                "SELECT 1 FROM writer_fences WHERE client<>? AND state NOT IN ('fenced','retired') LIMIT 1",
                (binding.client_id,),
            ).fetchone()
            is not None
        ):
            raise Refusal("promotion_writer_unqualified")

    def _readback(
        self,
        db: sqlite3.Connection,
        binding: DispatchBinding,
        destination: RelocationDestination,
        proof: PromotionAuthority,
        origin: str,
        deadline: float,
    ) -> WritableViewObservation:
        view = self._writable(binding)
        self._view(view, binding, proof, writable=True)
        fresh = self._authority(binding, destination, deadline)
        self._view(view, binding, fresh, writable=True)
        self._history(db, binding, destination)
        self._writer(db, binding, fresh, view)
        if (
            fresh.identity() != proof.identity()
            or _origin(view) != origin
            or view.device != destination.device
        ):
            raise Refusal("promotion_readback_changed")
        _fresh(view.observed_at_ms, self._now())
        if self._clock() >= deadline:
            raise Refusal("promotion_scope_unavailable")
        return view

    def promote(
        self, binding: DispatchBinding, destination: RelocationDestination
    ) -> WritableViewObservation:
        """Issue at most once per exact client; completed lookup only freshly reobserves."""
        deadline = self._clock() + 30
        try:
            with runtime.locked(self._root):
                proof = self._authority(binding, destination, deadline)
                with operator_database(self._root) as db:
                    self._history(db, binding, destination)
                    row = db.execute(
                        "SELECT binding,destination,policy,origin,state FROM promotions WHERE client=?",
                        (binding.client_id,),
                    ).fetchone()
                    wanted = (binding.encode(), destination.encode(), proof.identity())
                    if row is not None:
                        if (
                            row[:3] != wanted
                            or row[4] != "complete"
                            or not isinstance(row[3], str)
                        ):
                            raise Refusal("promotion_recovery_required")
                        return self._readback(
                            db, binding, destination, proof, row[3], deadline
                        )
                    if (
                        db.execute("SELECT count(*) FROM promotions").fetchone()[0]
                        >= 1024
                    ):
                        raise Refusal("promotion_history_budget")
                    stopped = self._stopped.observe_stopped_locked(
                        binding, destination.generation_id
                    )
                    if stopped.binding != binding:
                        raise Refusal("promotion_stopped_unconfirmed")
                    _fresh(stopped.observed_at_ms, self._now())
                    before = self._readonly(binding)
                    self._view(before, binding, proof, writable=False)
                    fresh = self._authority(binding, destination, deadline)
                    self._view(before, binding, fresh, writable=False)
                    if (
                        fresh.identity() != proof.identity()
                        or before.device != destination.device
                    ):
                        raise Refusal("promotion_policy_changed")
                    self._history(db, binding, destination)
                    self._writer(db, binding, fresh, before)
                    stamp = self._now()
                    _fresh(stopped.observed_at_ms, stamp)
                    if stamp > 9007199254740991 - 5000:
                        raise Refusal("promotion_grant_invalid")
                    grant = json.dumps(
                        {
                            "device": str(before.device),
                            "inode": str(before.inode),
                            "issuedAtMs": stamp,
                            "mountId": before.payload_mount_id,
                            "mountNamespace": before.mount_namespace,
                            "networkNamespace": binding.namespace_id,
                            "projectId": fresh.project_id,
                            "uid": 1000,
                            "validUntilMs": stamp + 5000,
                            "version": 1,
                        },
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode("ascii")
                    origin = _origin(before)
                    db.execute("BEGIN IMMEDIATE")
                    db.execute(
                        "INSERT INTO promotions VALUES (?,?,?,?,?,?,'started')",
                        (binding.client_id, *wanted, origin, grant.decode("ascii")),
                    )
                    db.execute("COMMIT")
                    active, used = True, False

                    def wire_permit() -> bool:
                        nonlocal used
                        if used or not active or os.getpid() != self._pid:
                            return False
                        used = True
                        _fresh(fresh.observed_at_ms, self._now())
                        _fresh(before.observed_at_ms, self._now())
                        self._history(db, binding, destination)
                        return (
                            self._clock() < deadline
                            and self._permit(binding, destination) is True
                            and db.execute(
                                "SELECT binding,destination,policy,origin,grant,state FROM promotions WHERE client=?",
                                (binding.client_id,),
                            ).fetchone()
                            == (*wanted, origin, grant.decode("ascii"), "started")
                        )

                    try:
                        _wire(
                            binding.client_id,
                            grant,
                            wire_permit,
                            self._execute,
                            self._now,
                        )
                        if not used:
                            raise Refusal("promotion_foreground_unconfirmed")
                    finally:
                        active = False
                    observed = self._readback(
                        db, binding, destination, fresh, origin, deadline
                    )
                    db.execute("BEGIN IMMEDIATE")
                    changed = db.execute(
                        "UPDATE promotions SET state='complete' WHERE client=? AND binding=? AND destination=? AND policy=? AND origin=? AND grant=? AND state='started'",
                        (binding.client_id, *wanted, origin, grant.decode("ascii")),
                    ).rowcount
                    if changed != 1:
                        raise Refusal("promotion_state_changed")
                    db.execute("COMMIT")
                    return observed
        except (OSError, sqlite3.Error, UnicodeError, ValueError, TypeError, KeyError):
            raise Refusal("promotion_state_unavailable") from None
