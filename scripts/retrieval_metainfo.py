"""Fetch bounded unadmitted metainfo only through independently qualified VPN client egress."""

from __future__ import annotations

import ipaddress
import os
import re
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import local_retrieval as runtime
from retrieval_client import MAX_HEADER, MAX_METAINFO, Executor, bounded_exchange
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding
from retrieval_network import RegistrationNetworkObservation
from retrieval_view import RegistrationViewObservation


@dataclass(frozen=True, repr=False)
class MetainfoDestination:
    """Exact server-side selection and independently resolved public destination, not a grant."""

    source_id: str
    indexer_id: int
    reference: str
    expected_bytes: int
    url: str
    address: str
    valid_until_ms: int
    maximum_bytes_per_second: int

    def hostname(self, now: int) -> str:
        """Reject ambiguous URLs and non-public pins without performing DNS or any IO."""
        if (
            not isinstance(self.source_id, str)
            or not 1 <= len(self.source_id) <= 256
            or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in self.source_id)
            or type(self.indexer_id) is not int
            or not 0 < self.indexer_id <= 2**31 - 1
            or not isinstance(self.reference, str)
            or re.fullmatch(r"[0-9a-f]{40}", self.reference) is None
            or type(self.expected_bytes) is not int
            or not 0 < self.expected_bytes <= 9007199254740991
            or type(self.maximum_bytes_per_second) is not int
            or not 1 <= self.maximum_bytes_per_second <= 2147483647
            or type(now) is not int
            or type(self.valid_until_ms) is not int
            or not 0 <= now < self.valid_until_ms <= now + 60_000
            or not isinstance(self.url, str)
            or not 1 <= len(self.url) <= 4096
            or "#" in self.url
            or any(
                ord(char) < 33 or ord(char) > 126 or char in '\\"' for char in self.url
            )
        ):
            raise Refusal("metainfo_destination_invalid")
        try:
            parsed = urllib.parse.urlsplit(self.url)
            host = parsed.hostname
            address = ipaddress.IPv4Address(self.address)
            if (
                parsed.scheme != "https"
                or not isinstance(host, str)
                or not 1 <= len(host) <= 253
                or re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host) is None
                or any(
                    not label
                    or len(label) > 63
                    or label.startswith("-")
                    or label.endswith("-")
                    for label in host.split(".")
                )
                or "." not in host
                or re.fullmatch(r"[a-z]{2,63}", host.rsplit(".", 1)[-1]) is None
                or parsed.netloc not in (host, host + ":443")
                or not parsed.path.startswith("/")
                or parsed.fragment
                or not address.is_global
                or address.is_multicast
                or str(address) != self.address
            ):
                raise Refusal("metainfo_destination_invalid")
        except (ValueError, TypeError, AttributeError):
            raise Refusal("metainfo_destination_invalid") from None
        return host


@dataclass(frozen=True, repr=False)
class FetchedMetainfo:
    """Unadmitted immutable bytes; bencode/hash/layout/tracker admission remains mandatory."""

    destination: MetainfoDestination
    observed_at_ms: int
    data: bytes


def _body(raw: bytes) -> bytes:
    if type(raw) is not bytes or len(raw) > MAX_METAINFO + MAX_HEADER:
        raise Refusal("metainfo_response_budget")
    header, separator, body = raw.partition(b"\r\n\r\n")
    lines = header.split(b"\r\n")
    if (
        not separator
        or len(header) > MAX_HEADER
        or not 1 <= len(body) <= MAX_METAINFO
        or len(lines) > 128
        or re.fullmatch(rb"HTTP/1\.[01] 200(?: [\x20-\x7e]*)?", lines[0]) is None
    ):
        raise Refusal("metainfo_http_response")
    headers: dict[bytes, bytes] = {}
    for line in lines[1:]:
        if re.fullmatch(rb"[A-Za-z0-9-]+:[\t\x20-\x7e]*", line) is None:
            raise Refusal("metainfo_http_response")
        name, value = line.split(b":", 1)
        name = name.lower()
        if name in headers:
            raise Refusal("metainfo_http_response")
        headers[name] = value.strip()
    if (
        headers.get(b"content-type", b"").lower()
        not in {b"application/x-bittorrent", b"application/octet-stream"}
        or headers.get(b"content-encoding", b"identity").lower() != b"identity"
        or headers.get(b"transfer-encoding", b"chunked").lower() != b"chunked"
        or (b"content-length" in headers and b"transfer-encoding" in headers)
    ):
        raise Refusal("metainfo_http_response")
    length = headers.get(b"content-length")
    if length is not None and (
        re.fullmatch(rb"[0-9]{1,10}", length) is None or int(length) != len(body)
    ):
        raise Refusal("metainfo_http_response")
    return body


class MetainfoFetcher:
    """One fixed local fetch, bracketed by actual typed view/network measurements and policy."""

    def __init__(
        self,
        root: Path,
        client_id: str,
        observe_network: Callable[[], RegistrationNetworkObservation],
        permit: Callable[[MetainfoDestination, RegistrationNetworkObservation], bool],
        *,
        execute: Executor = bounded_exchange,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        """Require independent source/destination/native-policy and exec confinement qualification.

        Exported network comparison alone is insufficient. The permit must independently
        qualify current native policy, route/endpoint safety, trusted curl/TLS and exact source.
        """
        self._root, self._client = root.absolute(), client_id
        self._observe, self._permit, self._execute = observe_network, permit, execute
        self._now, self._clock, self._pid = now, monotonic, os.getpid()

    def _qualified(
        self, destination: MetainfoDestination
    ) -> RegistrationNetworkObservation:
        manifest = runtime.installation_manifest(self._root)
        observed = self._observe()
        if (
            not isinstance(observed, RegistrationNetworkObservation)
            or not isinstance(observed.binding, DispatchBinding)
            or not isinstance(observed.view, RegistrationViewObservation)
        ):
            raise Refusal("metainfo_network_unconfirmed")
        binding = observed.binding
        binding.validate()
        if (
            os.getpid() != self._pid
            or re.fullmatch(r"[0-9a-f]{64}", self._client) is None
            or binding.client_id != self._client
            or observed.view.binding != binding
            or (binding.installation_id, binding.storage_id)
            != (manifest["identity"], manifest["storage_uuid"])
            or self._permit(destination, observed) is not True
        ):
            raise Refusal("metainfo_fetch_unqualified")
        if runtime.installation_manifest(self._root) != manifest:
            raise Refusal("metainfo_fetch_unqualified")
        self._fresh(observed, destination)
        return observed

    def _fresh(
        self, observed: RegistrationNetworkObservation, destination: MetainfoDestination
    ) -> None:
        now = self._now()
        destination.hostname(now)
        stamps = (observed.observed_at_ms, observed.view.observed_at_ms)
        if (
            type(now) is not int
            or not 0 <= now <= 9007199254740991
            or any(
                type(stamp) is not int or not 0 <= stamp <= now or now - stamp > 5000
                for stamp in stamps
            )
            or type(observed.handshake_at_ms) is not int
            or type(observed.maximum_handshake_age_ms) is not int
            or not 0 <= observed.handshake_at_ms <= now
            or not 1 <= observed.maximum_handshake_age_ms <= 180_000
            or now - observed.handshake_at_ms > observed.maximum_handshake_age_ms
            or re.fullmatch(r"[0-9a-f]{64}", observed.profile_fingerprint) is None
        ):
            raise Refusal("metainfo_network_stale")

    def fetch(self, destination: MetainfoDestination) -> FetchedMetainfo:
        """Fetch no more than 2 MiB privately; create no registration, cache object or service."""
        try:
            if os.getpid() != self._pid:
                raise Refusal("metainfo_fetch_unqualified")
            host = destination.hostname(self._now())
            started = self._clock()
            with runtime.locked(self._root):
                before = self._qualified(destination)
                config = f'url = "{destination.url}"\nresolve = "{host}:443:{destination.address}"\n'
                args = [
                    "docker",
                    "exec",
                    "-i",
                    self._client,
                    "curl",
                    "--disable",
                    "--globoff",
                    "--silent",
                    "--show-error",
                    "--fail",
                    "--http1.1",
                    "--request",
                    "GET",
                    "--noproxy",
                    "*",
                    "--proxy",
                    "",
                    "--proto",
                    "=https",
                    "--proto-redir",
                    "=https",
                    "--interface",
                    "tun0",
                    "--max-redirs",
                    "0",
                    "--max-filesize",
                    str(MAX_METAINFO),
                    "--limit-rate",
                    str(destination.maximum_bytes_per_second),
                    "--connect-timeout",
                    "3",
                    "--max-time",
                    "8",
                    "--dump-header",
                    "-",
                    "--config",
                    "-",
                ]
                self._fresh(before, destination)
                raw = self._execute(
                    args, config.encode("ascii"), MAX_METAINFO + MAX_HEADER
                )
                data = _body(raw)
                after = self._qualified(destination)
                if (
                    before.binding != after.binding
                    or before.profile_fingerprint != after.profile_fingerprint
                    or replace(before.view, observed_at_ms=0)
                    != replace(after.view, observed_at_ms=0)
                    or self._clock() - started > 20
                ):
                    raise Refusal("metainfo_network_changed")
                self._fresh(after, destination)
                return FetchedMetainfo(destination, after.observed_at_ms, data)
        except (OSError, ValueError, UnicodeError, TypeError, KeyError):
            raise Refusal("metainfo_fetch_unconfirmed") from None
