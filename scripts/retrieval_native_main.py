"""Native retrieval engine entrypoint: `control.sock` and `search.sock` for one generation.

Run by the generated systemd unit as `python3 -I retrieval_native_main.py --generation <hex>`.
It waits for the root ownership record, loads the fixed operator files, composes the control
actor with the production enforcement reader and starts the guarded client once. Only then does
it serve `search.sock` on a non-daemon thread and `control.sock` on the main thread.
Any failure after the launch has begun withdraws the client.
On every exit the search relay is shut down, drained and closed before the control withdrawal;
the exit status is 0 only when that withdrawal is confirmed. No key and no path is ever logged.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__":
    # `-I` implies `-P`: the script directory is not on sys.path. Add only this root-owned,
    # immutable package directory, before any sibling import; cwd and PYTHONPATH stay out.
    sys.path.insert(0, str(Path(__file__).absolute().parent))

import argparse
import logging
import re
import threading
import time
from collections.abc import Callable, Sequence
from typing import Protocol

import retrieval_lifetime as lifetime
from retrieval_authority import NativeEnforcementObservation
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding
from retrieval_enforcement import canonical_json, production_enforcement
from retrieval_native_config import load_native_configuration, read_operator_file
from retrieval_native_launch import StopLatch, launch_client, wait_for_ownership
from retrieval_native_service import (
    EnforcementFactory,
    EnforcementParts,
    NativeRuntimeConfiguration,
    compose_native_service,
    run_native_service,
)
from retrieval_native_socket import NativeControlService
from retrieval_network import RegistrationNetworkObservation
from retrieval_relocation import RelocationDestination
from retrieval_search import (
    NativeSearchServer,
    NativeSearchService,
    ProwlarrGateway,
    ProwlarrKey,
)

KEY_LIMIT = 4096
_KEY_FIELDS = frozenset({"expiresAtMs", "key", "name"})
_SAFE_INTEGER = 2**53 - 1


class SearchBracket(Protocol):
    """The enforcement reader, also bracketing each Prowlarr exchange (ADR-0049 condition 4)."""

    def __call__(
        self,
        binding: DispatchBinding,
        destination: RelocationDestination | None,
        started: float,
    ) -> NativeEnforcementObservation: ...

    def observe_network(self) -> RegistrationNetworkObservation: ...

    def permit(self, observation: RegistrationNetworkObservation) -> bool: ...


Compose = Callable[
    [NativeRuntimeConfiguration, EnforcementFactory], NativeControlService
]
Run = Callable[..., None]
Launch = Callable[[EnforcementParts, Callable[[], bool]], None]
Wait = Callable[[str, Callable[[], bool]], None]


def _now() -> int:
    return time.time_ns() // 1_000_000


def load_prowlarr_key(generation: str, now: int) -> ProwlarrKey:
    """Read `<generation>.prowlarr.json` (root:1000, 0440, canonical, unexpired, ≤ 90 days)."""
    try:
        lifetime.generation_path(generation)
        data = canonical_json(
            read_operator_file(generation + ".prowlarr.json", KEY_LIMIT)
        )
        expires, value, name = data["expiresAtMs"], data["key"], data["name"]
        if (
            set(data) != _KEY_FIELDS
            or type(expires) is not int
            or not isinstance(value, str)
            or not isinstance(name, str)
            or type(now) is not int
            or not 0 <= now <= _SAFE_INTEGER
        ):
            raise ValueError
        key = ProwlarrKey(name, value, expires)
        key.value(now)
        return key
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        UnicodeError,
        RecursionError,
        Refusal,
        lifetime.LifetimeRefusal,
    ):
        raise Refusal("native_prowlarr_key_unavailable") from None


def _generation(argv: Sequence[str]) -> str | None:
    parser = argparse.ArgumentParser(
        prog="retrieval_native_main", add_help=False, allow_abbrev=False
    )
    parser.add_argument("--generation", required=True)
    if list(argv[:1]) != ["--generation"] or len(argv) != 2:
        return None
    try:
        parsed = parser.parse_args(list(argv))
    except SystemExit:
        return None
    generation = parsed.generation
    if (
        not isinstance(generation, str)
        or re.fullmatch(r"[0-9a-f]{32}", generation) is None
    ):
        return None
    return generation


def main(
    argv: Sequence[str],
    *,
    load_configuration: Callable[
        [str], NativeRuntimeConfiguration
    ] = load_native_configuration,
    load_key: Callable[[str, int], ProwlarrKey] = load_prowlarr_key,
    compose: Compose = compose_native_service,
    enforcement: Callable[[EnforcementParts], SearchBracket] = production_enforcement,
    run: Run = run_native_service,
    wait: Wait = wait_for_ownership,
    launch: Launch = launch_client,
    now: Callable[[], int] = _now,
) -> int:
    """Start both sockets for one generation; 0 only on confirmed withdrawal."""
    log = logging.getLogger("retrieval")
    generation = _generation(argv)
    if generation is None:
        log.error("retrieval.native_arguments_refused")
        return 2
    built: list[tuple[EnforcementParts, SearchBracket]] = []

    def captured(parts: EnforcementParts) -> SearchBracket:
        reader = enforcement(parts)
        built.append((parts, reader))
        return reader

    launched: NativeControlService | None = None
    search: NativeSearchServer | None = None
    relay: threading.Thread | None = None

    def stop_search() -> None:
        # shutdown() returns once the in-flight search has been answered (drain).
        nonlocal search
        server, search = search, None
        if server is None:
            return
        if relay is not None and relay.ident is not None:
            server.shutdown()
            relay.join()
        server.server_close()

    refusal = "retrieval.native_start_refused"
    with StopLatch() as latch:
        try:
            wait(generation, latch.requested)
            configuration = load_configuration(generation)
            key = load_key(generation, now())
            service = compose(configuration, captured)
            if len(built) != 1:
                raise Refusal("native_enforcement_unavailable")
            [(parts, reader)] = built
            launched = service
            launch(parts, latch.requested)
            gateway = ProwlarrGateway(
                configuration.installation_root,
                configuration.inspection_binding.client_id,
                configuration.prowlarr_port,
                key,
                observe_network=reader.observe_network,
                permit=reader.permit,
                now=now,
            )
            server = search = NativeSearchServer(
                configuration.socket_path.parent / "search.sock",
                NativeSearchService(
                    configuration.search_credential, key, gateway, now=now
                ),
            )
            relay = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": 0.25},
                name="retrieval-search",
                daemon=False,
            )
            refusal = "retrieval.native_service_failed"
            relay.start()
            run(
                service,
                configuration.socket_path,
                before_withdrawal=stop_search,
                stop_requested=latch.requested,
            )
            # Only a normal return confirms the withdrawal.
            launched = None
        except (Refusal, OSError):
            log.error(refusal)
            return 1
        finally:
            try:
                stop_search()
            finally:
                if launched is not None:
                    launched.withdraw_owned()
    return 0


def _entry(argv: Sequence[str], isolated: int) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if isolated != 1:
        logging.getLogger("retrieval").error("retrieval.native_isolation_required")
        return 2
    return main(argv)


if __name__ == "__main__":
    sys.exit(_entry(sys.argv[1:], sys.flags.isolated))
