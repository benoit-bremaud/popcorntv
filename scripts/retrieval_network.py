"""Compare public tunnel/exported kernel policy to a trusted profile; no activation grant."""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from retrieval_client import Executor, bounded_exchange
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding
from retrieval_view import RegistrationViewObservation, WritableViewObservation

MAX_BYTES = 1024 * 1024
MAX_LINES = 2048
POLICY_FIELDS = (
    "firewall_v4",
    "firewall_v6",
    "routes_v4",
    "rules_v4",
    "routes_v6",
    "rules_v6",
)


def _lines(raw: str) -> tuple[str, ...]:
    if not isinstance(raw, str):
        raise Refusal("network_policy_invalid")
    try:
        encoded = raw.encode("utf-8")
    except UnicodeError:
        raise Refusal("network_policy_invalid") from None
    if len(encoded) > MAX_BYTES or any(
        ord(char) < 32 and char not in "\t\n" for char in raw
    ):
        raise Refusal("network_policy_invalid")
    lines = tuple(line for line in raw.split("\n") if line.strip())
    if len(lines) > MAX_LINES:
        raise Refusal("network_policy_budget")
    return lines


def _text(raw: str) -> tuple[str, ...]:
    return tuple(" ".join(line.split()) for line in _lines(raw))


def normalize_firewall(raw: str) -> tuple[str, ...]:
    """Preserve ordered policy; ignore only generated comments and chain counters."""
    result: list[str] = []
    tables: set[str] = set()
    table: str | None = None
    chains: dict[str, str] = {}
    filter_defaults: dict[str, str] = {}
    for line in _lines(raw):
        if line.startswith("#"):
            continue
        if line != line.strip():
            raise Refusal("network_firewall_invalid")
        if line.startswith("*"):
            if (
                table is not None
                or line[1:] not in {"raw", "mangle", "nat", "filter", "security"}
                or line in tables
            ):
                raise Refusal("network_firewall_invalid")
            table, chains = line[1:], {}
            tables.add(line)
        elif line == "COMMIT":
            if table is None:
                raise Refusal("network_firewall_invalid")
            table = None
        elif line.startswith(":"):
            match = re.fullmatch(
                r":([A-Za-z0-9_-]+) (ACCEPT|DROP|-) \[[0-9]+:[0-9]+\]", line
            )
            if table is None or match is None or match[1] in chains:
                raise Refusal("network_firewall_invalid")
            chains[match[1]] = match[2]
            if table == "filter" and match[1] in {"INPUT", "FORWARD", "OUTPUT"}:
                filter_defaults[match[1]] = match[2]
            line = ":" + match[1] + " " + match[2] + " [0:0]"
        elif line.startswith("-A "):
            if table is None or line.split()[1] not in chains:
                raise Refusal("network_firewall_invalid")
        else:
            raise Refusal("network_firewall_invalid")
        result.append(line)
    if table is not None or filter_defaults != {
        "INPUT": "DROP",
        "FORWARD": "DROP",
        "OUTPUT": "DROP",
    }:
        raise Refusal("network_firewall_defaults")
    return tuple(result)


def _key(value: str) -> None:
    if not isinstance(value, str) or len(value) != 44:
        raise Refusal("network_profile_invalid")
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, TypeError):
        raise Refusal("network_profile_invalid") from None
    if len(raw) != 32 or raw == bytes(32) or base64.b64encode(raw).decode() != value:
        raise Refusal("network_profile_invalid")


@dataclass(frozen=True, repr=False)
class RegistrationNetworkProfile:
    """Independently reviewed expectations; constructing this is not policy qualification."""

    binding: DispatchBinding
    gateway_id: str
    local_public_key: str
    peer_public_key: str
    endpoint: str
    fwmark: str
    maximum_handshake_age_ms: int
    firewall_v4: tuple[str, ...]
    firewall_v6: tuple[str, ...]
    routes_v4: tuple[str, ...]
    rules_v4: tuple[str, ...]
    routes_v6: tuple[str, ...]
    rules_v6: tuple[str, ...]

    def fingerprint(self) -> str:
        """Validate and identify the complete expected profile; never approve a captured state."""
        self.binding.validate()
        if (
            not isinstance(self.gateway_id, str)
            or re.fullmatch(r"[0-9a-f]{64}", self.gateway_id) is None
            or self.gateway_id == self.binding.client_id
        ):
            raise Refusal("network_profile_invalid")
        _key(self.local_public_key)
        _key(self.peer_public_key)
        if self.local_public_key == self.peer_public_key:
            raise Refusal("network_profile_invalid")
        if not isinstance(self.endpoint, str) or len(self.endpoint) > 32:
            raise Refusal("network_profile_invalid")
        try:
            address, port = self.endpoint.split(":")
            endpoint = ipaddress.IPv4Address(address)
            if (
                not endpoint.is_global
                or endpoint.is_multicast
                or str(endpoint) != address
                or str(int(port)) != port
                or not 1 <= int(port) <= 65535
            ):
                raise Refusal("network_profile_invalid")
        except (ValueError, AttributeError):
            raise Refusal("network_profile_invalid") from None
        if (
            not isinstance(self.fwmark, str)
            or (
                self.fwmark != "off"
                and re.fullmatch(r"0x[1-9a-f][0-9a-f]{0,7}", self.fwmark) is None
            )
            or type(self.maximum_handshake_age_ms) is not int
            or not 1 <= self.maximum_handshake_age_ms <= 180_000
        ):
            raise Refusal("network_profile_invalid")
        policy: list[tuple[str, ...]] = []
        for field in POLICY_FIELDS:
            lines = getattr(self, field)
            if (
                type(lines) is not tuple
                or (not lines and field not in {"routes_v6", "rules_v6"})
                or any(not isinstance(line, str) for line in lines)
            ):
                raise Refusal("network_profile_invalid")
            text = "\n".join(lines)
            normalized = (
                normalize_firewall(text)
                if field.startswith("firewall")
                else _text(text)
            )
            if lines != normalized:
                raise Refusal("network_profile_invalid")
            policy.append(lines)
        encoded = json.dumps(
            [
                self.binding.encode(),
                self.gateway_id,
                self.local_public_key,
                self.peer_public_key,
                self.endpoint,
                self.fwmark,
                self.maximum_handshake_age_ms,
                policy,
            ],
            separators=(",", ":"),
        ).encode()
        if len(encoded) > MAX_BYTES:
            raise Refusal("network_profile_budget")
        return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, repr=False)
class _NetworkEvidence[View: (RegistrationViewObservation, WritableViewObservation)]:
    """Fresh matched exported state; no complete VPN, policy or writer-finality grant."""

    binding: DispatchBinding
    observed_at_ms: int
    profile_fingerprint: str
    handshake_at_ms: int
    maximum_handshake_age_ms: int
    view: View


@dataclass(frozen=True, repr=False)
class RegistrationNetworkObservation(_NetworkEvidence[RegistrationViewObservation]):
    """Fresh readonly registration network evidence; no activation authority."""


@dataclass(frozen=True, repr=False)
class WritableNetworkObservation(_NetworkEvidence[WritableViewObservation]):
    """Fresh writable network evidence; never a readonly launch/registration proof."""


def _fresh(stamp: int, now: int) -> None:
    if (
        type(stamp) is not int
        or type(now) is not int
        or not 0 <= stamp <= now <= 9007199254740991
        or now - stamp > 5000
    ):
        raise Refusal("network_observation_stale")


def _inspect_frames(raw: bytes, profile: RegistrationNetworkProfile, now: int) -> int:
    if len(raw) > MAX_BYTES:
        raise Refusal("network_observation_budget")
    try:
        frames = raw.decode("utf-8").split("\x00")
    except UnicodeError:
        raise Refusal("network_observation_invalid") from None
    if len(frames) != 17 or frames[-1] != "":
        raise Refusal("network_observation_invalid")
    values = [_text(frame) for frame in frames[:-1]]
    if values[15] != (profile.binding.namespace_id,):
        raise Refusal("network_namespace_changed")
    public, endpoint, allowed, handshake, mark = values[:5]
    peer = profile.peer_public_key
    if (
        public != (profile.local_public_key,)
        or endpoint != (peer + " " + profile.endpoint,)
        or allowed != (peer + " 0.0.0.0/0",)
        or mark != (profile.fwmark,)
    ):
        raise Refusal("network_tunnel_mismatch")
    if len(handshake) != 1:
        raise Refusal("network_handshake_unavailable")
    fields = handshake[0].split()
    if (
        len(fields) != 2
        or fields[0] != peer
        or re.fullmatch(r"[1-9][0-9]{0,12}", fields[1]) is None
    ):
        raise Refusal("network_handshake_unavailable")
    stamp = int(fields[1]) * 1000
    if stamp > now or now - stamp > profile.maximum_handshake_age_ms:
        raise Refusal("network_handshake_stale")
    if values[5] != ("iptables v1.8.13 (nf_tables)",) or values[6] != (
        "ip6tables v1.8.13 (nf_tables)",
    ):
        raise Refusal("network_firewall_backend")
    actual = (
        normalize_firewall(frames[7]),
        normalize_firewall(frames[8]),
        values[9],
        values[10],
        values[11],
        values[12],
    )
    if actual != tuple(getattr(profile, field) for field in POLICY_FIELDS):
        raise Refusal("network_policy_changed")
    if values[13] != ("1",) or values[14] != ("nameserver 127.0.0.1",):
        raise Refusal("network_ipv6_or_dns")
    return stamp


class _NetworkInspector[View: (RegistrationViewObservation, WritableViewObservation)]:
    """Compare fixed observations under the caller's held lifecycle lock; never mutate policy."""

    _view_type: type[View]

    def __init__(
        self,
        view: Callable[[DispatchBinding], View],
        profile: Callable[[DispatchBinding], RegistrationNetworkProfile],
        *,
        execute: Executor = bounded_exchange,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._view: Callable[[DispatchBinding], View] = view
        self._profile, self._execute = profile, execute
        self._now, self._monotonic = now, monotonic

    def _observe_locked(self, binding: DispatchBinding) -> _NetworkEvidence[View]:
        """Retain the oldest evidence timestamp; no listener or normal-runtime wiring exists."""
        binding.validate()
        started, stamp = self._monotonic(), self._now()
        _fresh(stamp, stamp)
        expected = self._profile(binding)
        if (
            not isinstance(expected, RegistrationNetworkProfile)
            or expected.binding != binding
        ):
            raise Refusal("network_profile_invalid")
        fingerprint = expected.fingerprint()
        before = self._view(binding)
        self._check_view(before, expected, self._now())
        try:
            helper = Path(__file__).with_name("retrieval-network-read.sh").read_text()
        except (OSError, UnicodeError):
            raise Refusal("network_helper_unavailable") from None
        args = [
            "docker",
            "exec",
            expected.gateway_id,
            "/usr/bin/env",
            "-i",
            "PATH=/usr/bin:/bin:/usr/sbin:/sbin",
            "LC_ALL=C",
            "/bin/sh",
            "-c",
            helper,
        ]
        handshakes: list[int] = []
        for _round in range(2):
            self._budget(started)
            raw = self._execute(args, b"", MAX_BYTES)
            self._budget(started)
            handshakes.append(_inspect_frames(raw, expected, self._now()))
        after = self._view(binding)
        self._check_view(after, expected, self._now())
        final_profile = self._profile(binding)
        if (
            not isinstance(final_profile, RegistrationNetworkProfile)
            or final_profile.fingerprint() != fingerprint
            or replace(after, observed_at_ms=before.observed_at_ms) != before
            or handshakes[1] < handshakes[0]
        ):
            raise Refusal("network_observation_changed")
        now = self._now()
        self._check_view(after, expected, now)
        if now - handshakes[-1] > expected.maximum_handshake_age_ms:
            raise Refusal("network_handshake_stale")
        oldest = min(stamp, before.observed_at_ms, after.observed_at_ms)
        _fresh(oldest, now)
        self._budget(started)
        return _NetworkEvidence(
            binding,
            oldest,
            fingerprint,
            handshakes[-1],
            expected.maximum_handshake_age_ms,
            after,
        )

    def _budget(self, started: float) -> None:
        if self._monotonic() - started >= 5:
            raise Refusal("network_observation_timeout")

    def _check_view(
        self, view: View, profile: RegistrationNetworkProfile, now: int
    ) -> None:
        if (
            not isinstance(view, self._view_type)
            or view.binding != profile.binding
            or view.gateway_id != profile.gateway_id
            or (
                isinstance(view, WritableViewObservation)
                and re.fullmatch(r"[0-9a-f]{64}", view.guard_profile_fingerprint)
                is None
            )
        ):
            raise Refusal("network_view_changed")
        _fresh(view.observed_at_ms, now)


class RegistrationNetworkInspector(_NetworkInspector[RegistrationViewObservation]):
    """Compare only readonly registration views under the caller's lifecycle lock."""

    _view_type = RegistrationViewObservation

    def observe_locked(
        self, binding: DispatchBinding
    ) -> RegistrationNetworkObservation:
        evidence = self._observe_locked(binding)
        return RegistrationNetworkObservation(
            evidence.binding,
            evidence.observed_at_ms,
            evidence.profile_fingerprint,
            evidence.handshake_at_ms,
            evidence.maximum_handshake_age_ms,
            evidence.view,
        )


class WritableNetworkInspector(_NetworkInspector[WritableViewObservation]):
    """Independently compare exported policy around actual writable views; never mutate it."""

    _view_type = WritableViewObservation

    def observe_locked(self, binding: DispatchBinding) -> WritableNetworkObservation:
        evidence = self._observe_locked(binding)
        return WritableNetworkObservation(
            evidence.binding,
            evidence.observed_at_ms,
            evidence.profile_fingerprint,
            evidence.handshake_at_ms,
            evidence.maximum_handshake_age_ms,
            evidence.view,
        )
