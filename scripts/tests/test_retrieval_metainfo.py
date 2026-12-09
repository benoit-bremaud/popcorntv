"""Exercise fixed VPN metainfo fetch with real lifecycle/network validation and doubled IO."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from retrieval_client import MAX_HEADER, MAX_METAINFO
from retrieval_config import Refusal
from retrieval_metainfo import MetainfoDestination, MetainfoFetcher
from retrieval_network import RegistrationNetworkObservation
from test_retrieval_launch import Fixture as LaunchFixture


class Fixture(LaunchFixture):
    def __init__(self, base: Path) -> None:
        super().__init__(base)
        self.launch()
        self.destination = MetainfoDestination(
            "source",
            1,
            "c" * 40,
            4,
            "https://provider.example/source.torrent?token=synthetic-private",
            "1.1.1.1",
            self.now + 10_000,
            256 * 1024,
        )
        self.fetch_allowed = True
        self.on_fetch: Callable[[], None] = lambda: None
        self.body = b"unadmitted provider bytes"
        self.raw = (
            b"HTTP/1.1 200 OK\r\nContent-Type: application/x-bittorrent\r\n\r\n"
            + self.body
        )
        self.fetch_calls: list[tuple[list[str], bytes, int]] = []
        self.fetcher = MetainfoFetcher(
            self.root,
            self.client,
            lambda: self.observe_network(self.anchor),
            self.permit_fetch,
            execute=self.exchange_fetch,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )

    def permit_fetch(
        self, destination: MetainfoDestination, observed: RegistrationNetworkObservation
    ) -> bool:
        assert destination == self.destination and observed.binding == self.view.binding
        return self.fetch_allowed

    def exchange_fetch(self, args: list[str], data: bytes, limit: int) -> bytes:
        self.fetch_calls.append((args, data, limit))
        self.on_fetch()
        return self.raw


def test_fetches_only_into_private_bounded_bytes_inside_exact_client(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    result = h.fetcher.fetch(h.destination)
    assert result.data == h.body and result.destination == h.destination
    assert result.observed_at_ms == h.now
    assert len(h.fetch_calls) == 1
    args, data, limit = h.fetch_calls[0]
    assert args[:6] == ["docker", "exec", "-i", h.client, "curl", "--disable"]
    for pair in (
        ("--proto", "=https"),
        ("--noproxy", "*"),
        ("--proxy", ""),
        ("--interface", "tun0"),
        ("--max-redirs", "0"),
        ("--max-filesize", str(MAX_METAINFO)),
        ("--limit-rate", str(h.destination.maximum_bytes_per_second)),
    ):
        assert any(args[index : index + 2] == list(pair) for index in range(len(args)))
    assert h.destination.url not in args and "synthetic-private" not in repr(args)
    assert b'resolve = "provider.example:443:1.1.1.1"' in data
    assert h.destination.url.encode() in data
    assert limit == MAX_METAINFO + MAX_HEADER
    assert (
        h.count("start") == 1
    )  # Only the preceding fixture launch, never fetch activation.
    assert h.record()[0:2] == ("running", "settled")


@pytest.mark.parametrize(
    "url",
    [
        "http://provider.example/a",
        "https://127.0.0.1/a",
        "https://2130706433/a",
        "https://0x7f000001/a",
        "https://provider.example:444/a",
        "https://user:pass@provider.example/a",
        "https://provider.example/a#fragment",
        "https://provider.example/a\\b",
        'https://provider.example/a"b',
        "https://provider.example/a\nb",
        "https://provider.example./a",
        "https://provider..example/a",
    ],
)
def test_invalid_or_numeric_destination_is_refused_before_any_io(url: str) -> None:
    destination = MetainfoDestination(
        "source", 1, "c" * 40, 4, url, "1.1.1.1", 1_001_000, 256 * 1024
    )
    with pytest.raises(Refusal, match="destination_invalid"):
        destination.hostname(1_000_000)


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "10.0.0.1", "169.254.169.254", "224.0.0.1", "::1", "1.01.1.1"],
)
def test_only_canonical_public_ipv4_pins_are_accepted(address: str) -> None:
    destination = MetainfoDestination(
        "source",
        1,
        "c" * 40,
        4,
        "https://provider.example/a",
        address,
        1_001_000,
        256 * 1024,
    )
    with pytest.raises(Refusal, match="destination_invalid"):
        destination.hostname(1_000_000)


def test_independent_source_and_route_permit_is_mandatory(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.fetch_allowed = False
    with pytest.raises(Refusal, match="fetch_unqualified"):
        h.fetcher.fetch(h.destination)
    assert h.fetch_calls == []


@pytest.mark.parametrize(
    "kind", ["expired", "process", "profile", "timeout", "policy-loss"]
)
def test_changed_or_expired_post_fetch_scope_discards_bytes(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)

    def change() -> None:
        if kind == "expired":
            h.now += 10_001
        elif kind == "process":
            h.view.client_state["Pid"] = 102
        elif kind == "profile":
            h.net.profile = replace(h.net.profile, maximum_handshake_age_ms=31_000)
        elif kind == "timeout":
            h.elapsed += 21
        else:
            h.fetch_allowed = False

    h.on_fetch = change
    with pytest.raises(Refusal):
        h.fetcher.fetch(h.destination)
    assert len(h.fetch_calls) == 1


@pytest.mark.parametrize(
    "raw",
    [
        b"HTTP/1.1 302 Found\r\nLocation: https://other.example/\r\n\r\nredirect",
        b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\nhtml",
        b"HTTP/1.1 200 OK\r\nContent-Type: application/x-bittorrent\r\nContent-Encoding: gzip\r\n\r\ncompressed",
        b"HTTP/1.1 200 OK\r\nContent-Type: application/x-bittorrent\r\nContent-Length: 1\r\n\r\nlong",
        b"HTTP/1.1 200 OK\r\nContent-Type: application/x-bittorrent\r\nContent-Length: 1\r\nContent-Length: 1\r\n\r\nx",
        b"HTTP/1.1 200 OK\r\nContent-Type: application/x-bittorrent\r\n\r\n",
        b"x" * (MAX_METAINFO + MAX_HEADER + 1),
    ],
)
def test_redirect_encoding_ambiguity_and_response_budgets_are_refused(
    tmp_path: Path, raw: bytes
) -> None:
    h = Fixture(tmp_path)
    h.raw = raw
    with pytest.raises(Refusal):
        h.fetcher.fetch(h.destination)


def test_curl_failure_never_falls_back_to_host_fetch(tmp_path: Path) -> None:
    h = Fixture(tmp_path)

    def fail() -> None:
        raise Refusal("synthetic_private_io_failure")

    h.on_fetch = fail
    with pytest.raises(Refusal, match="synthetic_private_io_failure"):
        h.fetcher.fetch(h.destination)
    assert len(h.fetch_calls) == 1


def test_literal_glob_syntax_never_expands_into_other_provider_requests(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.destination = replace(
        h.destination, url="https://provider.example/file[1-3]{a,b}.torrent"
    )
    assert h.fetcher.fetch(h.destination).data == h.body
    args, data, _limit = h.fetch_calls[0]
    assert "--globoff" in args and h.destination.url.encode() in data
    assert len(h.fetch_calls) == 1
