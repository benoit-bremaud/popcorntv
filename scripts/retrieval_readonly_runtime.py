"""Supervise an actual guarded readonly incarnation without granting source or writable authority."""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from retrieval_client import Executor, bounded_exchange
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding, operator_database
from retrieval_network import (
    RegistrationNetworkInspector,
    RegistrationNetworkObservation,
    RegistrationNetworkProfile,
)
from retrieval_registration import _fresh
from retrieval_view import GuardedClientProfile, RegistrationViewInspector
from retrieval_writer import WriterIncarnation, WriterLifecycle


@dataclass(frozen=True, repr=False)
class ReadonlyRuntimeObservation:
    """Typed process/network evidence only; the inspection binding is never source admission."""

    writer: WriterIncarnation
    network: RegistrationNetworkObservation
    observed_at_ms: int


class ReadonlyRuntimeInspector:
    """Bracket actual readonly kernel/network observations with the settled tracked incarnation."""

    def __init__(
        self,
        writer: WriterLifecycle,
        view: RegistrationViewInspector,
        inspection_binding: DispatchBinding,
        profile: GuardedClientProfile,
        network_profile: Callable[[DispatchBinding], RegistrationNetworkProfile],
        *,
        verify_lifetime: Callable[[WriterIncarnation], None] | None = None,
        execute: Executor = bounded_exchange,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if (
            not isinstance(writer, WriterLifecycle)
            or not isinstance(view, RegistrationViewInspector)
            or not isinstance(inspection_binding, DispatchBinding)
            or not isinstance(profile, GuardedClientProfile)
            or writer.installation_root != view.installation_root
            or view.guard_profile_fingerprint != profile.fingerprint()
        ):
            raise Refusal("readonly_runtime_configuration")
        inspection_binding.validate()
        self._writer, self._binding, self._profile = writer, inspection_binding, profile
        self._view = view
        self._verify_lifetime = verify_lifetime
        self._now, self._clock, self._pid = now, monotonic, os.getpid()
        self._network = RegistrationNetworkInspector(
            view.observe_locked,
            network_profile,
            execute=execute,
            now=now,
            monotonic=monotonic,
        )

    @property
    def installation_root(self) -> Path:
        return self._writer.installation_root

    @property
    def inspection_binding(self) -> DispatchBinding:
        return self._binding

    @property
    def writer(self) -> WriterLifecycle:
        return self._writer

    @property
    def view(self) -> RegistrationViewInspector:
        return self._view

    @property
    def profile(self) -> GuardedClientProfile:
        return self._profile

    def verify_lifetime(self, writer: WriterIncarnation) -> None:
        """Apply the composed generation check in addition to independent enforcement."""
        if self._verify_lifetime is not None:
            self._verify_lifetime(writer)

    def observe_locked(self, client: str) -> ReadonlyRuntimeObservation:
        """Strict supervision: unresolved history always refuses before socket availability."""
        return self._observe(client, strict_history=True)

    def observe_preparation_locked(self, client: str) -> ReadonlyRuntimeObservation:
        """Measurements only; each transition controller must still gate its own exact journal intent."""
        return self._observe(client, strict_history=False)

    def _observe(
        self, client: str, *, strict_history: bool
    ) -> ReadonlyRuntimeObservation:
        if (
            self._pid != os.getpid()
            or client != self._binding.client_id
            or self._view.guard_profile_fingerprint != self._profile.fingerprint()
        ):
            raise Refusal("readonly_runtime_identity")
        started, stamp = self._clock(), self._now()
        _fresh(stamp, stamp)
        try:
            with operator_database(self.installation_root, readonly=True) as db:
                if strict_history and (
                    db.execute(
                        "SELECT 1 FROM promotions WHERE client=? LIMIT 1", (client,)
                    ).fetchone()
                    is not None
                    or db.execute(
                        "SELECT 1 FROM dispatches WHERE state='started' LIMIT 1"
                    ).fetchone()
                    is not None
                    or db.execute(
                        "SELECT 1 FROM relocations WHERE state<>'complete' LIMIT 1"
                    ).fetchone()
                    is not None
                ):
                    raise Refusal("readonly_runtime_transition_unsettled")
            first = self._writer.running_incarnation_locked(client)
            if strict_history:
                self.verify_lifetime(first)
            network = self._network.observe_locked(self._binding)
            last = self._writer.running_incarnation_locked(client)
            if (
                first != last
                or self._view.guard_profile_fingerprint != self._profile.fingerprint()
                or last.anchor.client_image != self._profile.image_id
                or (network.view.client_pid, network.view.client_start_ticks)
                != (last.pid, last.start_ticks)
                or self._clock() - started >= 5
            ):
                raise Refusal("readonly_runtime_changed")
            observed = min(stamp, network.observed_at_ms)
            _fresh(observed, self._now())
            return ReadonlyRuntimeObservation(last, network, observed)
        except (OSError, sqlite3.Error, ValueError, UnicodeError, TypeError, KeyError):
            raise Refusal("readonly_runtime_unavailable") from None
