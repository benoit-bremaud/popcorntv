"""Measure every native enforcement fact afresh; an unmeasurable fact reads False (ADR-0049).

The reader runs under the caller-held installation lifecycle lock (inside
`NativeAuthorityProvider._qualify` or the search gateway) and never takes it itself.
"""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from cache_quota_inspection import (
    ProjectQuotaReading,
    QuotaRefusal,
)
from retrieval_authority import NativeEnforcementObservation, installation_password
from retrieval_client import Executor, PrivateClientSession
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding
from retrieval_lifetime import LifetimeRefusal
from retrieval_mounts import payload_access
from retrieval_native_config import read_operator_file
from retrieval_native_lifetime import observe_native_lifetime
from retrieval_native_service import EnforcementParts, NativeRuntimeConfiguration
from retrieval_network import (
    RegistrationNetworkInspector,
    RegistrationNetworkObservation,
    WritableNetworkInspector,
    WritableNetworkObservation,
)
from retrieval_quota_reader import ClientQuotaReader
from retrieval_relocation import RelocationDestination
from retrieval_search import GUARD
from retrieval_view import _read, _record, process_membership
from retrieval_writer import WriterIncarnation

QUALIFICATION_KIND = "popcorntv-native-qualification-v1"
QUALIFICATION_LIMIT = 4096
_QUALIFICATION_KEYS = frozenset(
    {
        "device",
        "filesystemUuid",
        "generation",
        "hardBytes",
        "hardInodes",
        "kernelRelease",
        "kind",
        "projectId",
    }
)
_MAX_PROCESSES = 65536
_SCOPE = ("installation_id", "client_id", "storage_id", "namespace_id")
# Any of these means the fact could not be measured; it then reads False.
_UNMEASURED = (
    Refusal,
    LifetimeRefusal,
    QuotaRefusal,
    OSError,
    ValueError,
    TypeError,
    KeyError,
    UnicodeError,
    RecursionError,
)

type NetworkObservation = RegistrationNetworkObservation | WritableNetworkObservation
type LiveQuotaReader = Callable[
    [DispatchBinding, NetworkObservation, os.stat_result, float], ProjectQuotaReading
]


def canonical_json(raw: bytes) -> dict[str, object]:
    """Decode one sorted, compact JSON object followed by exactly one newline."""
    value = json.loads(raw.decode("ascii"))
    if not isinstance(value, dict):
        raise TypeError
    if (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode(
        "ascii"
    ) != raw:
        raise ValueError
    return value


def _fresh(stamp: object, now: int) -> bool:
    return type(stamp) is int and 0 <= stamp <= now and now - stamp <= 5000


def _process_exited(base: Path) -> bool:
    """A missing status file alone cannot prove that the process disappeared."""
    try:
        status = _read(base / "status")
    except FileNotFoundError:
        try:
            base.stat()
        except FileNotFoundError:
            return True
        return False
    # A zombie group leader can still have live sibling threads invisible to scandir(/proc).
    lines = status.split("\n")
    states = [line for line in lines if line.startswith("State:")]
    threads = [line for line in lines if line.startswith("Threads:")]
    return (
        len(threads) == 1
        and re.fullmatch(r"Threads:[ \t]+1", threads[0]) is not None
        and len(states) == 1
        and re.fullmatch(r"State:[ \t]+Z(?:[ \t]+\(zombie\))?", states[0]) is not None
    )


def _writer_mounts(base: Path) -> str | None:
    """Skip a failed proc read only with independent evidence of process exit."""
    try:
        return _read(base / "mountinfo")
    except (OSError, UnicodeDecodeError):
        if _process_exited(base):
            return None
        raise


class ProductionEnforcementReader:
    """Callable `(binding, destination) -> NativeEnforcementObservation` for the provider.

    Facts:
    - writer: re-observed through the writer lifecycle; without it there is no observation.
    - profile: the configured guard, only when the live writer runs that exact image.
    - root device/inode: lstat of the guarded downloads directory.
    - project id: read from the kernel; 0 when it cannot be read (never the configured id).
    - lifetime: the measured unit package digest equals the configured one.
    - physical quota: the operator qualification record matches live inspection.
    - all writers: each writable payload mount must belong to a guarded process.
    - rate: the client's global download limits are set and within the maximum.
    - source (D1): the guard binary in the exact image, in the configured fresh namespace.
    """

    def __init__(
        self,
        configuration: NativeRuntimeConfiguration,
        *,
        writer: Callable[[str], WriterIncarnation],
        readonly_network: Callable[[DispatchBinding], RegistrationNetworkObservation],
        writable_network: Callable[[DispatchBinding], WritableNetworkObservation],
        lifetime: Callable[[WriterIncarnation], str],
        password: Callable[[], str],
        execute: Executor,
        proc: Path,
        stat_path: Callable[[Path], os.stat_result],
        quota: LiveQuotaReader,
        qualification: Callable[[], bytes],
        kernel_release: Callable[[], str],
        now: Callable[[], int],
        monotonic: Callable[[], float],
    ) -> None:
        self._configuration = configuration
        self._writer, self._lifetime, self._password = writer, lifetime, password
        self._readonly_network, self._writable_network = (
            readonly_network,
            writable_network,
        )
        self._execute, self._proc, self._stat = execute, proc, stat_path
        self._quota, self._qualification = quota, qualification
        self._kernel_release, self._now, self._clock = kernel_release, now, monotonic

    def __call__(
        self,
        binding: DispatchBinding,
        destination: RelocationDestination | None,
        started: float | None = None,
    ) -> NativeEnforcementObservation:
        binding.validate()
        configuration = self._configuration
        scope = configuration.inspection_binding
        if any(getattr(binding, key) != getattr(scope, key) for key in _SCOPE):
            raise Refusal("native_enforcement_scope")
        if started is None:
            started = self._clock()
        stamp = self._now()
        writer = self._writer(binding.client_id)
        if writer.anchor.client_image != configuration.guard.image_id:
            raise Refusal("native_enforcement_profile_unmeasured")
        try:
            info = self._stat(configuration.installation_root / "transfer/downloads")
        except OSError:
            raise Refusal("native_enforcement_root_unmeasured") from None
        if not stat.S_ISDIR(info.st_mode):
            raise Refusal("native_enforcement_root_unmeasured")
        network = self._network(binding, destination)
        project_id, reading = self._project(binding, network, info, started)
        observation = NativeEnforcementObservation(
            stamp,
            writer,
            configuration.guard,
            info.st_dev,
            info.st_ino,
            project_id,
            self._physical_quota(reading, info.st_dev),
            self._all_writers(writer, binding, info.st_dev),
            self._lifetime_qualified(writer),
            network is not None and self._source(network, writer, binding),
            self._rate(binding, writer, started),
        )

        if self._clock() - started >= 5 or not _fresh(stamp, self._now()):
            return replace(observation, project_id=0, physical_quota_qualified=False)
        return observation

    def observe_network(self) -> RegistrationNetworkObservation:
        """Locked readonly observation for the search gateway (caller holds the lock)."""
        return self._readonly_network(self._configuration.inspection_binding)

    def permit(self, observation: RegistrationNetworkObservation) -> bool:
        """Source and lifetime facts for one search fetch; anything unmeasured refuses."""
        if not isinstance(observation, RegistrationNetworkObservation):
            return False
        try:
            binding = observation.binding
            writer = self._writer(binding.client_id)
            return self._source(observation, writer, binding) and (
                self._lifetime_qualified(writer)
            )
        except _UNMEASURED:
            return False

    def _project(
        self,
        binding: DispatchBinding,
        network: NetworkObservation | None,
        root: os.stat_result,
        started: float,
    ) -> tuple[int, ProjectQuotaReading | None]:
        """Require a current helper response before reporting a project identity."""
        if network is None or self._clock() - started >= 5:
            return 0, None
        try:
            reading = self._quota(binding, network, root, started + 5)
        except _UNMEASURED:
            return 0, None
        if (
            self._clock() - started >= 5
            or not isinstance(reading, ProjectQuotaReading)
            or reading.device != root.st_dev
            or type(reading.project_id) is not int
            or reading.project_id != self._configuration.project_id
        ):
            return 0, None
        return reading.project_id, reading

    def _physical_quota(self, reading: ProjectQuotaReading | None, device: int) -> bool:
        configuration = self._configuration
        if reading is None:
            return False
        try:
            record = canonical_json(self._qualification())
            return (
                set(record) == _QUALIFICATION_KEYS
                and record["kind"] == QUALIFICATION_KIND
                and record["generation"] == configuration.generation
                and record["kernelRelease"] == self._kernel_release()
                and record["filesystemUuid"]
                == configuration.inspection_binding.storage_id
                and all(
                    type(record[key]) is int
                    for key in ("device", "projectId", "hardBytes", "hardInodes")
                )
                and record["device"] == device
                and record["projectId"] == configuration.project_id
                and reading.project_id == configuration.project_id
                and record["hardBytes"]
                == configuration.hard_bytes
                == reading.hard_bytes
                and record["hardInodes"]
                == configuration.hard_inodes
                == reading.hard_inodes
            )
        except _UNMEASURED:
            return False

    def _all_writers(
        self, writer: WriterIncarnation, binding: DispatchBinding, device: int
    ) -> bool:
        """Require the writer even in its read-only phase and check every writable alias."""
        found = False
        try:
            with os.scandir(self._proc) as entries:
                for count, entry in enumerate(entries):
                    if count >= _MAX_PROCESSES:
                        return False
                    if re.fullmatch(r"[1-9][0-9]{0,9}", entry.name) is None:
                        continue
                    base = self._proc / entry.name
                    pid = int(entry.name)
                    mounts = _writer_mounts(base)
                    if mounts is None:
                        continue
                    access = payload_access(mounts, device)
                    if access == "absent" or (access == "ro" and pid != writer.pid):
                        continue
                    if not self._guarded(base, pid, writer, binding):
                        return False
                    if pid == writer.pid:
                        found = True
        except _UNMEASURED:
            return False
        return found

    def _guarded(
        self, base: Path, pid: int, writer: WriterIncarnation, binding: DispatchBinding
    ) -> bool:
        anchor = writer.anchor
        process_membership(base, pid, anchor.client_id, binding.namespace_id)
        groups = _read(base / "cgroup").splitlines()
        status: dict[str, str] = {}
        for line in _read(base / "status").splitlines():
            key, separator, value = line.partition(":")
            if separator:
                if key in status:
                    return False
                status[key] = value.strip()
        filters = status.get("Seccomp_filters", "")
        return (
            len(groups) == 1
            and groups[0].startswith("0::" + anchor.cgroup_path + "/")
            and status.get("Seccomp") == "2"
            and re.fullmatch(r"[1-9][0-9]{0,8}", filters) is not None
            and int(filters) >= 2
        )

    def _lifetime_qualified(self, writer: WriterIncarnation) -> bool:
        try:
            return self._lifetime(writer) == self._configuration.lifetime_package_digest
        except _UNMEASURED:
            return False

    def _network(
        self,
        binding: DispatchBinding,
        destination: RelocationDestination | None,
        started: float | None = None,
    ) -> NetworkObservation | None:
        observers: list[Callable[[DispatchBinding], NetworkObservation]] = [
            self._readonly_network
        ]
        if destination is not None:
            # Promotion and control may run on the writable view (provider.promotion).
            observers.append(self._writable_network)
        for observe in observers:
            try:
                return observe(binding)
            except _UNMEASURED:
                continue
        return None

    def _source(
        self,
        network: NetworkObservation,
        writer: WriterIncarnation,
        binding: DispatchBinding,
    ) -> bool:
        """D1: the fixed guard binary, the exact image, the configured fresh namespace."""
        configuration = self._configuration
        try:
            expected = replace(configuration.network, binding=binding).fingerprint()
            view, now = network.view, self._now()
            return (
                network.binding == binding
                and view.binding == binding
                and network.profile_fingerprint == expected
                and writer.anchor.client_image == configuration.guard.image_id
                and (view.client_pid, view.client_start_ticks)
                == (writer.pid, writer.start_ticks)
                and _fresh(network.observed_at_ms, now)
                and _fresh(view.observed_at_ms, now)
                and type(network.handshake_at_ms) is int
                and 0 <= network.handshake_at_ms <= now
                and now - network.handshake_at_ms <= network.maximum_handshake_age_ms
                and self._guard_present(view.client_pid)
            )
        except _UNMEASURED:
            return False

    def _guard_present(self, pid: int) -> bool:
        info = self._stat(self._proc / str(pid) / "root" / GUARD.lstrip("/"))
        return (
            stat.S_ISREG(info.st_mode)
            and info.st_uid == 0
            and stat.S_IMODE(info.st_mode) & 0o022 == 0
            and stat.S_IMODE(info.st_mode) & 0o111 != 0
        )

    def _rate(
        self, binding: DispatchBinding, writer: WriterIncarnation, started: float
    ) -> bool:
        """Both global limits must be set, in the bytes/s the client reports (#563)."""
        maximum = self._configuration.maximum_rate

        def authority() -> bool:
            return (
                self._clock() - started < 5
                and self._writer(binding.client_id) == writer
            )

        try:
            password = self._password()
            session = PrivateClientSession(
                binding.client_id, authority, execute=self._execute
            )
            try:
                session.login(password)
                preferences = _record(session.read("preferences"))
            finally:
                session.close()
            limits = (preferences.get("dl_limit"), preferences.get("alt_dl_limit"))
            return all(type(limit) is int and 1 <= limit <= maximum for limit in limits)
        except _UNMEASURED:
            return False


def _live_quota_reader(parts: EnforcementParts) -> LiveQuotaReader:
    """Bind the quota helper to the observed mount, including before promotion."""
    config = parts.configuration
    readonly = ClientQuotaReader(
        config.installation_root,
        parts.writer,
        parts.readonly_view,
        config.guard,
        readonly=True,
        execute=parts.execute,
        now=parts.now,
        monotonic=parts.monotonic,
    )
    writable = ClientQuotaReader(
        config.installation_root,
        parts.writer,
        parts.writable_view,
        config.guard,
        execute=parts.execute,
        now=parts.now,
        monotonic=parts.monotonic,
    )

    def read(
        binding: DispatchBinding,
        network: NetworkObservation,
        root: os.stat_result,
        deadline: float,
    ) -> ProjectQuotaReading:
        view = network.view
        if (
            network.binding != binding
            or view.binding != binding
            or (view.device, view.inode) != (root.st_dev, root.st_ino)
        ):
            raise Refusal("quota_reader_identity_changed")
        reader = (
            writable if isinstance(network, WritableNetworkObservation) else readonly
        )
        return reader.read_locked(
            binding, config.project_id, expected_view=view, deadline=deadline
        )

    return read


def production_enforcement(parts: EnforcementParts) -> ProductionEnforcementReader:
    """Wire the reader to the composed readers and the real host boundaries."""
    configuration = parts.configuration
    readonly = RegistrationNetworkInspector(
        parts.readonly_view.observe_locked,
        parts.network,
        execute=parts.execute,
        now=parts.now,
        monotonic=parts.monotonic,
    )
    writable = WritableNetworkInspector(
        parts.writable_view.observe_locked,
        parts.network,
        execute=parts.execute,
        now=parts.now,
        monotonic=parts.monotonic,
    )
    return ProductionEnforcementReader(
        configuration,
        writer=parts.writer.running_incarnation_locked,
        readonly_network=readonly.observe_locked,
        writable_network=writable.observe_locked,
        lifetime=lambda incarnation: observe_native_lifetime(
            configuration.generation, incarnation, execute=parts.execute
        ),
        password=lambda: installation_password(configuration.installation_root),
        execute=parts.execute,
        proc=parts.proc,
        stat_path=parts.view_stat,
        quota=_live_quota_reader(parts),
        qualification=lambda: read_operator_file(
            configuration.generation + ".qualification.json", QUALIFICATION_LIMIT
        ),
        kernel_release=lambda: os.uname().release,
        now=parts.now,
        monotonic=parts.monotonic,
    )
