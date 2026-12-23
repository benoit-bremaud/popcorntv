"""Run the concrete native socket lifecycle; configuration and enforcement cannot be defaulted."""

from __future__ import annotations

import hmac
import logging
import os
import re
import signal
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from types import FrameType

from retrieval_authority import (
    NativeAuthorityProvider,
    NativeEnforcementObservation,
    create_native_control_service,
)
from retrieval_client import Executor, bounded_exchange
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding
from retrieval_lifetime import LifetimeRefusal, generation_path
from retrieval_native_lifetime import observe_native_lifetime
from retrieval_native_socket import (
    NativeControlServer,
    NativeControlService,
    NativeSocketCredential,
)
from retrieval_network import RegistrationNetworkProfile
from retrieval_readonly_runtime import ReadonlyRuntimeInspector
from retrieval_relocation import RelocationDestination
from retrieval_runtime import ReadonlyPreparationInspector, WritableRuntimeInspector
from retrieval_source_pin import SourcePinInspector
from retrieval_view import (
    GuardedClientProfile,
    RegistrationViewInspector,
    WritableViewInspector,
)
from retrieval_writer import WriterIncarnation, WriterLifecycle


@dataclass(frozen=True, repr=False)
class NativeRuntimeConfiguration:
    """Explicit trusted operator configuration; it contains no qualification booleans or defaults."""

    installation_root: Path
    application_database: Path
    socket_path: Path
    inspection_binding: DispatchBinding
    guard: GuardedClientProfile
    network: RegistrationNetworkProfile
    credential: NativeSocketCredential
    project_id: int
    owner_limit_bytes: int
    minimum_inodes: int
    maximum_rate: int
    generation: str
    lifetime_package_digest: str
    hard_bytes: int
    hard_inodes: int
    # ADR-0049 D2: search.sock has its own frame key, never the control key.
    search_credential: NativeSocketCredential
    prowlarr_port: int

    def validate(self, now: int) -> None:
        try:
            generation_path(self.generation)
        except LifetimeRefusal:
            raise Refusal("native_runtime_configuration") from None
        if not isinstance(self.lifetime_package_digest, str) or not re.fullmatch(
            r"[a-f0-9]{64}", self.lifetime_package_digest
        ):
            raise Refusal("native_runtime_configuration")
        for path in (
            self.installation_root,
            self.application_database,
            self.socket_path,
        ):
            if (
                not isinstance(path, Path)
                or not path.is_absolute()
                or ".." in path.parts
            ):
                raise Refusal("native_runtime_configuration")
        if (
            not isinstance(self.inspection_binding, DispatchBinding)
            or not isinstance(self.guard, GuardedClientProfile)
            or not isinstance(self.network, RegistrationNetworkProfile)
            or not isinstance(self.credential, NativeSocketCredential)
            or not isinstance(self.search_credential, NativeSocketCredential)
            or self.search_credential.name == self.credential.name
            or not isinstance(self.search_credential.key, bytes)
            or not isinstance(self.credential.key, bytes)
            or hmac.compare_digest(self.search_credential.key, self.credential.key)
            or self.network.binding != self.inspection_binding
            or self.socket_path.name != "control.sock"
            or len(os.fsencode(self.socket_path)) > 103
            or any(
                type(value) is not int
                for value in (
                    self.project_id,
                    self.owner_limit_bytes,
                    self.minimum_inodes,
                    self.maximum_rate,
                    self.hard_bytes,
                    self.hard_inodes,
                    self.prowlarr_port,
                )
            )
            or not 1 <= self.prowlarr_port <= 65535
            or not 1 <= self.project_id <= 0xFFFFFFFF
            or not 1 <= self.owner_limit_bytes <= 100 * 1024**3
            or not 1 <= self.minimum_inodes <= 2**63 - 1
            or not 0 < self.hard_bytes <= self.owner_limit_bytes
            or self.hard_bytes % 1024 != 0
            or not self.minimum_inodes <= self.hard_inodes <= 2**63 - 1
            or not 1024 <= self.maximum_rate <= 2147483647
        ):
            raise Refusal("native_runtime_configuration")
        self.inspection_binding.validate()
        self.guard.fingerprint()
        self.network.fingerprint()
        self.credential.validate(now)
        self.search_credential.validate(now)


Enforcement = Callable[
    [DispatchBinding, RelocationDestination | None, float], NativeEnforcementObservation
]


@dataclass(frozen=True, repr=False)
class EnforcementParts:
    """The readers `compose_native_service` built, handed to the enforcement factory.

    The reader measures through these same instances and boundaries; it never receives a
    qualification flag, a credential or a controller.
    """

    configuration: NativeRuntimeConfiguration
    writer: WriterLifecycle
    readonly_view: RegistrationViewInspector
    writable_view: WritableViewInspector
    network: Callable[[DispatchBinding], RegistrationNetworkProfile]
    execute: Executor
    proc: Path
    view_stat: Callable[[Path], os.stat_result]
    now: Callable[[], int]
    monotonic: Callable[[], float]


EnforcementFactory = Callable[[EnforcementParts], Enforcement]


def compose_native_service(
    configuration: NativeRuntimeConfiguration,
    enforcement: EnforcementFactory,
    *,
    execute: Executor = bounded_exchange,
    proc: Path = Path("/proc"),
    cgroups: Path = Path("/sys/fs/cgroup"),
    descriptor_stat: Callable[[int], os.stat_result] = os.fstat,
    view_stat: Callable[[Path], os.stat_result] = lambda path: path.lstat(),
    filesystem: Callable[[Path], os.statvfs_result] = os.statvfs,
    now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> NativeControlService:
    """Build all actual readers/controllers with one immutable scope and no enforcement fallback.

    The operator inspection binding is not source admission. Per-job network expectations reuse
    the fixed reviewed policy only within that exact installation/client/storage/namespace.
    OS/executor arguments are existing measurement boundaries, not qualification authorities.
    No files, socket, client, credentials or independent approval are created here.
    """
    if not isinstance(configuration, NativeRuntimeConfiguration) or not callable(
        enforcement
    ):
        raise Refusal("native_runtime_configuration")
    configuration.validate(now())
    root, inspection = configuration.installation_root, configuration.inspection_binding

    def owned(client: str) -> bool:
        # Withdrawal permission is for this exact configured client, independent of runtime health.
        return client == inspection.client_id

    def network(binding: DispatchBinding) -> RegistrationNetworkProfile:
        binding.validate()
        keys = ("installation_id", "client_id", "storage_id", "namespace_id")
        if any(getattr(binding, key) != getattr(inspection, key) for key in keys):
            raise Refusal("native_network_scope_changed")
        return replace(configuration.network, binding=binding)

    def verify_lifetime(incarnation: WriterIncarnation) -> None:
        measured = observe_native_lifetime(
            configuration.generation, incarnation, execute=execute
        )
        if measured != configuration.lifetime_package_digest:
            raise Refusal("native_lifetime_package_changed")

    writer = WriterLifecycle(
        root,
        owned,
        execute=execute,
        proc=proc,
        cgroups=cgroups,
        descriptor_stat=descriptor_stat,
        now=now,
        monotonic=monotonic,
        sleep=sleep,
        guarded_profile=configuration.guard,
    )
    source = SourcePinInspector(
        root, configuration.application_database, now=now, monotonic=monotonic
    )
    readonly_view = RegistrationViewInspector(
        root,
        execute=execute,
        proc=proc,
        filesystem=filesystem,
        view_stat=view_stat,
        now=now,
        monotonic=monotonic,
        guarded_profile=configuration.guard,
        require_runtime_binds=True,
    )
    writable_view = WritableViewInspector(
        root,
        execute=execute,
        proc=proc,
        filesystem=filesystem,
        view_stat=view_stat,
        now=now,
        monotonic=monotonic,
        guarded_profile=configuration.guard,
        require_runtime_binds=True,
    )
    readonly = ReadonlyRuntimeInspector(
        writer,
        readonly_view,
        inspection,
        configuration.guard,
        network,
        verify_lifetime=verify_lifetime,
        execute=execute,
        now=now,
        monotonic=monotonic,
    )
    preparation = ReadonlyPreparationInspector(
        readonly,
        source,
        configuration.project_id,
        owner_limit_bytes=configuration.owner_limit_bytes,
        minimum_inodes=configuration.minimum_inodes,
        hard_limits=(configuration.hard_bytes, configuration.hard_inodes),
        execute=execute,
        filesystem=filesystem,
        now=now,
        monotonic=monotonic,
    )
    writable = WritableRuntimeInspector(
        root,
        writer,
        source,
        writable_view,
        configuration.guard,
        network,
        owner_limit_bytes=configuration.owner_limit_bytes,
        minimum_inodes=configuration.minimum_inodes,
        hard_limits=(configuration.hard_bytes, configuration.hard_inodes),
        execute=execute,
        quota_execute=execute,
        filesystem=filesystem,
        now=now,
        monotonic=monotonic,
    )
    reader = enforcement(
        EnforcementParts(
            configuration,
            writer,
            readonly_view,
            writable_view,
            network,
            execute,
            proc,
            view_stat,
            now,
            monotonic,
        )
    )
    if not callable(reader):
        raise Refusal("native_runtime_configuration")
    provider = NativeAuthorityProvider(
        readonly,
        preparation,
        writable,
        reader,
        configuration.maximum_rate,
        now=now,
        monotonic=monotonic,
    )
    return create_native_control_service(
        provider,
        configuration.credential,
        execute=execute,
        promotion_execute=execute,
        now=now,
        monotonic=monotonic,
        sleep=sleep,
    )


def _ready() -> None:
    logging.getLogger("retrieval").info("retrieval.native_service_ready")


def run_native_service(
    service: NativeControlService,
    socket_path: Path,
    *,
    on_ready: Callable[[], None] = _ready,
    before_withdrawal: Callable[[], None] = lambda: None,
    stop_requested: Callable[[], bool] = lambda: False,
) -> None:
    """Serve one already composed qualified actor on the main thread, then confirm withdrawal.

    Callers must compose real readers before this function. It neither creates credentials,
    approves policies, starts clients nor repairs stale sockets. Signals only latch refusal;
    closing occurs after the existing serialized bounded operation has returned.
    `before_withdrawal` runs first on every exit (the entrypoint stops and drains
    `search.sock` there); control withdrawal follows even when it fails.
    `stop_requested` reports a signal received before these handlers were installed.
    """
    if (
        not isinstance(service, NativeControlService)
        or threading.current_thread() is not threading.main_thread()
        or os.getuid() != 1000
        or os.geteuid() != 1000
        or not callable(on_ready)
        or not callable(before_withdrawal)
    ):
        raise Refusal("native_service_context_invalid")
    stopping = False
    endpoint: NativeControlServer | None = None
    old_handlers: dict[int, signal._HANDLER] = {}

    def stop(_signum: int, _frame: FrameType | None) -> None:
        nonlocal stopping
        stopping = True
        service.begin_shutdown()
        if endpoint is not None:
            endpoint.begin_shutdown()

    confirmed = False
    try:
        for number in (signal.SIGTERM, signal.SIGINT):
            old_handlers[number] = signal.signal(number, stop)
        if stop_requested():
            stopping = True
            service.begin_shutdown()
        endpoint = NativeControlServer(socket_path, service)
        endpoint.timeout = 0.25
        if stopping:
            endpoint.begin_shutdown()
        else:
            on_ready()
        while not stopping:
            endpoint.service_actions()
            if not endpoint.accepting_requests and not stopping:
                raise Refusal("native_service_supervision_lost")
            if not stopping:
                endpoint.handle_request()
    finally:
        try:
            try:
                before_withdrawal()
            finally:
                service.begin_shutdown()
                if endpoint is not None:
                    endpoint.begin_shutdown()
                    endpoint.server_close()
                    confirmed = endpoint.withdrawal_confirmed is True
                else:
                    confirmed = service.withdraw_owned()
        finally:
            for restored, previous in old_handlers.items():
                signal.signal(restored, previous)
    if not confirmed:
        raise Refusal("native_service_withdrawal_unconfirmed")
    logging.getLogger("retrieval").info("retrieval.native_service_stopped")
