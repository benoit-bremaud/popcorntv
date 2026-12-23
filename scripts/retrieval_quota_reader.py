"""Read exact-client project quota through one finite root helper, never grant host quota privileges."""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from cache_quota_inspection import ProjectQuotaReading
from retrieval_client import Executor, bounded_exchange
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding
from retrieval_registration import _fresh, _record
from retrieval_view import (
    GuardedClientProfile,
    RegistrationViewInspector,
    RegistrationViewObservation,
    WritableViewInspector,
    WritableViewObservation,
    _json,
)
from retrieval_writer import WriterLifecycle


class ClientQuotaReader:
    """Existing concrete observers bracket a fixed GET-only helper on its immutable client image."""

    def __init__(
        self,
        root: Path,
        writer: WriterLifecycle,
        view: WritableViewInspector | RegistrationViewInspector,
        profile: GuardedClientProfile,
        *,
        readonly: bool = False,
        execute: Executor = bounded_exchange,
        monotonic: Callable[[], float] = time.monotonic,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
    ) -> None:
        if (
            not isinstance(writer, WriterLifecycle)
            or type(readonly) is not bool
            or not isinstance(
                view, RegistrationViewInspector if readonly else WritableViewInspector
            )
            or not isinstance(profile, GuardedClientProfile)
            or any(reader.installation_root != root for reader in (writer, view))
        ):
            raise Refusal("quota_reader_scope_invalid")
        if view.guard_profile_fingerprint != profile.fingerprint():
            raise Refusal("quota_reader_scope_invalid")
        self._readonly = readonly
        self._root, self._writer, self._view, self._profile = (
            root,
            writer,
            view,
            profile,
        )
        self._clock = monotonic
        self._execute, self._now, self._pid = execute, now, os.getpid()

    def _remaining(self, deadline: float | None) -> float:
        if deadline is None:
            return 5.0
        remaining = deadline - self._clock()
        if not remaining >= 0.001:
            raise Refusal("quota_reader_response_expired")
        return min(remaining, 5.0)

    def read_locked(
        self,
        binding: DispatchBinding,
        project: int,
        *,
        deadline: float | None = None,
        expected_view: RegistrationViewObservation
        | WritableViewObservation
        | None = None,
    ) -> ProjectQuotaReading:
        """Require caller-held lifecycle lock; no retries, CLI paths, setters or persistent privilege."""
        binding.validate()
        if (
            self._pid != os.getpid()
            or type(project) is not int
            or not 1 <= project <= 0xFFFFFFFF
        ):
            raise Refusal("quota_reader_scope_invalid")
        before_writer = self._writer.running_incarnation_locked(binding.client_id)
        before = self._view.observe_locked(binding)
        if (
            self._view.guard_profile_fingerprint != self._profile.fingerprint()
            or (
                isinstance(before, WritableViewObservation)
                and before.guard_profile_fingerprint != self._profile.fingerprint()
            )
            or before_writer.anchor.client_image != self._profile.image_id
            or (before.client_pid, before.client_start_ticks)
            != (before_writer.pid, before_writer.start_ticks)
        ):
            raise Refusal("quota_reader_identity_changed")
        stamp = self._now()
        _fresh(stamp, stamp)
        _fresh(before.observed_at_ms, stamp)
        if expected_view is not None:
            _fresh(expected_view.observed_at_ms, stamp)
            if (
                replace(before, observed_at_ms=expected_view.observed_at_ms)
                != expected_view
            ):
                raise Refusal("quota_reader_identity_changed")
        if stamp > 9007199254740991 - 5000:
            raise Refusal("quota_reader_time_invalid")
        expires = stamp + int(self._remaining(deadline) * 1000)
        request = {
            "device": str(before.device),
            "inode": str(before.inode),
            "issuedAtMs": stamp,
            "mountId": before.payload_mount_id,
            "mountNamespace": before.mount_namespace,
            "networkNamespace": binding.namespace_id,
            "projectId": project,
            "requestId": str(uuid4()),
            "uid": 1000,
            "validUntilMs": expires,
            "version": 1,
        }
        encoded = json.dumps(request, sort_keys=True, separators=(",", ":")).encode(
            "ascii"
        )
        try:
            arguments = [
                "docker",
                "exec",
                "--privileged",
                "--user",
                "0:0",
                "-i",
                binding.client_id,
                "/usr/local/bin/client-quota-readonly"
                if self._readonly
                else "/usr/local/bin/client-quota-read",
            ]
            seconds = min(self._remaining(deadline), (expires - self._now()) / 1000)
            if seconds <= 0:
                raise Refusal("quota_reader_response_expired")
            if self._execute is bounded_exchange:
                raw = bounded_exchange(arguments, encoded, 4096, seconds=seconds)
            else:
                raw = self._execute(arguments, encoded, 4096)
            self._remaining(deadline)
            if not stamp <= self._now() < expires:
                raise Refusal("quota_reader_response_expired")
            if not 1 <= len(raw) <= 4096:
                raise Refusal("quota_reader_response_budget")
            packet = _record(_json(raw.decode("utf-8")))
            if (
                json.dumps(
                    packet, sort_keys=True, separators=(",", ":"), ensure_ascii=True
                ).encode("ascii")
                != raw
                or set(packet) != {"inspectionOnly", "reading", "request"}
                or packet["inspectionOnly"] is not True
                or packet["request"] != request
                or json.dumps(
                    packet["request"], sort_keys=True, separators=(",", ":")
                ).encode("ascii")
                != encoded
            ):
                raise Refusal("quota_reader_response_invalid")
            reading = _record(packet["reading"])
            names = (
                "hardBytes",
                "hardInodes",
                "softBytes",
                "softInodes",
                "usedBytes",
                "usedInodes",
            )
            if (
                set(reading) != {*names, "device", "projectId", "inspectionOnly"}
                or reading["device"] != request["device"]
                or type(reading["projectId"]) is not int
                or reading["projectId"] != project
                or reading["inspectionOnly"] is not True
            ):
                raise Refusal("quota_reader_response_invalid")
            values: dict[str, int] = {}
            for name in names:
                text = reading[name]
                if (
                    not isinstance(text, str)
                    or re.fullmatch(r"0|[1-9][0-9]{0,18}", text) is None
                    or int(text) > 2**63 - 1
                ):
                    raise Refusal("quota_reader_quantity_invalid")
                values[name] = int(text)
            after = self._view.observe_locked(binding)
            after_writer = self._writer.running_incarnation_locked(binding.client_id)
            if (
                replace(after, observed_at_ms=before.observed_at_ms) != before
                or after_writer != before_writer
                or self._view.guard_profile_fingerprint != self._profile.fingerprint()
            ):
                raise Refusal("quota_reader_identity_changed")
            _fresh(min(before.observed_at_ms, after.observed_at_ms, stamp), self._now())
            self._remaining(deadline)
            if not stamp <= self._now() < expires:
                raise Refusal("quota_reader_response_expired")
            return ProjectQuotaReading(
                before.device,
                project,
                values["hardBytes"],
                values["softBytes"],
                values["usedBytes"],
                values["hardInodes"],
                values["softInodes"],
                values["usedInodes"],
            )
        except (OSError, ValueError, UnicodeError, TypeError, KeyError):
            raise Refusal("quota_reader_unavailable") from None
