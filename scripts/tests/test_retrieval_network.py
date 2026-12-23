"""Check exported-state comparison with synthetic profiles; no runtime qualification claim."""

from __future__ import annotations

import base64
import subprocess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding
from retrieval_network import (
    RegistrationNetworkInspector,
    RegistrationNetworkObservation,
    RegistrationNetworkProfile,
    WritableNetworkInspector,
    WritableNetworkObservation,
    normalize_firewall,
)
from retrieval_view import RegistrationViewObservation, WritableViewObservation

FIREWALL = """*filter
:INPUT DROP [0:0]
:FORWARD DROP [0:0]
:OUTPUT DROP [0:0]
-A OUTPUT -o lo -j ACCEPT
-A OUTPUT -o tun0 -j ACCEPT
COMMIT"""


class WritableFixture:
    """Keep the shared comparator and exported policy real; substitute process/view input only."""

    def __init__(self) -> None:
        self.raw = Fixture()
        old = self.raw.view
        self.view = WritableViewObservation(
            old.binding,
            old.observed_at_ms,
            old.gateway_id,
            old.client_pid,
            old.client_start_ticks,
            old.mount_namespace,
            old.payload_mount_id,
            old.device,
            old.inode,
            old.gateway_pid,
            old.gateway_start_ticks,
            "1" * 64,
        )
        self.inspector = WritableNetworkInspector(
            self.observe_view,
            self.raw.expected,
            execute=self.raw.exchange,
            now=lambda: self.raw.now,
            monotonic=lambda: self.raw.elapsed,
        )

    def observe_view(self, binding: DispatchBinding) -> WritableViewObservation:
        assert binding == self.raw.binding
        self.raw.view_calls += 1
        self.raw.on_view(self.raw.view_calls)
        return replace(self.view, observed_at_ms=self.raw.now)


def test_writable_network_compares_real_policy_without_becoming_readonly_proof() -> (
    None
):
    h = WritableFixture()
    result = h.inspector.observe_locked(h.raw.binding)
    assert isinstance(result, WritableNetworkObservation)
    assert not isinstance(result, RegistrationNetworkObservation)
    assert result.view == h.view
    assert result.binding is h.raw.binding
    assert result.profile_fingerprint == h.raw.profile.fingerprint()
    assert result.handshake_at_ms == 990_000
    assert result.view.guard_profile_fingerprint == "1" * 64
    assert len(h.raw.calls) == 2
    assert h.raw.view_calls == 2
    assert all(
        call[:3] == ["docker", "exec", h.raw.profile.gateway_id] for call in h.raw.calls
    )


def test_writable_network_refuses_readonly_sibling_before_gateway_io() -> None:
    h = WritableFixture()
    h.view = cast(WritableViewObservation, h.raw.view)
    with pytest.raises(Refusal, match="network_view_changed"):
        h.inspector.observe_locked(h.raw.binding)
    assert h.raw.calls == []


@pytest.mark.parametrize(
    "kind",
    [
        "policy",
        "handshake",
        "guard-identity",
        "pid",
        "phase",
        "deadline",
        "missing-guard",
    ],
)
def test_writable_network_keeps_policy_freshness_and_phase_fences(kind: str) -> None:
    h = WritableFixture()
    if kind == "policy":
        h.raw.frames[7] = FIREWALL.replace(":OUTPUT DROP", ":OUTPUT ACCEPT")
    elif kind == "handshake":
        h.raw.frames[3] = h.raw.peer_key + "\t1"
    elif kind == "missing-guard":
        h.view = replace(h.view, guard_profile_fingerprint="")
    elif kind == "deadline":
        h.raw.on_exchange = lambda _count: setattr(h.raw, "elapsed", 5)
    else:

        def change(count: int) -> None:
            if count != 2:
                return
            if kind == "guard-identity":
                h.view = replace(h.view, guard_profile_fingerprint="2" * 64)
            elif kind == "pid":
                h.view = replace(h.view, client_start_ticks=43)
            else:
                h.view = cast(WritableViewObservation, h.raw.view)

        h.raw.on_view = change
    with pytest.raises(Refusal, match="network_"):
        h.inspector.observe_locked(h.raw.binding)


def test_readonly_network_boundary_rejects_writable_sibling_before_egress() -> None:
    h = Fixture()
    old = h.view
    writable = WritableViewObservation(
        old.binding,
        old.observed_at_ms,
        old.gateway_id,
        old.client_pid,
        old.client_start_ticks,
        old.mount_namespace,
        old.payload_mount_id,
        old.device,
        old.inode,
        old.gateway_pid,
        old.gateway_start_ticks,
        "1" * 64,
    )
    # Deliberately violate static typing to test the actual runtime boundary.
    h.view = cast(RegistrationViewObservation, writable)
    with pytest.raises(Refusal, match="network_view_changed"):
        h.inspector.observe_locked(h.binding)
    assert h.calls == []


class Fixture:
    """Keep the comparator real; supply independent view data and double process I/O/time."""

    def __init__(self) -> None:
        self.binding = DispatchBinding(
            "a" * 16,
            "b" * 64,
            "net:[1234]",
            str(uuid4()),
            str(uuid4()),
            "source",
            "movie.mp4",
            "c" * 40,
            "d" * 64,
            "e" * 64,
            4,
        )
        self.now, self.elapsed = 1_000_000, 0.0
        self.view = RegistrationViewObservation(
            self.binding, self.now, "f" * 64, 101, 42, "mnt:[101]", 2, 55, 66, 201, 43
        )
        self.local_key = base64.b64encode(bytes(range(32))).decode()
        self.peer_key = base64.b64encode(bytes(range(32, 64))).decode()
        self.profile = RegistrationNetworkProfile(
            self.binding,
            self.view.gateway_id,
            self.local_key,
            self.peer_key,
            "9.9.9.9:51820",
            "off",
            30_000,
            normalize_firewall(FIREWALL),
            normalize_firewall(FIREWALL),
            ("default dev tun0 table 51820", "9.9.9.9 via 10.1.0.1 dev eth0"),
            ("0: from all lookup local", "100: from all lookup 51820"),
            (),
            (),
        )
        self.frames = [
            self.local_key,
            self.peer_key + "\t" + self.profile.endpoint,
            self.peer_key + "\t0.0.0.0/0",
            self.peer_key + "\t990",
            "off",
            "iptables v1.8.13 (nf_tables)",
            "ip6tables v1.8.13 (nf_tables)",
            FIREWALL,
            FIREWALL,
            "\n".join(self.profile.routes_v4),
            "\n".join(self.profile.rules_v4),
            "",
            "",
            "1",
            "nameserver 127.0.0.1",
            self.binding.namespace_id,
        ]
        self.calls: list[list[str]] = []
        self.view_calls, self.profile_calls = 0, 0
        self.on_view: Callable[[int], None] = lambda _count: None
        self.on_profile: Callable[[int], None] = lambda _count: None
        self.on_exchange: Callable[[int], None] = lambda _count: None
        self.raw_override: bytes | None = None
        self.inspector = RegistrationNetworkInspector(
            self.observe_view,
            self.expected,
            execute=self.exchange,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )

    def observe_view(self, binding: DispatchBinding) -> RegistrationViewObservation:
        assert binding == self.binding
        self.view_calls += 1
        self.on_view(self.view_calls)
        return replace(self.view, observed_at_ms=self.now)

    def expected(self, binding: DispatchBinding) -> RegistrationNetworkProfile:
        assert binding == self.binding
        self.profile_calls += 1
        self.on_profile(self.profile_calls)
        return self.profile

    def exchange(self, args: list[str], data: bytes, limit: int) -> bytes:
        assert args[:-1] == [
            "docker",
            "exec",
            self.view.gateway_id,
            "/usr/bin/env",
            "-i",
            "PATH=/usr/bin:/bin:/usr/sbin:/sbin",
            "LC_ALL=C",
            "/bin/sh",
            "-c",
        ]
        assert data == b""
        assert limit == 1024 * 1024
        assert self.peer_key not in repr(args)
        assert self.profile.endpoint not in repr(args)
        self.calls.append(args)
        self.on_exchange(len(self.calls))
        return (
            self.raw_override
            if self.raw_override is not None
            else ("\x00".join(self.frames) + "\x00").encode()
        )

    def observe(self) -> RegistrationNetworkObservation:
        return self.inspector.observe_locked(self.binding)


def test_matches_complete_profile_without_exporting_raw_network_details() -> None:
    h = Fixture()
    result = h.observe()
    assert result.binding == h.binding
    assert result.observed_at_ms == h.now
    assert result.profile_fingerprint == h.profile.fingerprint()
    assert result.handshake_at_ms == 990_000
    assert result.view == h.view
    assert len(h.calls) == h.view_calls == h.profile_calls == 2
    assert not hasattr(result, "vpn_ready")
    assert not hasattr(result, "payload_writes_blocked")
    assert h.profile.endpoint not in repr(result)
    assert h.peer_key not in repr(h.profile)
    helper = h.calls[0][-1]
    assert "private-key" not in helper
    assert "preshared-keys" not in helper
    assert "dump" not in helper
    assert "showconf" not in helper
    assert "iptables-save\n" in helper
    assert "iptables-restore" not in helper


def test_later_first_view_timestamp_is_valid_and_oldest_operation_time_is_retained() -> (
    None
):
    h = Fixture()
    beginning = h.now
    h.on_view = lambda _count: setattr(h, "now", h.now + 1)
    assert h.observe().observed_at_ms == beginning


def test_handshake_can_refresh_between_rounds() -> None:
    h = Fixture()

    def refresh(count: int) -> None:
        if count == 2:
            h.frames[3] = h.peer_key + "\t999"

    h.on_exchange = refresh
    assert h.observe().handshake_at_ms == 999_000


@pytest.mark.parametrize(
    "field,value",
    [
        ("endpoint", "127.0.0.1:51820"),
        ("endpoint", "224.0.0.1:51820"),
        ("endpoint", "vpn.example:51820"),
        ("endpoint", "9.9.9.9:051820"),
        ("local_public_key", "not-a-key"),
        ("peer_public_key", base64.b64encode(bytes(32)).decode()),
        ("maximum_handshake_age_ms", 180001),
        ("maximum_handshake_age_ms", True),
        ("routes_v4", ()),
        ("gateway_id", "not-an-id"),
    ],
)
def test_invalid_expected_profile_refuses_before_view_or_process_io(
    field: str, value: object
) -> None:
    h = Fixture()
    # Deliberately malformed negative input, including types rejected by the typed constructor.
    h.profile = replace(h.profile)
    object.__setattr__(h.profile, field, value)
    with pytest.raises(Refusal):
        h.observe()
    assert h.calls == []
    assert h.view_calls == 0


@pytest.mark.parametrize(
    "frame,value",
    [
        (0, "unexpected-local-key"),
        (1, "unexpected-peer 9.9.9.9:51820"),
        (2, "unexpected-peer 0.0.0.0/0"),
        (4, "0x123"),
        (5, "iptables v1.8.13 (legacy)"),
        (6, "ip6tables v1.8.13 (legacy)"),
        (9, "default via 10.1.0.1 dev eth0"),
        (10, "0: from all lookup main"),
        (11, "default dev eth0"),
        (12, "0: from all lookup main"),
        (13, "0"),
        (14, "nameserver 1.1.1.1"),
    ],
)
def test_wrong_tunnel_backend_routes_dns_or_ipv6_refuses(
    frame: int, value: str
) -> None:
    h = Fixture()
    h.frames[frame] = value
    with pytest.raises(Refusal):
        h.observe()
    assert len(h.calls) == 1


@pytest.mark.parametrize(
    "kind", ["missing", "zero", "old", "future", "multiple", "wrong-peer"]
)
def test_handshake_must_belong_to_the_only_peer_and_be_recent(kind: str) -> None:
    h = Fixture()
    values = {
        "missing": "",
        "zero": h.peer_key + " 0",
        "old": h.peer_key + " 969",
        "future": h.peer_key + " 1001",
        "multiple": h.frames[3] + "\n" + h.frames[3],
        "wrong-peer": h.local_key + " 990",
    }
    h.frames[3] = values[kind]
    with pytest.raises(Refusal, match="network_handshake"):
        h.observe()


def test_handshake_is_rechecked_after_final_view_collection() -> None:
    h = Fixture()
    h.profile = replace(h.profile, maximum_handshake_age_ms=1000)
    h.frames[3] = h.peer_key + " 999"

    def delay(count: int) -> None:
        if count == 2:
            h.now += 1

    h.on_view = delay
    with pytest.raises(Refusal, match="network_handshake_stale"):
        h.observe()


@pytest.mark.parametrize("frame", [7, 8])
@pytest.mark.parametrize(
    "kind",
    ["allow-all", "reordered", "changed-default", "missing-commit", "extra-table"],
)
def test_complete_ordered_firewall_must_match(frame: int, kind: str) -> None:
    h = Fixture()
    if kind == "allow-all":
        h.frames[frame] = FIREWALL.replace("COMMIT", "-A OUTPUT -j ACCEPT\nCOMMIT")
    elif kind == "reordered":
        h.frames[frame] = FIREWALL.replace(
            "-A OUTPUT -o lo -j ACCEPT\n-A OUTPUT -o tun0 -j ACCEPT",
            "-A OUTPUT -o tun0 -j ACCEPT\n-A OUTPUT -o lo -j ACCEPT",
        )
    elif kind == "changed-default":
        h.frames[frame] = FIREWALL.replace(":OUTPUT DROP", ":OUTPUT ACCEPT")
    elif kind == "missing-commit":
        h.frames[frame] = FIREWALL.replace("COMMIT", "")
    else:
        h.frames[frame] = FIREWALL + "\n*nat\n:OUTPUT ACCEPT [0:0]\nCOMMIT"
    with pytest.raises(Refusal, match="network_policy_changed|network_firewall"):
        h.observe()


def test_only_generated_comments_and_chain_counters_are_ignored() -> None:
    h = Fixture()
    h.frames[7] = (
        "# Generated at a different time\n"
        + FIREWALL.replace("[0:0]", "[123:456]")
        + "\n# Completed at a different time"
    )
    assert h.observe().profile_fingerprint == h.profile.fingerprint()


def test_quoted_match_whitespace_is_not_normalized_away() -> None:
    h = Fixture()
    original = FIREWALL.replace(
        "COMMIT", '-A OUTPUT -m string --string "one  two" --algo bm -j DROP\nCOMMIT'
    )
    h.profile = replace(h.profile, firewall_v4=normalize_firewall(original))
    h.frames[7] = original.replace("one  two", "one two")
    with pytest.raises(Refusal, match="network_policy_changed"):
        h.observe()


@pytest.mark.parametrize(
    "kind",
    [
        "gateway-pid",
        "gateway-start",
        "client-start",
        "mount",
        "binding",
        "profile",
        "wall-clock",
        "elapsed",
        "handshake-regression",
    ],
)
def test_changes_during_collection_never_publish_an_observation(kind: str) -> None:
    h = Fixture()

    def change_view(count: int) -> None:
        if count != 2:
            return
        if kind == "gateway-pid":
            h.view = replace(h.view, gateway_pid=202)
        elif kind == "gateway-start":
            h.view = replace(h.view, gateway_start_ticks=44)
        elif kind == "client-start":
            h.view = replace(h.view, client_start_ticks=43)
        elif kind == "mount":
            h.view = replace(h.view, payload_mount_id=3)
        elif kind == "binding":
            h.view = replace(
                h.view, binding=replace(h.binding, namespace_id="net:[9999]")
            )
        elif kind == "wall-clock":
            h.now += 5001
        elif kind == "elapsed":
            h.elapsed = 5

    def change_profile(count: int) -> None:
        if kind == "profile" and count == 2:
            h.profile = replace(h.profile, rules_v4=("0: from all lookup main",))

    def change_exchange(count: int) -> None:
        if kind == "handshake-regression" and count == 2:
            h.frames[3] = h.peer_key + " 989"

    h.on_view, h.on_profile, h.on_exchange = (
        change_view,
        change_profile,
        change_exchange,
    )
    with pytest.raises(Refusal):
        h.observe()


@pytest.mark.parametrize("value", ["", "net:[1]", "mnt:[1]"])
def test_gateway_in_another_namespace_refuses(value: str) -> None:
    h = Fixture()
    h.frames[15] = value
    with pytest.raises(Refusal, match="^network_namespace_changed$"):
        h.observe()


@pytest.mark.parametrize("raw", [b"", b"extra\x00", b"\xff", b"x" * (1024 * 1024 + 1)])
def test_malformed_or_oversized_helper_frames_refuse(raw: bytes) -> None:
    h = Fixture()
    h.raw_override = raw
    with pytest.raises(Refusal, match="network_observation"):
        h.observe()


def test_failed_read_is_not_interpreted_as_empty_policy() -> None:
    h = Fixture()

    def fail(_count: int) -> None:
        raise Refusal("synthetic_io_failure")

    h.on_exchange = fail
    with pytest.raises(Refusal, match="synthetic_io_failure"):
        h.observe()


@pytest.mark.parametrize("failure", ["", "wg", "iptables-save"])
def test_real_helper_frames_reads_and_aborts_on_failed_tool(
    tmp_path: Path, failure: str
) -> None:
    helper = Path(__file__).parents[1] / "retrieval-network-read.sh"
    tools = tmp_path / "tools"
    tools.mkdir()
    # This PATH contains no real network, firewall, routing or file-reading tools.
    stub = """#!/bin/sh
if [ "${NETWORK_TEST_FAIL:-}" = "${0##*/}" ]; then exit 73; fi
case "$*" in *private-key*|*preshared-keys*|*dump*|*showconf*) exit 74;; esac
printf '%s\n' "$*"
"""
    for name in (
        "wg",
        "iptables",
        "ip6tables",
        "iptables-save",
        "ip6tables-save",
        "ip",
        "cat",
        "readlink",
    ):
        tool = tools / name
        tool.write_text(stub)
        tool.chmod(0o700)
    result = subprocess.run(
        ["/bin/sh", str(helper)],
        env={"PATH": str(tools), "NETWORK_TEST_FAIL": failure},
        capture_output=True,
        timeout=5,
        check=False,
    )
    if failure:
        assert result.returncode == 73
        assert result.stdout.count(b"\x00") == (0 if failure == "wg" else 7)
    else:
        assert result.returncode == 0
        frames = result.stdout.split(b"\x00")
        assert len(frames) == 17
        assert frames[-1] == b""
        assert frames[0] == b"show tun0 public-key\n"
        assert frames[9] == b"-4 route show table all\n"
        assert frames[15] == b"/proc/self/ns/net\n"
