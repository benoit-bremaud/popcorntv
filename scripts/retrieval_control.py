"""Journal fixed native transfer commands; unknown effects never authorize another write."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import local_retrieval as runtime
from retrieval_client import (
    ControlOperation,
    ControlWireReceipt,
    Executor,
    PrivateClientSession,
    bounded_exchange,
)
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding, operator_database
from retrieval_rate_grant import NativeRateGrantInspector
from retrieval_registration import (
    KnownRegistrationJob,
    RegistrationAuthority,
    _client_bytes,
    _fresh,
    _hash,
    _integer,
    _inventory,
    _preferences,
    _record,
    _uuid,
)
from retrieval_relocation import RelocationDestination
from retrieval_runtime import WritableRuntimeInspector
from retrieval_source_pin import SourcePinInspector

# The control socket refuses a frame older than 5 s, by the wall clock, before the history is read, and
# the server never resends one. Kept rows only answer a repeat inside that window.
KEPT_COMMANDS = 64


@dataclass(frozen=True, repr=False)
class NativeControlAuthority:
    """Independent local authority, never telemetry copied from a client response.

    Writable-view qualification includes the exact accepted generation and live pin,
    physical project quota, inherited guard and tracked native writer lifetime. The
    maximum rate is the independently reconciled scheduler grant; zero withdraws
    new starts/rate writes without preventing ownership-qualified reads and stops.
    """

    registration: RegistrationAuthority
    writable_view_qualified: bool
    maximum_rate: int


class NativeTransferController:
    """Actual private wire/journal composition; listener and native proof construction stay separate."""

    @property
    def installation_root(self) -> Path:
        """Bind private transport resolution to the controller's exact local installation."""
        return self._root.absolute()

    @property
    def source_inspector(self) -> SourcePinInspector | None:
        """Concrete ledger inspection is mandatory for the application socket composition."""
        return self._source

    def __init__(
        self,
        root: Path,
        authority: Callable[
            [DispatchBinding, RelocationDestination], NativeControlAuthority
        ],
        password: Callable[[], str],
        permit: Callable[
            [
                DispatchBinding,
                RelocationDestination,
                ControlOperation | None,
                int | None,
            ],
            bool,
        ],
        *,
        source: SourcePinInspector | None = None,
        runtime_inspector: WritableRuntimeInspector | None = None,
        grants: NativeRateGrantInspector | None = None,
        execute: Executor = bounded_exchange,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._root, self._provider, self._password, self._permit = (
            root.absolute(),
            authority,
            password,
            permit,
        )
        if source is not None and (
            not isinstance(source, SourcePinInspector)
            or source.installation_root != self._root
        ):
            raise Refusal("control_source_scope_invalid")
        if runtime_inspector is not None and (
            not isinstance(runtime_inspector, WritableRuntimeInspector)
            or runtime_inspector.installation_root != self._root
            or runtime_inspector.source_inspector is not source
        ):
            raise Refusal("control_runtime_scope_invalid")
        if grants is not None and (
            not isinstance(grants, NativeRateGrantInspector)
            or grants.installation_root != self._root
            or grants.source_inspector is not source
        ):
            raise Refusal("control_rate_grant_scope_invalid")
        self._grants = grants
        self._source, self._runtime = source, runtime_inspector
        self._execute, self._now, self._clock, self._sleep, self._pid = (
            execute,
            now,
            monotonic,
            sleep,
            os.getpid(),
        )

    @contextmanager
    def _scope(
        self,
        binding: DispatchBinding,
        destination: RelocationDestination,
        deadline: float,
    ) -> Iterator[sqlite3.Connection]:
        try:
            with runtime.locked(self._root):
                # Qualify before opening a journal that may need SQLite recovery writes.
                self._authority(binding, destination, deadline)
                with operator_database(self._root) as db:
                    yield db
        except (OSError, sqlite3.Error, UnicodeError, ValueError, TypeError, KeyError):
            raise Refusal("control_state_unavailable") from None

    def _authority(
        self,
        binding: DispatchBinding,
        destination: RelocationDestination,
        deadline: float,
    ) -> NativeControlAuthority:
        binding.validate()
        destination.encode()
        if os.getpid() != self._pid or self._clock() >= deadline:
            raise Refusal("control_scope_unavailable")
        proof = self._provider(binding, destination)
        if not isinstance(proof, NativeControlAuthority) or not isinstance(
            proof.registration, RegistrationAuthority
        ):
            raise Refusal("control_authority_invalid")
        base = proof.registration
        _fresh(base.observed_at_ms, self._now())
        if (
            base.binding != binding
            or base.payload_writes_blocked is not False
            or base.source_policy_enforced is not True
            or base.credentials_current is not True
            or type(base.vpn_ready) is not bool
            or type(base.rate_policy_enforced) is not bool
            or proof.writable_view_qualified is not True
            or type(proof.maximum_rate) is not int
            or not 0 <= proof.maximum_rate <= 2147483647
            or type(base.other_jobs) is not tuple
            or len(base.other_jobs) > 128
            or destination.generation_id == binding.attempt_id
        ):
            raise Refusal("control_authority_unqualified")
        references, attempts, directories = (
            {binding.reference},
            {binding.attempt_id},
            {binding.attempt_id, destination.generation_id},
        )
        for job in base.other_jobs:
            if not isinstance(job, KnownRegistrationJob):
                raise Refusal("control_inventory_invalid")
            _hash(job.reference)
            _uuid(job.attempt_id)
            _uuid(job.directory_id)
            if (
                job.reference in references
                or job.attempt_id in attempts
                or job.directory_id in directories
            ):
                raise Refusal("control_inventory_invalid")
            references.add(job.reference)
            attempts.add(job.attempt_id)
            directories.add(job.directory_id)
        if self._source is not None:
            measured = (
                self._source.observe_locked(binding, destination)
                if self._runtime is None
                else self._runtime.observe_locked(binding, destination)
            )
            base = replace(
                base, observed_at_ms=min(base.observed_at_ms, measured.observed_at_ms)
            )
            _fresh(base.observed_at_ms, self._now())
            proof = replace(proof, registration=base)
        if self._grants is not None:
            observed_grant = self._grants.observe_locked(binding, destination)
            if observed_grant.maximum_rate > proof.maximum_rate:
                raise Refusal("control_rate_grant_ceiling_changed")
            proof = replace(proof, maximum_rate=observed_grant.maximum_rate)
        manifest = runtime.installation_manifest(self._root)
        if (manifest["identity"], manifest["storage_uuid"]) != (
            binding.installation_id,
            binding.storage_id,
        ):
            raise Refusal("control_installation_changed")
        if (
            self._permit(binding, destination, None, None) is not True
            or runtime.installation_manifest(self._root) != manifest
        ):
            raise Refusal("control_scope_unqualified")
        if self._clock() >= deadline:
            raise Refusal("control_scope_unavailable")
        return proof

    @staticmethod
    def _history(
        db: sqlite3.Connection,
        binding: DispatchBinding,
        destination: RelocationDestination,
        *,
        mutation: bool = False,
    ) -> None:
        if (
            mutation
            and db.execute(
                "SELECT 1 FROM promotions WHERE state='started' LIMIT 1"
            ).fetchone()
            is not None
        ):
            raise Refusal("control_promotion_unsettled")
        if mutation and db.execute(
            "SELECT binding,destination,state FROM promotions WHERE client=?",
            (binding.client_id,),
        ).fetchone() != (binding.encode(), destination.encode(), "complete"):
            raise Refusal("control_promotion_unqualified")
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
            or db.execute(
                "SELECT 1 FROM dispatches WHERE state='started' LIMIT 1"
            ).fetchone()
            is not None
            or db.execute(
                "SELECT 1 FROM relocations WHERE state='started' LIMIT 1"
            ).fetchone()
            is not None
            or db.execute("SELECT 1 FROM provider_retirements LIMIT 1").fetchone()
            is not None
            or db.execute(
                "SELECT 1 FROM writer_fences WHERE client=? AND state<>'running'",
                (binding.client_id,),
            ).fetchone()
            is not None
        ):
            raise Refusal("control_history_unqualified")

    def _collect(
        self,
        binding: DispatchBinding,
        destination: RelocationDestination,
        deadline: float,
    ) -> bytes:
        first = self._authority(binding, destination, deadline)
        started = self._clock()
        client = PrivateClientSession(
            binding.client_id,
            lambda: self._authority(binding, destination, deadline) is not None,
            execute=self._execute,
        )
        try:
            client.login(self._password())
            _preferences(client.read("preferences"))
            original = _inventory(
                binding,
                first.registration,
                client.read("torrents"),
                "payload",
                False,
                destination.generation_id,
            )
            if original is None:
                raise Refusal("control_transfer_missing")
            properties = client.read("properties", binding.reference)
            files = client.read("files", binding.reference)
            hashes = client.read("piece_hashes", binding.reference)
            states = client.read("piece_states", binding.reference)
            current = _inventory(
                binding,
                first.registration,
                client.read("torrents"),
                "payload",
                False,
                destination.generation_id,
            )
            last = self._authority(binding, destination, deadline)
            if (
                current is None
                or last.registration.other_jobs != first.registration.other_jobs
                or self._clock() - started > 5
            ):
                raise Refusal("control_snapshot_changed")
            observed = min(
                first.registration.observed_at_ms, last.registration.observed_at_ms
            )
            _fresh(observed, self._now())
            if (
                first.registration.vpn_ready,
                first.registration.rate_policy_enforced,
                first.maximum_rate,
            ) != (
                last.registration.vpn_ready,
                last.registration.rate_policy_enforced,
                last.maximum_rate,
            ):
                raise Refusal("control_snapshot_changed")
            return _client_bytes(
                binding,
                last.registration,
                current,
                properties,
                files,
                hashes,
                states,
                "payload",
                observed,
                destination.generation_id,
                stopped_empty=False,
            )
        finally:
            client.close()

    def observe(
        self, binding: DispatchBinding, destination: RelocationDestination
    ) -> bytes:
        """Read exact transfer state without clearing an unresolved command."""
        deadline = self._clock() + 10
        with self._scope(binding, destination, deadline) as db:
            self._history(db, binding, destination)
            return self._collect(binding, destination, deadline)

    def supervise(
        self, binding: DispatchBinding, destination: RelocationDestination
    ) -> None:
        """Requalify the idle writable client without an application request or any transfer mutation."""
        deadline = self._clock() + 10
        with self._scope(binding, destination, deadline) as db:
            self._history(db, binding, destination, mutation=True)
            if any(
                db.execute(
                    f"SELECT 1 FROM {table} WHERE state='started' LIMIT 1"
                ).fetchone()
                is not None
                for table in ("dispatches", "relocations", "promotions", "controls")
            ):
                raise Refusal("control_supervision_unsettled")
            packet = self._collect(binding, destination, deadline)
            proof = self._authority(binding, destination, deadline)
            info = self._info(packet)
            properties = _record(_record(json.loads(packet)).get("properties"))
            stopped = info.get("state") in ("stoppedDL", "stoppedUP")
            running = info.get("state") in (
                "downloading",
                "stalledDL",
                "uploading",
                "stalledUP",
            )
            if (
                proof.registration.vpn_ready is not True
                or proof.registration.rate_policy_enforced is not True
                or not self._rate_confirmed(packet)
                or not (stopped or running)
                or (
                    running
                    and (
                        not 0 < _integer(info.get("dl_limit"), -1) <= proof.maximum_rate
                        or properties.get("dl_limit") != info.get("dl_limit")
                    )
                )
            ):
                raise Refusal("control_supervision_withdrawn")

    @staticmethod
    def _rate_confirmed(packet: bytes) -> bool:
        return (
            _record(_record(json.loads(packet)).get("authority")).get(
                "ratePolicyEnforced"
            )
            is True
        )

    @staticmethod
    def _info(packet: bytes) -> dict[str, object]:
        value: object = json.loads(packet)
        items = _record(value).get("info")
        if not isinstance(items, list) or len(items) != 1:
            raise Refusal("control_snapshot_invalid")
        return _record(items[0])

    @staticmethod
    def _matches(packet: bytes, operation: ControlOperation, rate: int | None) -> bool:
        value: object = json.loads(packet)
        info = NativeTransferController._info(packet)
        properties = _record(_record(value).get("properties"))
        if operation == "stop":
            return info["state"] in ("stoppedDL", "stoppedUP")
        if not NativeTransferController._rate_confirmed(packet):
            return False
        if operation == "set_rate":
            return info["dl_limit"] == rate and properties["dl_limit"] == rate
        return (
            info["state"] in ("downloading", "stalledDL", "uploading", "stalledUP")
            and _integer(info.get("dl_limit"), -1) > 0
        )

    def apply(
        self,
        request: str,
        binding: DispatchBinding,
        destination: RelocationDestination,
        operation: ControlOperation,
        rate: int | None = None,
    ) -> bytes:
        """Write once per kept UUID; completed lookup reads, unknown outcomes never replay.

        Each new command removes the finished ones beyond the last `KEPT_COMMANDS`.
        """
        _uuid(request)
        if (
            operation not in ("stop", "start", "set_rate")
            or (
                operation == "set_rate"
                and (type(rate) is not int or not 1 <= rate <= 2147483647)
            )
            or (operation != "set_rate" and rate is not None)
        ):
            raise Refusal("control_request_invalid")
        deadline = self._clock() + 10
        wanted = (binding.encode(), destination.encode(), operation, rate)
        with self._scope(binding, destination, deadline) as db:
            self._history(db, binding, destination, mutation=True)
            existing = db.execute(
                "SELECT binding,destination,operation,rate,state FROM controls WHERE request=?",
                (request,),
            ).fetchone()
            if existing is not None:
                if existing[:4] != wanted or existing[4] != "complete":
                    raise Refusal("control_recovery_required")
                return self._collect(binding, destination, deadline)
            if (
                db.execute(
                    "SELECT 1 FROM controls WHERE state='started' LIMIT 1"
                ).fetchone()
                is not None
            ):
                raise Refusal("control_recovery_required")
            packet = self._collect(binding, destination, deadline)
            proof = self._authority(binding, destination, deadline)
            info = self._info(packet)
            if operation != "stop" and (
                not proof.registration.vpn_ready
                or not proof.registration.rate_policy_enforced
                or not self._rate_confirmed(packet)
                or info["seq_dl"] is not True
                or info["state"] in ("error", "missingFiles")
                or (rate is not None and rate > proof.maximum_rate)
                or (
                    operation == "start"
                    and not 1
                    <= _integer(info.get("dl_limit"), -1)
                    <= proof.maximum_rate
                )
            ):
                raise Refusal("control_grant_unqualified")
            current_rate = _integer(info.get("dl_limit"), -1)
            if self._grants is not None and not self._grants.permits_locked(
                binding, destination, operation, rate, current_rate
            ):
                raise Refusal("control_rate_grant_unqualified")
            if self._permit(binding, destination, operation, rate) is not True:
                raise Refusal("control_grant_unqualified")
            self._history(db, binding, destination, mutation=True)
            db.execute("BEGIN IMMEDIATE")
            # The newest row always stays, so `rowid` keeps the order of the commands.
            db.execute(
                "DELETE FROM controls WHERE state='complete' AND rowid NOT IN (SELECT rowid FROM controls WHERE state='complete' ORDER BY rowid DESC LIMIT ?)",
                (KEPT_COMMANDS,),
            )
            db.execute(
                "INSERT INTO controls(request,binding,destination,operation,rate,state) VALUES (?,?,?,?,?,'started')",
                (request, *wanted),
            )
            db.execute("COMMIT")
            used, granted, active = False, False, True

            def wire_permit() -> bool:
                nonlocal used, granted
                if used or not active or os.getpid() != self._pid:
                    granted = False
                    return False
                used = True
                fresh = self._authority(binding, destination, deadline)
                self._history(db, binding, destination, mutation=True)
                if operation != "stop" and (
                    not fresh.registration.vpn_ready
                    or not fresh.registration.rate_policy_enforced
                    or fresh.maximum_rate != proof.maximum_rate
                ):
                    return False
                if self._grants is not None and not self._grants.permits_locked(
                    binding, destination, operation, rate, current_rate
                ):
                    return False
                granted = self._permit(
                    binding, destination, operation, rate
                ) is True and db.execute(
                    "SELECT binding,destination,operation,rate,state FROM controls WHERE request=?",
                    (request,),
                ).fetchone() == (*wanted, "started")
                return granted

            client = PrivateClientSession(
                binding.client_id,
                lambda: self._authority(binding, destination, deadline) is not None,
                execute=self._execute,
            )
            try:
                client.login(self._password())
                receipt = client.control(
                    operation, binding.reference, wire_permit, rate=rate
                )
                if (
                    not used
                    or not granted
                    or not isinstance(receipt, ControlWireReceipt)
                    or (
                        receipt.container_id,
                        receipt.operation,
                        receipt.selector,
                        receipt.rate,
                    )
                    != (binding.client_id, operation, binding.reference, rate)
                    or receipt.permit is not wire_permit
                ):
                    raise Refusal("control_wire_unconfirmed")
            finally:
                active = False
                client.close()
            for attempt in range(5):
                packet = self._collect(binding, destination, deadline)
                if self._matches(packet, operation, rate):
                    self._authority(binding, destination, deadline)
                    self._history(db, binding, destination, mutation=True)
                    db.execute("BEGIN IMMEDIATE")
                    changed = db.execute(
                        "UPDATE controls SET state='complete' WHERE request=? AND binding=? AND destination=? AND operation=? AND rate IS ? AND state='started'",
                        (request, *wanted),
                    ).rowcount
                    if changed != 1:
                        raise Refusal("control_history_changed")
                    db.execute("COMMIT")
                    return self._collect(binding, destination, deadline)
                if attempt < 4:
                    self._sleep(0.1)
            raise Refusal("control_readback_unconfirmed")
