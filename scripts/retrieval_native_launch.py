"""Start the exact guarded client once, from the engine, before any socket opens (#564, S4)."""

from __future__ import annotations

import signal
import time
from collections.abc import Callable
from pathlib import Path
from types import FrameType, TracebackType
from typing import Self

import retrieval_lifetime as lifetime
from retrieval_config import Refusal
from retrieval_native_lifetime import observe_launch_boundary, observe_native_lifetime
from retrieval_native_service import EnforcementParts
from retrieval_network import (
    RegistrationNetworkInspector,
    RegistrationNetworkObservation,
)
from retrieval_writer import WriterAnchor, WriterIncarnation

_ROOT = Path("/")
OWNERSHIP_WAIT = 30.0
# The launch refuses an observation older than five seconds, retries included.
NETWORK_WAIT = 3.0


class StopLatch:
    """Remember a stop signal received before the control service installs its own handlers."""

    def __init__(self) -> None:
        self._requested = False
        self._previous: dict[int, signal._HANDLER] = {}

    def requested(self) -> bool:
        return self._requested

    def _stop(self, _signum: int, _frame: FrameType | None) -> None:
        self._requested = True

    def __enter__(self) -> Self:
        for number in (signal.SIGTERM, signal.SIGINT):
            self._previous[number] = signal.signal(number, self._stop)
        return self

    def __exit__(
        self,
        _type: type[BaseException] | None,
        _value: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        for number, previous in self._previous.items():
            signal.signal(number, previous)


def wait_for_ownership(
    generation: str,
    stopped: Callable[[], bool],
    *,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Wait for the root record that names the writer group, which starts after this engine.

    Only an absent record is waited for. The start command must publish it with one rename:
    a partial or invalid record refuses at once.
    """
    deadline = monotonic() + OWNERSHIP_WAIT
    while True:
        if stopped():
            raise Refusal("native_start_stopped")
        try:
            with lifetime._directory(_ROOT, lifetime._RECORD_DIRECTORY) as parent:
                lifetime._record(parent, generation)
            return
        except FileNotFoundError:
            pass
        except (OSError, lifetime.LifetimeRefusal):
            raise Refusal("native_ownership_unavailable") from None
        if monotonic() >= deadline:
            raise Refusal("native_ownership_timeout")
        sleep(0.1)


def launch_client(
    parts: EnforcementParts,
    stopped: Callable[[], bool],
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Verify the empty boundary, then launch once and verify the live client.

    The caller withdraws the client after any failure of this function.
    """
    configuration = parts.configuration
    binding = configuration.inspection_binding
    path = lifetime.generation_path(configuration.generation)
    parent = path.rsplit("/", 1)[1]

    def unchanged(measured: str) -> None:
        if measured != configuration.lifetime_package_digest:
            raise Refusal("native_lifetime_package_changed")

    def permit(anchor: WriterAnchor) -> bool:
        return not stopped() and (
            anchor.installation_id,
            anchor.storage_id,
            anchor.client_id,
            anchor.cgroup_path,
        ) == (
            binding.installation_id,
            binding.storage_id,
            binding.client_id,
            path,
        )

    inspector = RegistrationNetworkInspector(
        parts.readonly_view.observe_locked,
        parts.network,
        execute=parts.execute,
        now=parts.now,
        monotonic=parts.monotonic,
    )

    def observe(_anchor: WriterAnchor) -> RegistrationNetworkObservation:
        # Docker answers before the guard has finished preparing the client process.
        deadline = parts.monotonic() + NETWORK_WAIT
        while True:
            try:
                return inspector.observe_locked(binding)
            except Refusal:
                if stopped() or parts.monotonic() >= deadline:
                    raise
                sleep(0.25)

    unchanged(observe_launch_boundary(configuration.generation, execute=parts.execute))
    if stopped():
        raise Refusal("native_start_stopped")
    parts.writer.prepare(binding.client_id, parent, path)
    running = parts.writer.launch(
        binding.client_id,
        maximum_rate=configuration.maximum_rate,
        permit_start=permit,
        observe_network=observe,
    )
    view = running.network.view
    unchanged(
        observe_native_lifetime(
            configuration.generation,
            WriterIncarnation(running.anchor, view.client_pid, view.client_start_ticks),
            execute=parts.execute,
        )
    )
