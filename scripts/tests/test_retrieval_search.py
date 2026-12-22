"""Exercise the v7 Prowlarr search relay with a doubled gateway and synthetic answers only."""

from __future__ import annotations

import base64
import hmac
import json
import socket
import struct
import tempfile
import threading
import uuid
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from retrieval_client import MAX_HEADER, MAX_METAINFO
from retrieval_config import Refusal
from retrieval_native_socket import (
    REQUEST_DOMAIN,
    RESPONSE_DOMAIN,
    NativeSocketCredential,
    _encode,
)
from retrieval_network import RegistrationNetworkObservation
from retrieval_search import (
    LOCATOR_CAPACITY,
    LOCATOR_TTL_MS,
    RATE_LIMIT,
    LocatorTable,
    NativeSearchServer,
    NativeSearchService,
    ProwlarrGateway,
    ProwlarrKey,
    download_route,
)
from test_retrieval_launch import Fixture as LaunchFixture

KEY = bytes(range(32))
API_KEY = "X" * 32  # Synthetic, never a real Prowlarr key.
NOW = 1_800_000_000_000
LINK = (
    "http://127.0.0.1:9696/7/download?apikey="
    + API_KEY
    + "&link=abc_DEF-1&file=Night+of+the+Living+Dead"
)


def release(**override: object) -> dict[str, object]:
    row: dict[str, object] = {
        "guid": "https://archive.org/details/night_of_the_living_dead",
        "indexerId": 7,
        "protocol": "torrent",
        "infoHash": "A" * 40,
        "infoUrl": "https://archive.org/details/night_of_the_living_dead",
        "size": 1_000_000,
        "seeders": 4,
        "imdbId": 63350,
        "tmdbId": 10331,
        "categories": [{"id": 2000}],
        "downloadUrl": LINK,
        "title": "ignored by the projection",
    }
    row.update(override)
    return row


class Harness:
    def __init__(self) -> None:
        self.now = NOW
        self.paths: list[str] = []
        self.answers: dict[str, bytes] = {
            "/api/v1/indexer": json.dumps(
                [{"id": 7, "enable": True, "protocol": "torrent", "name": "x"}]
            ).encode(),
            "/api/v1/indexerstatus": json.dumps(
                [{"indexerId": 7, "disabledTill": None}]
            ).encode(),
            "search": json.dumps([release()]).encode(),
            "download": b"d8:announce0:e",
        }
        self.block: threading.Event | None = None
        self.entered = threading.Event()
        self.service = NativeSearchService(
            NativeSocketCredential("retrieval-search-test", KEY, NOW + 3_600_000),
            ProwlarrKey("prowlarr-acquisition", API_KEY, NOW + 86_400_000),
            self.gateway,
            now=lambda: self.now,
        )

    def gateway(self, path: str) -> bytes:
        self.paths.append(path)
        self.entered.set()
        if self.block is not None:
            self.block.wait(3)
        if path.startswith("/api/v1/search?"):
            return self.answers["search"]
        if "/download?" in path:
            return self.answers["download"]
        return self.answers[path]

    def request(
        self,
        operation: str,
        arguments: dict[str, object] | None = None,
        *,
        version: int = 7,
    ) -> bytes:
        value = {
            "issuedAtMs": self.now,
            "operation": operation,
            "requestId": str(uuid.uuid4()),
            "validUntilMs": self.now + 5000,
            "version": version,
            **(arguments or {}),
        }
        return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()

    def call(self, raw: bytes) -> dict[str, object]:
        frame = self.service.exchange(raw, mac(raw))
        size = struct.unpack("!I", frame[:4])[0]
        body, signature = frame[4 : 4 + size], frame[4 + size :]
        request = json.loads(raw)["requestId"]
        assert hmac.compare_digest(
            signature,
            hmac.digest(
                KEY, RESPONSE_DOMAIN + request.encode() + b"\n" + body, "sha256"
            ),
        )
        value: dict[str, object] = json.loads(body)
        assert value["requestId"] == request
        assert value["version"] == 7
        return value


def only_release(value: dict[str, object]) -> dict[str, object]:
    releases = value["releases"]
    assert isinstance(releases, list)
    assert len(releases) == 1
    item = releases[0]
    assert isinstance(item, dict)
    return item


def mac(raw: bytes) -> bytes:
    return hmac.digest(KEY, REQUEST_DOMAIN + raw, "sha256")


SEARCH = {
    "categories": [2000],
    "indexerId": 7,
    "kind": "movie",
    "query": "Night of the Living Dead",
    "tmdbId": 10331,
}


def test_list_indexers_projects_fixed_routes_only() -> None:
    h = Harness()
    value = h.call(h.request("list_indexers"))
    assert value["kind"] == "indexers"
    assert value["indexers"] == [{"id": 7, "enable": True, "protocol": "torrent"}]
    assert value["statuses"] == [{"indexerId": 7, "disabledTill": None}]
    assert h.paths == ["/api/v1/indexer", "/api/v1/indexerstatus"]


def test_search_builds_the_url_and_returns_a_closed_projection_with_a_locator() -> None:
    h = Harness()
    value = h.call(h.request("search", SEARCH))
    assert h.paths == [
        "/api/v1/search?type=search&query=Night+of+the+Living+Dead&categories=2000&indexerIds=7&limit=100"
    ]
    item = only_release(value)
    assert "title" not in item
    assert "downloadUrl" not in item
    assert API_KEY not in json.dumps(value)
    assert item["infoHash"] == "A" * 40
    assert item["categories"] == [{"id": 2000}]
    locator = item["locator"]
    data = h.call(h.request("read_metainfo", {"locator": locator}))
    assert data["kind"] == "metainfo"
    assert base64.b64decode(str(data["data"])) == b"d8:announce0:e"
    assert h.paths[-1] == "/7/download?link=abc_DEF-1&file=Night+of+the+Living+Dead"


@pytest.mark.parametrize(
    "url",
    [
        None,
        "https://127.0.0.1:9696/7/download?link=a&file=b",
        "http://evil.example:9696/7/download?link=a&file=b",
        "http://127.0.0.1/7/download?link=a&file=b",
        "http://u:p@127.0.0.1:9696/7/download?link=a&file=b",
        "http://127.0.0.1:9696/8/download?link=a&file=b",
        "http://127.0.0.1:9696/7/other?link=a&file=b",
        "http://127.0.0.1:9696/7/download?link=a&file=b#frag",
        "http://127.0.0.1:9696/7/download?link=a&file=b&x=1",
        "http://127.0.0.1:9696/7/download?link=a&link=a&file=b",
        "http://127.0.0.1:9696/7/download?link=a%2F&file=b",
        "http://127.0.0.1:9696/7/download?link=a&file=",
        "http://127.0.0.1:9696/7/download?link=a&file=b%0A",
        "http://127.0.0.1:9696/7/download?apikey=other&link=a&file=b",
        "http://127.0.0.1:9696/7/download?link=a&file=" + "f" * 1025,
    ],
)
def test_foreign_or_ambiguous_download_links_never_get_a_locator(url: object) -> None:
    assert download_route(url, 7, API_KEY) is None
    h = Harness()
    h.answers["search"] = json.dumps([release(downloadUrl=url)]).encode()
    item = only_release(h.call(h.request("search", SEARCH)))
    assert "locator" not in item


def test_api_prefixed_route_is_canonicalised() -> None:
    url = "http://127.0.0.1:9696/api/v1/indexer/7/download?link=a&file=b"
    assert download_route(url, 7, API_KEY) == "/7/download?link=a&file=b"


@pytest.mark.parametrize(
    "arguments",
    [
        {**SEARCH, "kind": "tv"},
        {**SEARCH, "categories": [5000]},
        {**SEARCH, "categories": [2000, 2010]},
        {**SEARCH, "query": "x" * 201},
        {**SEARCH, "query": ""},
        {**SEARCH, "query": " padded"},
        {**SEARCH, "query": "a\nb"},
        {**SEARCH, "indexerId": 0},
        {**SEARCH, "indexerId": True},
        {**SEARCH, "tmdbId": "10331"},
        {**SEARCH, "url": "http://127.0.0.1:9696/api/v1/system"},
    ],
)
def test_out_of_contract_search_is_refused_before_any_io(
    arguments: dict[str, object],
) -> None:
    h = Harness()
    raw = h.request("search", arguments)
    signature = mac(raw)
    with pytest.raises(Refusal, match="search_request_invalid"):
        h.service.exchange(raw, signature)
    assert h.paths == []


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5, 6, 8])
def test_other_protocol_versions_are_refused_on_search_sock(version: int) -> None:
    h = Harness()
    raw = h.request("list_indexers", version=version)
    signature = mac(raw)
    with pytest.raises(Refusal, match="search_request_invalid"):
        h.service.exchange(raw, signature)


def test_wrong_mac_stale_and_non_canonical_frames_are_refused() -> None:
    h = Harness()
    raw = h.request("list_indexers")
    with pytest.raises(Refusal, match="search_request_unavailable"):
        h.service.exchange(raw, bytes(32))
    spaced = raw.replace(b",", b", ", 1)
    signature = mac(spaced)
    with pytest.raises(Refusal, match="search_request_invalid"):
        h.service.exchange(spaced, signature)
    h.now += 5000
    signature = mac(raw)
    with pytest.raises(Refusal, match="search_request_stale"):
        h.service.exchange(raw, signature)
    assert h.paths == []


def test_unknown_and_expired_locators_answer_locator_unknown() -> None:
    h = Harness()
    item = only_release(h.call(h.request("search", SEARCH)))
    assert (
        h.call(h.request("read_metainfo", {"locator": "0" * 32}))["kind"]
        == "locator_unknown"
    )
    h.now += LOCATOR_TTL_MS
    assert (
        h.call(h.request("read_metainfo", {"locator": item["locator"]}))["kind"]
        == "locator_unknown"
    )


def test_locator_table_is_bounded_and_evicts_oldest() -> None:
    clock = [NOW]
    table = LocatorTable(lambda: clock[0])
    first = table.issue("/7/download?link=a&file=b")
    for _ in range(LOCATOR_CAPACITY):
        table.issue("/7/download?link=a&file=b")
    with pytest.raises(Refusal, match="locator_unknown"):
        table.resolve(first)
    with pytest.raises(Refusal, match="search_request_invalid"):
        table.resolve("../etc")


def test_rate_limit_budgets_a_complete_sixteen_indexer_discovery() -> None:
    # One inventory, then status, search and status for each of the 16 indexers.
    h = Harness()
    for _ in range(1 + 3 * 16):
        assert h.call(h.request("list_indexers"))["kind"] == "indexers"


def test_rate_limit_per_credential_then_recovers() -> None:
    h = Harness()
    for _ in range(RATE_LIMIT):
        assert h.call(h.request("list_indexers"))["kind"] == "indexers"
    calls = len(h.paths)
    assert h.call(h.request("list_indexers"))["kind"] == "unavailable"
    assert len(h.paths) == calls
    h.now += 60_000
    h.service._credential = NativeSocketCredential(
        "retrieval-search-test", KEY, h.now + 60_000
    )
    assert h.call(h.request("list_indexers"))["kind"] == "indexers"


def test_expired_prowlarr_key_refuses_every_operation() -> None:
    h = Harness()
    h.service._key = ProwlarrKey("prowlarr-acquisition", API_KEY, NOW)
    assert h.call(h.request("list_indexers"))["kind"] == "unavailable"
    assert h.paths == []
    assert API_KEY not in repr(h.service._key)


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"{}",
        json.dumps([release(indexerId=8)]).encode(),
        json.dumps([release(size=0)]).encode(),
        json.dumps([release(categories="2000")]).encode(),
        json.dumps([release()] * 101).encode(),
    ],
)
def test_hostile_search_answers_are_unavailable(body: bytes) -> None:
    h = Harness()
    h.answers["search"] = body
    assert h.call(h.request("search", SEARCH))["kind"] == "unavailable"


def test_gateway_failure_is_unavailable_and_logs_no_query(
    caplog: pytest.LogCaptureFixture,
) -> None:
    h = Harness()

    def fail(path: str) -> bytes:
        raise Refusal("metainfo_network_changed")

    h.service._gateway = fail
    caplog.set_level("INFO", logger="retrieval")
    assert h.call(h.request("search", SEARCH))["kind"] == "unavailable"
    text = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "Living" not in text
    assert "download" not in text
    assert any(getattr(r, "result", None) == "unavailable" for r in caplog.records)


def test_oversized_metainfo_is_unavailable() -> None:
    h = Harness()
    item = only_release(h.call(h.request("search", SEARCH)))
    h.answers["download"] = b"x" * (2 * 1024 * 1024 + 1)
    assert (
        h.call(h.request("read_metainfo", {"locator": item["locator"]}))["kind"]
        == "unavailable"
    )


def _exchange(path: Path, raw: bytes) -> bytes:
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(3)
        client.connect(str(path))
        client.sendall(struct.pack("!I", len(raw)) + raw + mac(raw))
        client.shutdown(socket.SHUT_WR)
        parts = bytearray()
        while part := client.recv(65536):
            parts.extend(part)
    return bytes(parts)


def test_server_answers_over_private_search_sock_and_removes_it() -> None:
    h = Harness()
    with tempfile.TemporaryDirectory(prefix="pctv-search-") as directory:
        path = Path(directory) / "search.sock"
        endpoint = NativeSearchServer(path, h.service)
        thread = threading.Thread(target=endpoint.serve_forever)
        thread.start()
        try:
            assert path.stat().st_mode & 0o777 == 0o600
            frame = _exchange(path, h.request("list_indexers"))
            assert b'"kind":"indexers"' in frame
        finally:
            endpoint.shutdown()
            thread.join(3)
            assert not thread.is_alive()
            endpoint.server_close()
        assert not path.exists()


@pytest.mark.parametrize("name", ["control.sock", "other.sock"])
def test_server_refuses_any_other_socket_name(name: str) -> None:
    with tempfile.TemporaryDirectory(prefix="pctv-search-") as directory:
        path = Path(directory) / name
        service = Harness().service
        with pytest.raises(Refusal, match="search_socket_path_invalid"):
            NativeSearchServer(path, service)


def test_server_never_replaces_an_existing_path() -> None:
    with tempfile.TemporaryDirectory(prefix="pctv-search-") as directory:
        path = Path(directory) / "search.sock"
        path.write_bytes(b"")
        service = Harness().service
        with pytest.raises(Refusal, match="search_socket_path_invalid"):
            NativeSearchServer(path, service)
        assert path.exists()


def test_close_requires_drain() -> None:
    with tempfile.TemporaryDirectory(prefix="pctv-search-") as directory:
        endpoint = NativeSearchServer(
            Path(directory) / "search.sock", Harness().service
        )
        endpoint._lifecycle.acquire()
        with pytest.raises(Refusal, match="search_socket_drain_required"):
            endpoint.server_close()
        endpoint._lifecycle.release()
        endpoint.server_close()


class GatewayFixture(LaunchFixture):
    """Real lifecycle and network validation; only the guard exec is doubled."""

    def __init__(self, base: Path) -> None:
        super().__init__(base)
        self.launch()
        self.allowed = True
        self.on_fetch: Callable[[], None] = lambda: None
        self.raw = b"HTTP/1.1 200 OK\r\nContent-Type: application/json; charset=utf-8\r\n\r\n[]"
        self.fetches: list[tuple[list[str], bytes, int]] = []
        self.key = ProwlarrKey("prowlarr-acquisition", API_KEY, self.now + 86_400_000)
        self.gateway = ProwlarrGateway(
            self.root,
            self.client,
            9696,
            self.key,
            lambda: self.observe_network(self.anchor),
            self.permit_search,
            execute=self.exchange_search,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )

    def permit_search(self, observed: RegistrationNetworkObservation) -> bool:
        assert observed.binding == self.view.binding
        return self.allowed

    def exchange_search(self, args: list[str], data: bytes, limit: int) -> bytes:
        self.fetches.append((args, data, limit))
        self.on_fetch()
        return self.raw


def test_gateway_runs_the_fixed_guard_with_the_key_on_stdin_only(
    tmp_path: Path,
) -> None:
    h = GatewayFixture(tmp_path)
    assert h.gateway("/api/v1/indexer") == b"[]"
    ((args, data, limit),) = h.fetches
    assert args == [
        "docker",
        "exec",
        "-i",
        h.client,
        "/usr/local/bin/client-prowlarr-guard",
    ]
    assert API_KEY not in repr(args)
    assert data == (
        b'url = "http://127.0.0.1:9696/api/v1/indexer"\n'
        b'header = "X-Api-Key: ' + API_KEY.encode() + b'"\n'
    )
    assert limit == MAX_METAINFO + MAX_HEADER
    assert h.count("start") == 1  # The fixture launch only.


def test_gateway_reads_a_torrent_body_on_the_download_route(tmp_path: Path) -> None:
    h = GatewayFixture(tmp_path)
    h.raw = b"HTTP/1.1 200 OK\r\nContent-Type: application/x-bittorrent\r\n\r\nd1:ae"
    assert h.gateway("/7/download?link=abc&file=Night+of+the+Living+Dead") == b"d1:ae"


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/system/status",
        "/api/v1/indexer/7",
        "/api/v1/search?q=a b",
        '/api/v1/search?q="x"',
        "/0/download?link=a&file=b",
        "/7/download?file=b&link=a",
        "http://evil.example/api/v1/indexer",
        "//evil.example/api/v1/indexer",
        "/api/v1/indexer\n",
    ],
)
def test_gateway_refuses_any_other_route_before_io(tmp_path: Path, path: str) -> None:
    h = GatewayFixture(tmp_path)
    with pytest.raises(Refusal, match="search_route_refused"):
        h.gateway(path)
    assert h.fetches == []


def test_gateway_needs_the_independent_permit(tmp_path: Path) -> None:
    h = GatewayFixture(tmp_path)
    h.allowed = False
    with pytest.raises(Refusal, match="search_fetch_unqualified"):
        h.gateway("/api/v1/indexer")
    assert h.fetches == []


def test_gateway_refuses_an_expired_key_before_io(tmp_path: Path) -> None:
    h = GatewayFixture(tmp_path)
    h.now = h.key.expires_at_ms
    with pytest.raises(Refusal):
        h.gateway("/api/v1/indexer")
    assert h.fetches == []


@pytest.mark.parametrize(
    "kind", ["expired", "process", "profile", "timeout", "policy-loss"]
)
def test_gateway_discards_the_answer_when_the_namespace_changed(
    tmp_path: Path, kind: str
) -> None:
    h = GatewayFixture(tmp_path)

    def change() -> None:
        if kind == "expired":
            h.now = h.key.expires_at_ms
        elif kind == "process":
            h.view.client_state["Pid"] = 102
        elif kind == "profile":
            h.net.profile = replace(h.net.profile, maximum_handshake_age_ms=31_000)
        elif kind == "timeout":
            h.elapsed += 25
        else:
            h.allowed = False

    h.on_fetch = change
    with pytest.raises(Refusal):
        h.gateway("/api/v1/indexer")
    assert len(h.fetches) == 1


@pytest.mark.parametrize(
    "raw",
    [
        b"HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:9696/x\r\n\r\nr",
        b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n<html>",
        b"HTTP/1.1 200 OK\r\nContent-Type: application/x-bittorrent\r\n\r\n[]",
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Encoding: gzip\r\n\r\nz",
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n",
    ],
)
def test_gateway_refuses_ambiguous_answers(tmp_path: Path, raw: bytes) -> None:
    h = GatewayFixture(tmp_path)
    h.raw = raw
    with pytest.raises(Refusal):
        h.gateway("/api/v1/indexer")


def test_guard_failure_never_falls_back(tmp_path: Path) -> None:
    h = GatewayFixture(tmp_path)

    def fail() -> None:
        raise Refusal("client_io_unconfirmed")

    h.on_fetch = fail
    with pytest.raises(Refusal, match="client_io_unconfirmed"):
        h.gateway("/api/v1/indexer")
    assert len(h.fetches) == 1


def test_service_over_the_real_gateway_reports_unavailable_on_a_changed_namespace(
    tmp_path: Path,
) -> None:
    h = GatewayFixture(tmp_path)
    service = NativeSearchService(
        NativeSocketCredential("retrieval-search-test", KEY, h.now + 3_600_000),
        h.key,
        h.gateway,
        now=lambda: h.now,
    )

    def change() -> None:
        h.view.client_state["Pid"] = 102

    h.on_fetch = change
    raw = json.dumps(
        {
            "issuedAtMs": h.now,
            "operation": "list_indexers",
            "requestId": str(uuid.uuid4()),
            "validUntilMs": h.now + 5000,
            "version": 7,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    frame = service.exchange(raw, mac(raw))
    assert b'"kind":"unavailable"' in frame


# Shared contract frames (ADR-0049 condition 5): the Vitest suite replays the same file.
CONTRACT = json.loads(
    (Path(__file__).parent / "fixtures" / "native-search-v7.json").read_text("utf-8")
)
CONTRACT_KEY = bytes.fromhex(CONTRACT["keyHex"])
CONTRACT_LOCATOR = "0123456789abcdef0123456789abcdef"
CONTRACT_REQUESTS = {item["operation"]: item for item in CONTRACT["requests"]}
CONTRACT_RESPONSES = {item["name"]: item for item in CONTRACT["responses"]}


def contract_service(
    gateway: Callable[[str], bytes], monkeypatch: pytest.MonkeyPatch
) -> NativeSearchService:
    monkeypatch.setattr(
        "retrieval_search.secrets.token_hex", lambda _n: CONTRACT_LOCATOR
    )
    return NativeSearchService(
        NativeSocketCredential(
            CONTRACT["credentialName"], CONTRACT_KEY, CONTRACT["credentialExpiresAtMs"]
        ),
        ProwlarrKey("prowlarr-acquisition", API_KEY, CONTRACT["nowMs"] + 86_400_000),
        gateway,
        now=lambda: CONTRACT["nowMs"],
    )


def contract_exchange(service: NativeSearchService, operation: str) -> bytes:
    item = CONTRACT_REQUESTS[operation]
    return service.exchange(item["body"].encode(), bytes.fromhex(item["macHex"]))


def contract_frame(name: str) -> bytes:
    item = CONTRACT_RESPONSES[name]
    body: bytes = item["body"].encode()
    return struct.pack("!I", len(body)) + body + bytes.fromhex(item["macHex"])


def contract_gateway(path: str) -> bytes:
    if path == "/api/v1/indexer":
        return json.dumps(
            [
                {"id": 7, "enable": True, "protocol": "torrent", "name": "ignored"},
                {"id": 8, "enable": False, "protocol": "usenet"},
            ]
        ).encode()
    if path == "/api/v1/indexerstatus":
        return json.dumps(
            [
                {"indexerId": 7, "disabledTill": None},
                {"indexerId": 8, "disabledTill": "2026-11-27T12:05:00Z"},
            ]
        ).encode()
    if path.startswith("/api/v1/search?"):
        return json.dumps(
            [release(guid=release_guid(), infoUrl=release_guid())]
        ).encode()
    return b"d8:announce0:e"


def release_guid() -> str:
    return "https://archive.org/details/caf\u00e9_film"


@pytest.mark.parametrize("operation", sorted(CONTRACT_REQUESTS))
def test_contract_requests_are_canonical_signed_and_accepted(
    operation: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = CONTRACT_REQUESTS[operation]
    body, signature = item["body"].encode(), bytes.fromhex(item["macHex"])
    assert _encode(item["request"]) == body
    assert signature == hmac.digest(CONTRACT_KEY, REQUEST_DOMAIN + body, "sha256")
    service = contract_service(contract_gateway, monkeypatch)
    assert service._request(body, signature) == item["request"]


@pytest.mark.parametrize("operation", sorted(CONTRACT_REQUESTS))
def test_contract_request_with_a_flipped_mac_bit_is_refused(
    operation: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = CONTRACT_REQUESTS[operation]
    bad = bytearray.fromhex(item["macHex"])
    bad[0] ^= 1
    service = contract_service(contract_gateway, monkeypatch)
    body = item["body"].encode()
    unsigned = bytes(bad)
    with pytest.raises(Refusal, match="search_request_unavailable"):
        service._request(body, unsigned)


@pytest.mark.parametrize("name", sorted(CONTRACT_RESPONSES))
def test_contract_responses_match_the_python_encoder_and_mac(name: str) -> None:
    item = CONTRACT_RESPONSES[name]
    body = item["body"].encode()
    decoded = json.loads(body)
    assert decoded["requestId"] == item["requestId"]
    assert decoded["version"] == 7
    assert _encode(decoded) == body
    expected = hmac.digest(
        CONTRACT_KEY,
        RESPONSE_DOMAIN + item["requestId"].encode() + b"\n" + body,
        "sha256",
    )
    assert bytes.fromhex(item["macHex"]) == expected


def test_contract_covers_each_operation_and_response_kind() -> None:
    assert set(CONTRACT_REQUESTS) == {"list_indexers", "search", "read_metainfo"}
    assert {json.loads(item["body"])["kind"] for item in CONTRACT["responses"]} == {
        "indexers",
        "releases",
        "metainfo",
        "unavailable",
        "locator_unknown",
    }


@pytest.mark.parametrize(
    ("operation", "name"),
    [
        ("list_indexers", "indexers"),
        ("search", "releases_with_locator"),
    ],
)
def test_service_emits_the_exact_contract_frame(
    operation: str, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = contract_service(contract_gateway, monkeypatch)
    assert contract_exchange(service, operation) == contract_frame(name)


def test_service_emits_a_release_without_a_locator_when_the_route_is_not_issuable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def gateway(path: str) -> bytes:
        row = release(
            guid=release_guid(), infoUrl=release_guid(), infoHash=None, downloadUrl=None
        )
        return json.dumps([row]).encode()

    service = contract_service(gateway, monkeypatch)
    assert contract_exchange(service, "search") == contract_frame(
        "releases_without_locator"
    )


def test_service_relays_the_torrent_body_for_an_issued_locator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = contract_service(contract_gateway, monkeypatch)
    contract_exchange(service, "search")
    assert contract_exchange(service, "read_metainfo") == contract_frame("metainfo")


def test_service_answers_locator_unknown_for_a_locator_it_never_issued(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = contract_service(contract_gateway, monkeypatch)
    assert contract_exchange(service, "read_metainfo") == contract_frame(
        "locator_unknown"
    )


def test_service_answers_unavailable_when_the_gateway_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def gateway(path: str) -> bytes:
        calls.append(path)
        if "/download?" in path:
            raise OSError("synthetic tunnel loss")
        return contract_gateway(path)

    service = contract_service(gateway, monkeypatch)
    contract_exchange(service, "search")
    assert contract_exchange(service, "read_metainfo") == contract_frame("unavailable")
    assert calls[-1].startswith("/7/download?")


@pytest.mark.parametrize("hash_value", ["", " ", "z" * 40, "a" * 39, 123, None])
def test_search_projects_a_missing_or_malformed_info_hash_to_null(
    hash_value: object,
) -> None:
    h = Harness()
    h.answers["search"] = json.dumps([release(infoHash=hash_value)]).encode()
    assert only_release(h.call(h.request("search", SEARCH)))["infoHash"] is None
