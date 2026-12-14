"""Construct native command authority from real readers and mandatory independent enforcement facts."""

from __future__ import annotations

import hashlib
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

import local_retrieval as runtime
from retrieval_client import (
    ControlOperation,
    Executor,
    PrivateClientSession,
    bounded_exchange,
)
from retrieval_config import Refusal, private_file
from retrieval_control import NativeControlAuthority, NativeTransferController
from retrieval_dispatch import DispatchBinding, _decode_binding, operator_database
from retrieval_native_preparation import NativePreparationBridge
from retrieval_native_registration import NativeRegistrationBridge
from retrieval_native_socket import (
    NativeControlService,
    NativeSocketCredential,
    NativeSourceObservation,
    _encode,
)
from retrieval_promotion import MountPromotionController, PromotionAuthority
from retrieval_rate_grant import NativeRateGrantInspector
from retrieval_readonly_runtime import ReadonlyRuntimeInspector
from retrieval_registration import (
    KnownRegistrationJob,
    RegistrationAuthority,
    StoppedRegistrationController,
    _fresh,
    _headers,
    _preferences,
)
from retrieval_relocation import RelocationDestination, StoppedRelocationController
from retrieval_runtime import ReadonlyPreparationInspector, WritableRuntimeInspector
from retrieval_source_pin import SourcePinInspector
from retrieval_view import (
    GuardedClientProfile,
    RegistrationViewObservation,
    WritableViewObservation,
    _json,
    _read,
    _record,
    process_membership,
)
from retrieval_writer import WriterIncarnation


@dataclass(frozen=True, repr=False)
class NativeEnforcementObservation:
    """Trusted independent reader output, never a helper receipt or client-supplied policy.

    This port must qualify the actual immutable images, physical enforcement, every writer
    and external process lifetime. No production reader/default approval is provided here.
    The disposable fixture cannot construct this observation for a real installation.
    """

    observed_at_ms: int
    writer: WriterIncarnation
    profile: GuardedClientProfile
    root_device: int
    root_inode: int
    project_id: int
    physical_quota_qualified: bool
    all_writers_guarded: bool
    lifetime_qualified: bool
    source_policy_enforced: bool
    rate_policy_enforced: bool
    # Only an independent policy reader may attest the proxy endpoint and limits.
    source: NativeSourceObservation | None = None


class NativeAuthorityProvider:
    """Use under the native lifecycle lock; observations never bypass each controller's journal."""

    def __init__(
        self,
        readonly_runtime: ReadonlyRuntimeInspector,
        preparation: ReadonlyPreparationInspector,
        writable_runtime: WritableRuntimeInspector,
        enforcement: Callable[
            [DispatchBinding, RelocationDestination | None],
            NativeEnforcementObservation,
        ],
        maximum_rate: int,
        *,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if (
            not isinstance(readonly_runtime, ReadonlyRuntimeInspector)
            or not isinstance(preparation, ReadonlyPreparationInspector)
            or not isinstance(writable_runtime, WritableRuntimeInspector)
            or preparation.runtime_inspector is not readonly_runtime
            or preparation.source_inspector is not writable_runtime.source_inspector
            or readonly_runtime.writer is not writable_runtime.writer
            or readonly_runtime.profile != writable_runtime.profile
            or readonly_runtime.installation_root != writable_runtime.installation_root
            or not callable(enforcement)
            or type(maximum_rate) is not int
            or not 1 <= maximum_rate <= 2147483647
        ):
            raise Refusal("native_authority_configuration")
        self._readonly, self._preparation, self._writable = (
            readonly_runtime,
            preparation,
            writable_runtime,
        )
        self._enforcement, self._maximum = enforcement, maximum_rate
        self._now, self._clock, self._pid = now, monotonic, os.getpid()

    @property
    def installation_root(self) -> Path:
        return self._readonly.installation_root

    @property
    def source_inspector(self) -> SourcePinInspector:
        return self._writable.source_inspector

    def _budget(self, started: float) -> None:
        if self._pid != os.getpid() or self._clock() - started >= 5:
            raise Refusal("native_authority_deadline")

    def password(self) -> str:
        """Fixed private installation credentials; never taken from an application request."""
        try:
            manifest = runtime.installation_manifest(self.installation_root)
            runtime.verify_runtime_files(self.installation_root, manifest)
            password = private_file(self.installation_root / "password", 128)
            if re.fullmatch(r"[a-f0-9]{64}", password) is None:
                raise Refusal("native_authority_credentials_invalid")
            return password
        except (OSError, ValueError, UnicodeError, TypeError, KeyError):
            raise Refusal("native_authority_credentials_unavailable") from None

    def _qualify(
        self,
        binding: DispatchBinding,
        destination: RelocationDestination | None,
        writer: WriterIncarnation,
        device: int,
        inode: int,
    ) -> NativeEnforcementObservation:
        binding.validate()
        proof = self._enforcement(binding, destination)
        if (
            not isinstance(proof, NativeEnforcementObservation)
            or not isinstance(proof.writer, WriterIncarnation)
            or not isinstance(proof.profile, GuardedClientProfile)
            or any(
                type(value) is not int or not 0 < value < 2**64
                for value in (proof.root_device, proof.root_inode)
            )
            or type(proof.physical_quota_qualified) is not bool
            or proof.writer != writer
            or proof.profile != self._readonly.profile
            or (proof.root_device, proof.root_inode) != (device, inode)
            or type(proof.project_id) is not int
            or proof.project_id != self._preparation.project_id
            or (
                writer.anchor.installation_id,
                writer.anchor.client_id,
                writer.anchor.storage_id,
            )
            != (binding.installation_id, binding.client_id, binding.storage_id)
            or any(
                value is not True
                for value in (
                    proof.all_writers_guarded,
                    proof.lifetime_qualified,
                    proof.source_policy_enforced,
                    proof.rate_policy_enforced,
                )
            )
            or (destination is not None and proof.physical_quota_qualified is not True)
        ):
            raise Refusal("native_enforcement_unqualified")
        self._readonly.verify_lifetime(writer)
        _fresh(proof.observed_at_ms, self._now())
        return proof

    def _other_jobs(
        self, binding: DispatchBinding, started: float
    ) -> tuple[KnownRegistrationJob, ...]:
        return tuple(
            KnownRegistrationJob(
                original.reference, original.attempt_id, destination.generation_id
            )
            for original, destination in self._jobs(binding, started, skip_current=True)
        )

    def _jobs(
        self, binding: DispatchBinding, started: float, *, skip_current: bool = False
    ) -> tuple[tuple[DispatchBinding, RelocationDestination], ...]:
        """Join completed native history to actual accepted cache sources; never infer empty inventory."""
        with operator_database(self.installation_root, readonly=True) as db:
            rows = db.execute(
                "SELECT attempt,binding,state FROM dispatches ORDER BY attempt LIMIT 130"
            ).fetchall()
            if len(rows) > 129:
                raise Refusal("native_authority_inventory_budget")
            known: list[tuple[DispatchBinding, RelocationDestination]] = []
            for attempt, encoded, state in rows:
                self._budget(started)
                original = _decode_binding(encoded)
                if attempt != original.attempt_id:
                    raise Refusal("native_authority_inventory_changed")
                if skip_current and attempt == binding.attempt_id:
                    if original != binding:
                        raise Refusal("native_authority_inventory_changed")
                    # The invoking controller alone checks ownership of its own pending intent.
                    continue
                if (original.installation_id, original.storage_id) != (
                    binding.installation_id,
                    binding.storage_id,
                ):
                    raise Refusal("native_authority_inventory_changed")
                if original.client_id != binding.client_id:
                    retired = db.execute(
                        "SELECT p.binding,p.anchor,p.state,w.anchor,w.state FROM provider_retirements p JOIN writer_fences w ON w.client=p.client WHERE p.client=?",
                        (original.client_id,),
                    ).fetchone()
                    if (
                        retired is not None
                        and retired[0] == encoded
                        and retired[1] == retired[3]
                        and retired[2] == "complete"
                        and retired[4] == "retired"
                    ):
                        continue
                    raise Refusal("native_authority_foreign_writer")
                if state != "complete" or (
                    original.installation_id,
                    original.storage_id,
                    original.namespace_id,
                ) != (
                    binding.installation_id,
                    binding.storage_id,
                    binding.namespace_id,
                ):
                    raise Refusal("native_authority_inventory_unsettled")
                moved = db.execute(
                    "SELECT binding,destination,state FROM relocations WHERE attempt=?",
                    (attempt,),
                ).fetchone()
                if moved is None or moved[0] != encoded or moved[2] != "complete":
                    raise Refusal("native_authority_inventory_unallocated")
                raw = _record(_json(moved[1]))
                if set(raw) != {"generation_id", "device", "inode", "directory_inode"}:
                    raise Refusal("native_authority_inventory_changed")
                destination = RelocationDestination(
                    cast(str, raw["generation_id"]),
                    cast(int, raw["device"]),
                    cast(int, raw["inode"]),
                    cast(int, raw["directory_inode"]),
                )
                if destination.encode() != moved[1]:
                    raise Refusal("native_authority_inventory_changed")
                self.source_inspector.observe_locked(original, destination)
                self._budget(started)
                known.append((original, destination))
            return tuple(known)

    def inventory(
        self, client: dict[str, object], digest: str, execute: Executor
    ) -> int:
        """Compare every settled selector and both live lists, including an empty client."""
        scope = self._readonly.inspection_binding
        if client != {
            "clientId": scope.client_id,
            "installationId": scope.installation_id,
            "namespaceId": scope.namespace_id,
            "storageId": scope.storage_id,
        }:
            raise Refusal("native_inventory_client")
        with runtime.locked(self.installation_root):
            started, stamp = self._clock(), self._now()
            jobs = self._jobs(scope, started)
            selectors = [
                {
                    "attemptId": b.attempt_id,
                    "backend": "qbittorrent",
                    "expectedBytes": b.expected_bytes,
                    "generationId": d.generation_id,
                    "layoutFingerprint": b.layout_fingerprint,
                    "sourceId": b.source_id,
                    "upstreamReference": b.reference,
                }
                for b, d in jobs
            ]
            expected = {b.reference: (b.attempt_id, d.generation_id) for b, d in jobs}
            if (
                hashlib.sha256(_encode(selectors)).hexdigest() != digest
                or len(expected) != len(jobs)
                or len({d.generation_id for _, d in jobs}) != len(jobs)
            ):
                raise Refusal("native_inventory_changed")

            def permitted() -> bool:
                self._budget(started)
                if jobs:
                    proof = self.control(*jobs[0])
                    if not proof.writable_view_qualified:
                        return False
                    authority = proof.registration
                else:
                    authority = self.registration(scope)
                    if not authority.payload_writes_blocked:
                        return False
                self._budget(started)
                return (
                    authority.vpn_ready
                    and authority.credentials_current
                    and authority.source_policy_enforced
                    and authority.rate_policy_enforced
                    and len(authority.other_jobs) == max(0, len(jobs) - 1)
                )

            session = PrivateClientSession(scope.client_id, permitted, execute=execute)
            try:
                session.login(self.password())
                _preferences(session.read("preferences"))
                for _ in range(2):
                    rows = session.read("torrents")
                    if not isinstance(rows, list) or len(rows) != len(expected):
                        raise Refusal("native_inventory_changed")
                    remaining = expected.copy()
                    for row in rows:
                        info = _record(row)
                        reference = info.get("hash")
                        if (
                            not isinstance(reference, str)
                            or reference not in remaining
                            or info.get("has_metadata") is not True
                        ):
                            raise Refusal("native_inventory_changed")
                        attempt, directory = remaining.pop(reference)
                        _headers(info, reference, attempt, directory, "payload")
                if not permitted() or self._jobs(scope, started) != jobs:
                    raise Refusal("native_inventory_changed")
                self._budget(started)
                _fresh(stamp, self._now())
                return stamp
            finally:
                session.close()

    def observe_source(self, execute: Executor, proc: Path) -> NativeSourceObservation:
        """Check the proxy in the same measured tunnel before any payload promotion."""
        scope = self._readonly.inspection_binding
        with runtime.locked(self.installation_root):
            started = self._clock()
            measured = self._readonly.observe_locked(scope.client_id)
            view = measured.network.view
            proof = self._qualify(scope, None, measured.writer, view.device, view.inode)
            source = proof.source
            if (
                not isinstance(source, NativeSourceObservation)
                or not isinstance(source.container_id, str)
                or not re.fullmatch(r"[a-f0-9]{64}", source.container_id)
                or source.container_id in (scope.client_id, view.gateway_id)
                or source.network_namespace != scope.namespace_id
                or not isinstance(source.image_id, str)
                or not re.fullmatch(r"sha256:[a-f0-9]{64}", source.image_id)
                or not isinstance(source.policy_fingerprint, str)
                or not re.fullmatch(r"[a-f0-9]{64}", source.policy_fingerprint)
                or type(source.maximum_metainfo_bytes) is not int
                or source.maximum_metainfo_bytes != 2097152
                or type(source.maximum_bytes_per_second) is not int
                or not 1 <= source.maximum_bytes_per_second <= 2147483647
                or not isinstance(source.origin, str)
                or not re.fullmatch(
                    r"http://127[.]0[.]0[.]1:[1-9][0-9]{0,4}", source.origin
                )
                or int(source.origin.rsplit(":", 1)[1]) > 65535
            ):
                raise Refusal("native_source_unqualified")
            _fresh(source.observed_at_ms, self._now())
            self._budget(started)
            first = _proxy_process(source, view.gateway_id, execute, proc)
            self._budget(started)
            if first != _proxy_process(source, view.gateway_id, execute, proc):
                raise Refusal("native_source_changed")
            self._budget(started)
            stamp = min(
                source.observed_at_ms, proof.observed_at_ms, measured.observed_at_ms
            )
            _fresh(stamp, self._now())
            return replace(source, observed_at_ms=stamp)

    def registration(self, binding: DispatchBinding) -> RegistrationAuthority:
        """Concrete readonly process/network plus independent source/rate/lifetime qualification."""
        started = self._clock()
        measured = self._readonly.observe_preparation_locked(binding.client_id)
        self._budget(started)
        view = measured.network.view
        if (
            view.binding.installation_id,
            view.binding.client_id,
            view.binding.storage_id,
            view.binding.namespace_id,
        ) != (
            binding.installation_id,
            binding.client_id,
            binding.storage_id,
            binding.namespace_id,
        ):
            raise Refusal("native_authority_identity_changed")
        proof = self._qualify(binding, None, measured.writer, view.device, view.inode)
        others = self._other_jobs(binding, started)
        credentials = bool(self.password())
        self._budget(started)
        observed = min(measured.observed_at_ms, proof.observed_at_ms)
        _fresh(observed, self._now())
        return RegistrationAuthority(
            binding,
            observed,
            measured.network.profile_fingerprint != "",
            proof.rate_policy_enforced,
            isinstance(view, RegistrationViewObservation),
            proof.source_policy_enforced,
            credentials,
            others,
        )

    def promotion(
        self, binding: DispatchBinding, destination: RelocationDestination
    ) -> PromotionAuthority:
        """Measure either strict kernel phase; pending history never grants mutation/replay permission."""
        started = self._clock()
        view: RegistrationViewObservation | WritableViewObservation
        try:
            measured = self._preparation.observe_locked(binding, destination)
            writer, view, source, stamp = (
                measured.runtime.writer,
                measured.runtime.network.view,
                measured.source,
                measured.observed_at_ms,
            )
        except Refusal:
            # A separately strict writable reader must pass every check; no failed readonly fact is reused.
            self._budget(started)
            writable = self._writable.observe_preparation_locked(binding, destination)
            writer, view, source, stamp = (
                writable.writer,
                writable.network.view,
                writable.source,
                writable.observed_at_ms,
            )
        self._budget(started)
        proof = self._qualify(binding, destination, writer, view.device, view.inode)
        if not source.pins:
            raise Refusal("native_authority_pin_unavailable")
        self.password()
        self._budget(started)
        observed = min(stamp, proof.observed_at_ms)
        _fresh(observed, self._now())
        return PromotionAuthority(
            observed,
            proof.profile,
            proof.project_id,
            writer.anchor,
            bool(source.pins),
            proof.physical_quota_qualified,
            proof.all_writers_guarded,
            proof.source_policy_enforced and proof.rate_policy_enforced,
        )

    def permit_preparation(
        self, binding: DispatchBinding, destination: RelocationDestination
    ) -> bool:
        return self.promotion(binding, destination).source_and_pin_qualified

    def control(
        self, binding: DispatchBinding, destination: RelocationDestination
    ) -> NativeControlAuthority:
        """Writable control requires completed promotion; finite grants are composed separately."""
        started = self._clock()
        measured = self._writable.observe_locked(binding, destination)
        self._budget(started)
        view = measured.network.view
        proof = self._qualify(
            binding, destination, measured.writer, view.device, view.inode
        )
        others = self._other_jobs(binding, started)
        credentials = bool(self.password())
        self._budget(started)
        observed = min(measured.observed_at_ms, proof.observed_at_ms)
        _fresh(observed, self._now())
        base = RegistrationAuthority(
            binding,
            observed,
            measured.network.profile_fingerprint != "",
            proof.rate_policy_enforced,
            isinstance(view, RegistrationViewObservation),
            proof.source_policy_enforced,
            credentials,
            others,
        )
        return NativeControlAuthority(
            base, isinstance(view, WritableViewObservation), self._maximum
        )

    def permit_control(
        self,
        binding: DispatchBinding,
        destination: RelocationDestination,
        operation: ControlOperation | None,
        rate: int | None,
    ) -> bool:
        proof = self.control(binding, destination)
        return proof.writable_view_qualified and (
            rate is None or rate <= proof.maximum_rate
        )


def _proxy_listener(base: Path, port: int) -> str:
    """Match the namespace TCP listener to a descriptor held by the direct proxy process."""
    endpoint = f"0100007F:{port:04X}"
    sockets = []
    for line in _read(base / "net/tcp").splitlines()[1:]:
        fields = line.split()
        if len(fields) < 10:
            raise Refusal("native_source_listener")
        if fields[3] == "0A" and fields[1] == endpoint:
            sockets.append(fields[9])
    if len(sockets) != 1 or not re.fullmatch(r"[1-9][0-9]*", sockets[0]):
        raise Refusal("native_source_listener")
    target = f"socket:[{sockets[0]}]"
    with os.scandir(base / "fd") as entries:
        for index, entry in enumerate(entries):
            if index >= 4096:
                break
            try:
                if os.readlink(entry.path) == target:
                    return sockets[0]
            except FileNotFoundError:
                # Unrelated descriptors may close during enumeration.
                continue
    raise Refusal("native_source_listener")


def _proxy_process(
    source: NativeSourceObservation, gateway: str, execute: Executor, proc: Path
) -> tuple[str, int, str, str]:
    """Read only container identity fields, never Docker environment or credentials."""
    fields = "{{.Id}} {{.Image}} {{.State.Status}} {{.State.Pid}} {{.State.StartedAt}} {{.HostConfig.NetworkMode}}"
    raw = execute(
        [
            "docker",
            "inspect",
            "--type",
            "container",
            "--format",
            fields,
            source.container_id,
        ],
        b"",
        1024,
    )
    parts = raw.decode("ascii").split()
    if (
        len(parts) != 6
        or parts[:3] != [source.container_id, source.image_id, "running"]
        or not re.fullmatch(r"[1-9][0-9]{0,9}", parts[3])
        or parts[5] != "container:" + gateway
    ):
        raise Refusal("native_source_process")
    ticks, mnt = process_membership(
        proc / parts[3], int(parts[3]), source.container_id, source.network_namespace
    )
    listener = _proxy_listener(proc / parts[3], int(source.origin.rsplit(":", 1)[1]))
    return parts[4], ticks, mnt, listener


def create_native_control_service(
    provider: NativeAuthorityProvider,
    credential: NativeSocketCredential,
    *,
    proc: Path = Path("/proc"),
    execute: Executor = bounded_exchange,
    promotion_execute: Executor = bounded_exchange,
    now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> NativeControlService:
    """Compose actual registration/preparation/control with mandatory finite grants; do not launch anything.

    Independent enforcement qualification remains required in the provider. The returned service
    has no socket or process lifetime until an independently qualified operator runtime owns it.
    """
    if not isinstance(provider, NativeAuthorityProvider):
        raise Refusal("native_authority_configuration")
    root, source = provider.installation_root, provider.source_inspector
    readonly, writable = provider._readonly, provider._writable
    stopped = StoppedRegistrationController(
        root,
        provider.registration,
        provider.password,
        execute=execute,
        now=now,
        monotonic=monotonic,
        sleep=sleep,
    )
    relocation = StoppedRelocationController(
        root,
        provider.registration,
        provider.password,
        provider.permit_preparation,
        source=source,
        execute=execute,
        now=now,
        monotonic=monotonic,
        sleep=sleep,
    )
    promotion = MountPromotionController(
        root,
        provider.promotion,
        readonly.view.observe_locked,
        writable.view.observe_locked,
        stopped,
        provider.permit_preparation,
        source=source,
        execute=promotion_execute,
        now=now,
        monotonic=monotonic,
    )
    control = NativeTransferController(
        root,
        provider.control,
        provider.password,
        provider.permit_control,
        source=source,
        runtime_inspector=writable,
        grants=NativeRateGrantInspector(
            source, provider._maximum, now=now, monotonic=monotonic
        ),
        execute=execute,
        now=now,
        monotonic=monotonic,
        sleep=sleep,
    )
    return NativeControlService(
        control,
        credential,
        readonly.writer,
        readonly_runtime=readonly,
        source_observer=lambda: provider.observe_source(execute, proc),
        inventory=lambda client, digest: provider.inventory(client, digest, execute),
        registration=NativeRegistrationBridge(
            root, source.application_database, stopped, now=now, monotonic=monotonic
        ),
        preparation=NativePreparationBridge(source, relocation, promotion),
        now=now,
    )
