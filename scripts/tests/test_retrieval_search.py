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
from pathlib import Path

import pytest
from retrieval_config import Refusal
from retrieval_native_socket import (
    REQUEST_DOMAIN,
    RESPONSE_DOMAIN,
    NativeSocketCredential,
)
from retrieval_search import (
    LOCATOR_CAPACITY,
    LOCATOR_TTL_MS,
    RATE_LIMIT,
    LocatorTable,
    NativeSearchServer,
    NativeSearchService,
    ProwlarrKey,
    download_route,
)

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
        assert value["requestId"] == request and value["version"] == 7
        return value


def only_release(value: dict[str, object]) -> dict[str, object]:
    releases = value["releases"]
    assert isinstance(releases, list) and len(releases) == 1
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
    assert (
        "title" not in item
        and "downloadUrl" not in item
        and API_KEY not in json.dumps(value)
    )
    assert item["infoHash"] == "A" * 40 and item["categories"] == [{"id": 2000}]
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
    with pytest.raises(Refusal, match="search_request_invalid"):
        h.service.exchange(raw := h.request("search", arguments), mac(raw))
    assert h.paths == []


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5, 6, 8])
def test_other_protocol_versions_are_refused_on_search_sock(version: int) -> None:
    h = Harness()
    with pytest.raises(Refusal, match="search_request_invalid"):
        h.service.exchange(raw := h.request("list_indexers", version=version), mac(raw))


def test_wrong_mac_stale_and_non_canonical_frames_are_refused() -> None:
    h = Harness()
    raw = h.request("list_indexers")
    with pytest.raises(Refusal, match="search_request_unavailable"):
        h.service.exchange(raw, bytes(32))
    spaced = raw.replace(b",", b", ", 1)
    with pytest.raises(Refusal, match="search_request_invalid"):
        h.service.exchange(spaced, mac(spaced))
    h.now += 5000
    with pytest.raises(Refusal, match="search_request_stale"):
        h.service.exchange(raw, mac(raw))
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
    assert "Living" not in text and "download" not in text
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
    with (
        tempfile.TemporaryDirectory(prefix="pctv-search-") as directory,
        pytest.raises(Refusal, match="search_socket_path_invalid"),
    ):
        NativeSearchServer(Path(directory) / name, Harness().service)


def test_server_never_replaces_an_existing_path() -> None:
    with tempfile.TemporaryDirectory(prefix="pctv-search-") as directory:
        path = Path(directory) / "search.sock"
        path.write_bytes(b"")
        with pytest.raises(Refusal, match="search_socket_path_invalid"):
            NativeSearchServer(path, Harness().service)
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
