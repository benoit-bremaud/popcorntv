"""Bind concrete runtime measurements; finite quota readings never become enforcement authority."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from cache_quota_inspection import (
    ProjectQuotaReading,
    QuotaRefusal,
    cache_quota_ceiling,
    check_quota_limits,
)
from retrieval_client import Executor, bounded_exchange
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding, operator_database
from retrieval_network import (
    RegistrationNetworkProfile,
    WritableNetworkInspector,
    WritableNetworkObservation,
)
from retrieval_promotion import _origin
from retrieval_quota_reader import ClientQuotaReader
from retrieval_registration import _fresh
from retrieval_relocation import RelocationDestination
from retrieval_source_pin import SourcePinInspector, SourcePinObservation
from retrieval_view import GuardedClientProfile, WritableViewInspector
from retrieval_writer import WriterIncarnation, WriterLifecycle


@dataclass(frozen=True, repr=False)
class WritableRuntimeObservation:
    """Matched observations only: no all-writer, scheduler, lifetime or physical enforcement grant."""

    source: SourcePinObservation
    writer: WriterIncarnation
    network: WritableNetworkObservation
    quota: ProjectQuotaReading
    observed_at_ms: int
    inspection_only: Literal[True] = True


class WritableRuntimeInspector:
    """Compose real readers under the existing caller-held native lifecycle lock."""

    def __init__(
        self,
        root: Path,
        writer: WriterLifecycle,
        source: SourcePinInspector,
        view: WritableViewInspector,
        profile: GuardedClientProfile,
        network_profile: Callable[[DispatchBinding], RegistrationNetworkProfile],
        *,
        owner_limit_bytes: int,
        minimum_inodes: int,
        execute: Executor = bounded_exchange,
        quota_execute: Executor = bounded_exchange,
        filesystem: Callable[[Path], os.statvfs_result] = os.statvfs,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if (
            not root.is_absolute()
            or not isinstance(writer, WriterLifecycle)
            or not isinstance(source, SourcePinInspector)
            or not isinstance(view, WritableViewInspector)
            or any(
                reader.installation_root != root for reader in (writer, source, view)
            )
            or not isinstance(profile, GuardedClientProfile)
            or type(owner_limit_bytes) is not int
            or not 1 <= owner_limit_bytes <= 100 * 1024**3
            or type(minimum_inodes) is not int
            or not 1 <= minimum_inodes <= 2**63 - 1
        ):
            raise Refusal("runtime_inspector_unqualified")
        profile.fingerprint()
        self._root, self._writer, self._source, self._profile = (
            root,
            writer,
            source,
            profile,
        )
        self._owner_limit, self._minimum_inodes = owner_limit_bytes, minimum_inodes
        self._filesystem, self._now, self._clock, self._pid = (
            filesystem,
            now,
            monotonic,
            os.getpid(),
        )
        self._quota_reader = ClientQuotaReader(
            root, writer, view, profile, execute=quota_execute, now=now
        )
        self._network = WritableNetworkInspector(
            view.observe_locked,
            network_profile,
            execute=execute,
            now=now,
            monotonic=monotonic,
        )

    @property
    def installation_root(self) -> Path:
        return self._root

    @property
    def source_inspector(self) -> SourcePinInspector:
        return self._source

    def _budget(self, deadline: float) -> None:
        if self._pid != os.getpid() or self._clock() >= deadline:
            raise Refusal("runtime_observation_deadline")

    def _project(
        self,
        binding: DispatchBinding,
        destination: RelocationDestination,
        writer: WriterIncarnation,
    ) -> tuple[int, str]:
        with operator_database(self._root, readonly=True) as db:
            row = db.execute(
                "SELECT binding,destination,policy,origin,state FROM promotions WHERE client=?",
                (binding.client_id,),
            ).fetchone()
        if (
            row is None
            or row[:2] != (binding.encode(), destination.encode())
            or row[4] != "complete"
        ):
            raise Refusal("runtime_promotion_unqualified")
        value: object = json.loads(row[2])
        if (
            not isinstance(value, list)
            or len(value) != 3
            or value[0] != self._profile.fingerprint()
            or type(value[1]) is not int
            or not 1 <= value[1] <= 0xFFFFFFFF
            or value[2] != writer.anchor.encode()
            or json.dumps(value, separators=(",", ":")) != row[2]
            or not isinstance(row[3], str)
            or not 1 <= len(row[3]) <= 8192
            or (
                writer.anchor.installation_id,
                writer.anchor.client_id,
                writer.anchor.storage_id,
                writer.anchor.client_image,
            )
            != (
                binding.installation_id,
                binding.client_id,
                binding.storage_id,
                self._profile.image_id,
            )
        ):
            raise Refusal("runtime_promotion_changed")
        return value[1], row[3]

    def _quota(
        self, binding: DispatchBinding, project: int, source: SourcePinObservation
    ) -> ProjectQuotaReading:
        root = self._root / "downloads"
        reading = self._quota_reader.read_locked(binding, project)
        fs = self._filesystem(root)
        if (
            reading.inspection_only is not True
            or reading.device != source.root_device
            or any(
                type(value) is not int or value < 0
                for value in (fs.f_frsize, fs.f_blocks, fs.f_bfree)
            )
            or fs.f_frsize == 0
            or fs.f_bfree > fs.f_blocks
        ):
            raise Refusal("runtime_quota_changed")
        volume = fs.f_frsize * fs.f_blocks
        outside = max(0, fs.f_frsize * (fs.f_blocks - fs.f_bfree) - reading.used_bytes)
        ceiling = cache_quota_ceiling(volume, self._owner_limit, outside)
        check_quota_limits(reading, ceiling, self._minimum_inodes)
        if source.reserved_bytes > reading.hard_bytes:
            raise Refusal("runtime_reservation_exceeds_quota")
        return reading

    def observe_locked(
        self, binding: DispatchBinding, destination: RelocationDestination
    ) -> WritableRuntimeObservation:
        """Re-read each concrete boundary; never replace the independent qualification/grant provider."""
        binding.validate()
        destination.encode()
        stamp, deadline = self._now(), self._clock() + 5
        _fresh(stamp, stamp)
        try:
            self._budget(deadline)
            source = self._source.observe_locked(binding, destination)
            writer = self._writer.running_incarnation_locked(binding.client_id)
            project, origin = self._project(binding, destination, writer)
            self._budget(deadline)
            quota = self._quota(binding, project, source)
            self._budget(deadline)
            network = self._network.observe_locked(binding)
            view = network.view
            if (
                (view.client_pid, view.client_start_ticks)
                != (writer.pid, writer.start_ticks)
                or (view.device, view.inode) != (source.root_device, source.root_inode)
                or view.guard_profile_fingerprint != self._profile.fingerprint()
                or _origin(view) != origin
            ):
                raise Refusal("runtime_view_changed")
            self._budget(deadline)
            current_quota = self._quota(binding, project, source)
            if (
                quota.device,
                quota.project_id,
                quota.hard_bytes,
                quota.soft_bytes,
                quota.hard_inodes,
                quota.soft_inodes,
            ) != (
                current_quota.device,
                current_quota.project_id,
                current_quota.hard_bytes,
                current_quota.soft_bytes,
                current_quota.hard_inodes,
                current_quota.soft_inodes,
            ):
                raise Refusal("runtime_quota_changed")
            current_writer = self._writer.running_incarnation_locked(binding.client_id)
            current_source = self._source.observe_locked(binding, destination)
            if (
                current_writer != writer
                or (
                    current_source.epoch,
                    current_source.writer_token,
                    current_source.root_device,
                    current_source.root_inode,
                    current_source.reserved_bytes,
                )
                != (
                    source.epoch,
                    source.writer_token,
                    source.root_device,
                    source.root_inode,
                    source.reserved_bytes,
                )
                or self._project(binding, destination, current_writer)
                != (project, origin)
            ):
                raise Refusal("runtime_observation_changed")
            observed = min(
                stamp,
                source.observed_at_ms,
                network.observed_at_ms,
                current_source.observed_at_ms,
            )
            _fresh(observed, self._now())
            self._budget(deadline)
            return WritableRuntimeObservation(
                current_source, writer, network, current_quota, observed
            )
        except QuotaRefusal:
            raise Refusal("runtime_quota_unavailable") from None
        except (OSError, sqlite3.Error, ValueError, UnicodeError, TypeError, KeyError):
            raise Refusal("runtime_observation_unavailable") from None
