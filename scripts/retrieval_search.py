"""Prowlarr search relay on its own native socket (ADR-0049); callers never choose a URL."""

from __future__ import annotations

import base64
import hmac
import logging
import os
import re
import secrets
import socket
import socketserver
import stat
import struct
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

import local_retrieval as runtime
from retrieval_client import MAX_HEADER, MAX_METAINFO, Executor, bounded_exchange
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding
from retrieval_metainfo import TORRENT_TYPES, _body
from retrieval_native_socket import (
    REQUEST_DOMAIN,
    RESPONSE_DOMAIN,
    NativeSocketCredential,
    _encode,
    _receive,
)
from retrieval_network import RegistrationNetworkObservation
from retrieval_registration import _record, _uuid
from retrieval_view import RegistrationViewObservation, _json

VERSION = 7
MAX_REQUEST = 16 * 1024
MAX_RESPONSE = 4 * 1024 * 1024
MAX_INDEXERS = 16
MAX_RELEASES = 100
LOCATOR_CAPACITY = 1024
LOCATOR_TTL_MS = 15 * 60_000
RATE_WINDOW_MS = 60_000
# One complete discovery fits: an inventory, then status, search and status per indexer.
RATE_LIMIT = 1 + 3 * MAX_INDEXERS
SAFE_INTEGER = 9007199254740991
INDEXER_MAX = 2_147_483_647
REQUEST_KEYS = {"issuedAtMs", "operation", "requestId", "validUntilMs", "version"}
ARGUMENTS = {
    "list_indexers": set(),
    "search": {"categories", "indexerId", "kind", "query", "tmdbId"},
    "read_metainfo": {"locator"},
}

# Engine-owned Prowlarr exchange: a fixed relative path and query in, the raw answer body out.
Gateway = Callable[[str], bytes]


def _integer(value: object, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise Refusal("search_answer_invalid")
    return value


def _rows(body: bytes, limit: int) -> list[dict[str, object]]:
    try:
        rows = _json(body.decode("utf-8", errors="strict"))
    except (Refusal, UnicodeError) as error:
        raise Refusal("search_answer_invalid") from error
    if not isinstance(rows, list) or len(rows) > limit:
        raise Refusal("search_answer_invalid")
    return [_record(row) for row in rows]


def download_route(value: object, indexer_id: int, api_key: str) -> str | None:
    """Canonical download route on Prowlarr's own origin, or None; never a caller string."""
    if not isinstance(value, str) or len(value) > 12_288:
        return None
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return None
    if (
        parts.scheme != "http"
        or parts.hostname != "127.0.0.1"
        or port is None
        or parts.username is not None
        or parts.password is not None
        or parts.fragment
        or parts.path
        not in (f"/{indexer_id}/download", f"/api/v1/indexer/{indexer_id}/download")
    ):
        return None
    try:
        pairs = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return None
    keys = [key for key, _ in pairs]
    if (
        sorted(keys) not in (["file", "link"], ["apikey", "file", "link"])
        or dict(pairs).get("apikey", api_key) != api_key
    ):
        return None
    link, file = dict(pairs)["link"], dict(pairs)["file"]
    if (
        re.fullmatch(r"[A-Za-z0-9_-]{1,8192}", link) is None
        or not file
        or len(file.encode("utf-8")) > 1024
        or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in file)
    ):
        return None
    return f"/{indexer_id}/download?" + urlencode({"link": link, "file": file})


class LocatorTable:
    """Bounded in-memory map of random ids to download routes; lost on restart by design."""

    def __init__(self, now: Callable[[], int]) -> None:
        self._now, self._entries = now, OrderedDict[str, tuple[str, int]]()

    def issue(self, route: str) -> str:
        now = self._now()
        while self._entries and (
            len(self._entries) >= LOCATOR_CAPACITY
            or next(iter(self._entries.values()))[1] <= now
        ):
            self._entries.popitem(last=False)
        locator = secrets.token_hex(16)
        self._entries[locator] = (route, now + LOCATOR_TTL_MS)
        return locator

    def resolve(self, locator: object) -> str:
        if (
            not isinstance(locator, str)
            or re.fullmatch(r"[0-9a-f]{32}", locator) is None
        ):
            raise Refusal("search_request_invalid")
        entry = self._entries.get(locator)
        if entry is None or entry[1] <= self._now():
            raise Refusal("locator_unknown")
        return entry[0]


class RateLimiter:
    """Fixed window per credential name."""

    def __init__(self, now: Callable[[], int], limit: int = RATE_LIMIT) -> None:
        self._now, self._limit = now, limit
        self._window: dict[str, tuple[int, int]] = {}

    def admit(self, name: str) -> None:
        now = self._now()
        start, count = self._window.get(name, (now, 0))
        if now - start >= RATE_WINDOW_MS:
            start, count = now, 0
        if count >= self._limit:
            raise Refusal("search_rate_limited")
        self._window[name] = (start, count + 1)


class ProwlarrKey:
    """Engine-held Prowlarr API key with its name and expiry (90 days at most)."""

    def __init__(self, name: str, value: str, expires_at_ms: int) -> None:
        self.name, self._value, self.expires_at_ms = name, value, expires_at_ms

    def __repr__(self) -> str:
        return f"ProwlarrKey({self.name!r})"

    def value(self, now: int) -> str:
        if (
            re.fullmatch(r"[a-z][a-z0-9-]{0,63}", self.name) is None
            or re.fullmatch(r"[A-Za-z0-9]{16,128}", self._value) is None
            or type(self.expires_at_ms) is not int
            or not 0 <= now < self.expires_at_ms <= now + 90 * 86_400_000
        ):
            raise Refusal("search_key_unavailable")
        return self._value


class NativeSearchService:
    """Closed v7 operations over an injected guarded gateway; one validator, Python side."""

    def __init__(
        self,
        credential: NativeSocketCredential,
        key: ProwlarrKey,
        gateway: Gateway,
        *,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
    ) -> None:
        self._credential, self._key, self._gateway, self._now = (
            credential,
            key,
            gateway,
            now,
        )
        self._locators, self._rate = LocatorTable(now), RateLimiter(now)
        self._log = logging.getLogger("retrieval")

    def _request(self, raw: bytes, mac: bytes) -> dict[str, object]:
        self._credential.validate(self._now())
        if (
            not 1 <= len(raw) <= MAX_REQUEST
            or len(mac) != 32
            or not hmac.compare_digest(
                mac, hmac.digest(self._credential.key, REQUEST_DOMAIN + raw, "sha256")
            )
        ):
            raise Refusal("search_request_unavailable")
        value = _record(_json(raw.decode("utf-8", errors="strict")))
        operation = value.get("operation")
        if (
            value.get("version") != VERSION
            or type(value.get("version")) is not int
            or not isinstance(operation, str)
            or operation not in ARGUMENTS
            or set(value) != REQUEST_KEYS | ARGUMENTS[operation]
            or _encode(value) != raw
        ):
            raise Refusal("search_request_invalid")
        _uuid(value["requestId"])
        issued, expiry, now = value["issuedAtMs"], value["validUntilMs"], self._now()
        if (
            type(issued) is not int
            or type(expiry) is not int
            or not 0 <= issued <= now < expiry <= issued + 5000
            or expiry > SAFE_INTEGER
        ):
            raise Refusal("search_request_stale")
        if operation == "search":
            query = value["query"]
            if (
                type(value["indexerId"]) is not int
                or not 1 <= value["indexerId"] <= INDEXER_MAX
                or type(value["tmdbId"]) is not int
                or not 1 <= value["tmdbId"] <= INDEXER_MAX
                or value["kind"] != "movie"
                or value["categories"] != [2000]
                or not isinstance(query, str)
                or not 1 <= len(query) <= 200
                or query != query.strip()
                or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in query)
            ):
                raise Refusal("search_request_invalid")
        return value

    def _indexers(self) -> dict[str, object]:
        indexers = [
            {
                "id": _integer(row.get("id"), 1, INDEXER_MAX),
                "enable": row.get("enable") is True,
                "protocol": row.get("protocol")
                if row.get("protocol") == "torrent"
                else "other",
            }
            for row in _rows(self._gateway("/api/v1/indexer"), 1000)
        ]
        statuses = []
        for row in _rows(self._gateway("/api/v1/indexerstatus"), 1000):
            until = row.get("disabledTill")
            if until is not None and (
                not isinstance(until, str)
                or re.fullmatch(r"[0-9T:.+Z-]{10,40}", until) is None
            ):
                raise Refusal("search_answer_invalid")
            statuses.append(
                {
                    "indexerId": _integer(row.get("indexerId"), 1, INDEXER_MAX),
                    "disabledTill": until,
                }
            )
        return {"indexers": indexers, "statuses": statuses}

    def _release(
        self, row: dict[str, object], indexer: int, key: str
    ) -> dict[str, object]:
        guid, info_hash, info_url = (
            row.get("guid"),
            row.get("infoHash"),
            row.get("infoUrl"),
        )
        categories = row.get("categories")
        if (
            not isinstance(guid, str)
            or not 1 <= len(guid) <= 4096
            or not isinstance(categories, list)
            or len(categories) > 100
        ):
            raise Refusal("search_answer_invalid")
        release: dict[str, object] = {
            "indexerId": _integer(row.get("indexerId"), 1, INDEXER_MAX),
            "protocol": row.get("protocol")
            if row.get("protocol") == "torrent"
            else "other",
            "guid": guid,
            "infoHash": info_hash
            if isinstance(info_hash, str)
            and re.fullmatch(r"[0-9A-Fa-f]{40}", info_hash)
            else None,
            "infoUrl": info_url
            if isinstance(info_url, str) and len(info_url) <= 2048
            else None,
            "size": _integer(row.get("size"), 1, SAFE_INTEGER),
            "seeders": _integer(row.get("seeders", 0), 0, INDEXER_MAX),
            "imdbId": _integer(row.get("imdbId", 0), 0, 9_999_999_999),
            "tmdbId": _integer(row.get("tmdbId", 0), 0, INDEXER_MAX),
            "categories": [
                {"id": _integer(_record(item).get("id"), 0, INDEXER_MAX)}
                for item in categories
            ],
        }
        if release["indexerId"] != indexer:
            raise Refusal("search_answer_invalid")
        route = download_route(row.get("downloadUrl"), indexer, key)
        if route is not None:
            release["locator"] = self._locators.issue(route)
        return release

    def _search(self, value: dict[str, object], key: str) -> dict[str, object]:
        indexer = cast_int(value["indexerId"])
        path = "/api/v1/search?" + urlencode(
            {
                "type": "search",
                "query": str(value["query"]),
                "categories": "2000",
                "indexerIds": str(indexer),
                "limit": str(MAX_RELEASES),
            }
        )
        rows = _rows(self._gateway(path), MAX_RELEASES)
        return {"releases": [self._release(row, indexer, key) for row in rows]}

    def exchange(self, raw: bytes, mac: bytes) -> bytes:
        """Authenticate, then answer one closed operation; failures stay categorical."""
        value = self._request(raw, mac)
        request, operation = str(value["requestId"]), str(value["operation"])
        indexer = value.get("indexerId")
        try:
            self._rate.admit(self._credential.name)
            key = self._key.value(self._now())
            if operation == "list_indexers":
                result: dict[str, object] = {"kind": "indexers", **self._indexers()}
            elif operation == "search":
                result = {"kind": "releases", **self._search(value, key)}
            else:
                body = self._gateway(self._locators.resolve(value["locator"]))
                if not 1 <= len(body) <= 2 * 1024 * 1024:
                    raise Refusal("search_answer_invalid")
                result = {
                    "kind": "metainfo",
                    "data": base64.b64encode(body).decode("ascii"),
                }
            outcome = "ok"
        except Refusal as error:
            outcome = (
                str(error)
                if str(error)
                in ("locator_unknown", "search_rate_limited", "search_key_unavailable")
                else "unavailable"
            )
            result = {
                "kind": outcome if outcome == "locator_unknown" else "unavailable"
            }
        except (OSError, ValueError, UnicodeError, TypeError, KeyError):
            outcome, result = "unavailable", {"kind": "unavailable"}
        self._log.info(
            "retrieval.search_relay",
            extra={"operation": operation, "indexerId": indexer, "result": outcome},
        )
        self._credential.validate(self._now())
        body = _encode({**result, "requestId": request, "version": VERSION})
        if len(body) > MAX_RESPONSE:
            raise Refusal("search_response_budget")
        signature = hmac.digest(
            self._credential.key,
            RESPONSE_DOMAIN + request.encode("ascii") + b"\n" + body,
            "sha256",
        )
        return struct.pack("!I", len(body)) + body + signature


def cast_int(value: object) -> int:
    if type(value) is not int:
        raise Refusal("search_request_invalid")
    return value


class _Handler(socketserver.BaseRequestHandler):
    request: socket.socket

    def handle(self) -> None:
        server = self.server
        if not isinstance(server, NativeSearchServer) or not server._lifecycle.acquire(
            blocking=False
        ):
            return
        try:
            if server._closed:
                return
            deadline = time.monotonic() + 2
            length = struct.unpack("!I", _receive(self.request, 4, deadline))[0]
            if not 1 <= length <= MAX_REQUEST:
                return
            raw, mac = (
                _receive(self.request, length, deadline),
                _receive(self.request, 32, deadline),
            )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            self.request.settimeout(remaining)
            if self.request.recv(1) != b"":
                return
            response = server._service.exchange(raw, mac)
            self.request.settimeout(2)
            self.request.sendall(response)
        except (Refusal, OSError, UnicodeError, ValueError):
            return  # log: n/a — malformed/local disconnected requests grant no remote finality.
        finally:
            server._lifecycle.release()


class NativeSearchServer(socketserver.UnixStreamServer):
    """Private `search.sock`, one search at a time under its own lock; never the control slot."""

    request_queue_size = 4

    def __init__(self, path: Path, service: NativeSearchService) -> None:
        self._path, self._service = path.absolute(), service
        self._lifecycle, self._closed = threading.Lock(), False
        self._identity: tuple[int, int] | None = None
        if (
            os.getuid() != 1000
            or os.geteuid() != 1000
            or path != path.absolute()
            or path.name != "search.sock"
            or len(os.fsencode(path)) > 103
            or path.parent.resolve() != path.parent
        ):
            raise Refusal("search_socket_path_invalid")
        parent = path.parent.lstat()
        if (
            not stat.S_ISDIR(parent.st_mode)
            or parent.st_uid != 1000
            or stat.S_IMODE(parent.st_mode) != 0o700
            or path.exists()
            or path.is_symlink()
        ):
            raise Refusal("search_socket_path_invalid")
        self._parent = (parent.st_dev, parent.st_ino)
        super().__init__(str(path), _Handler, bind_and_activate=False)
        try:
            self.server_bind()
            info = path.lstat()
            self._identity = (info.st_dev, info.st_ino)
            path.chmod(0o600)
            self.server_activate()
        except BaseException:
            self.server_close()
            raise

    def verify_request(
        self,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: object,
    ) -> bool:
        if isinstance(request, tuple):
            return False
        try:
            parent, info = self._path.parent.lstat(), self._path.lstat()
            pid, uid, gid = struct.unpack(
                "=3i", request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            )
            return (
                not self._closed
                and pid > 0
                and uid == 1000
                and gid == 1000
                and (parent.st_dev, parent.st_ino) == self._parent
                and stat.S_IMODE(parent.st_mode) == 0o700
                and (info.st_dev, info.st_ino) == self._identity
                and stat.S_ISSOCK(info.st_mode)
                and info.st_uid == 1000
                and stat.S_IMODE(info.st_mode) == 0o600
            )
        except OSError:
            return False

    def handle_error(
        self,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: object,
    ) -> None:
        logging.getLogger("retrieval").warning("retrieval.search_relay_unavailable")

    def server_close(self) -> None:
        if not self._lifecycle.acquire(blocking=False):
            raise Refusal("search_socket_drain_required")
        try:
            self._closed = True
            super().server_close()
            if self._identity is not None:
                try:
                    info = self._path.lstat()
                except FileNotFoundError:
                    return
                if (info.st_dev, info.st_ino) == self._identity and stat.S_ISSOCK(
                    info.st_mode
                ):
                    self._path.unlink()
        finally:
            self._lifecycle.release()


JSON_TYPES = frozenset({b"application/json", b"application/json; charset=utf-8"})
ROUTE = re.compile(
    r"/api/v1/indexer|/api/v1/indexerstatus"
    r"|/api/v1/search\?[A-Za-z0-9%+=&._~-]{1,1024}"
    r"|/[1-9][0-9]{0,9}/download\?link=[A-Za-z0-9_-]{1,8192}&file=[A-Za-z0-9%+._~-]{1,4096}"
)
GUARD = "/usr/local/bin/client-prowlarr-guard"


class ProwlarrGateway:
    """Fixed GET routes to the acquisition Prowlarr inside the VPN namespace (ADR-0049 condition 4).

    Each exchange runs the fixed guard in the exact client container, key on stdin, bracketed
    by two typed network observations and an independent permit; any change discards the answer.
    """

    def __init__(
        self,
        root: Path,
        client_id: str,
        port: int,
        key: ProwlarrKey,
        observe_network: Callable[[], RegistrationNetworkObservation],
        permit: Callable[[RegistrationNetworkObservation], bool],
        *,
        execute: Executor = lambda args, data, limit: bounded_exchange(
            args, data, limit, seconds=24
        ),
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._root, self._client, self._port, self._key = (
            root.absolute(),
            client_id,
            port,
            key,
        )
        self._observe, self._permit, self._execute = observe_network, permit, execute
        self._now, self._clock, self._pid = now, monotonic, os.getpid()

    def _qualified(self) -> RegistrationNetworkObservation:
        manifest = runtime.installation_manifest(self._root)
        observed = self._observe()
        if (
            not isinstance(observed, RegistrationNetworkObservation)
            or not isinstance(observed.binding, DispatchBinding)
            or not isinstance(observed.view, RegistrationViewObservation)
        ):
            raise Refusal("search_network_unconfirmed")
        binding = observed.binding
        binding.validate()
        if (
            os.getpid() != self._pid
            or re.fullmatch(r"[0-9a-f]{64}", self._client) is None
            or binding.client_id != self._client
            or observed.view.binding != binding
            or (binding.installation_id, binding.storage_id)
            != (manifest["identity"], manifest["storage_uuid"])
            or self._permit(observed) is not True
            or runtime.installation_manifest(self._root) != manifest
        ):
            raise Refusal("search_fetch_unqualified")
        self._fresh(observed)
        return observed

    def _fresh(self, observed: RegistrationNetworkObservation) -> None:
        now = self._now()
        if (
            type(now) is not int
            or not 0 <= now <= SAFE_INTEGER
            or any(
                type(stamp) is not int or not 0 <= stamp <= now or now - stamp > 5000
                for stamp in (observed.observed_at_ms, observed.view.observed_at_ms)
            )
            or type(observed.handshake_at_ms) is not int
            or type(observed.maximum_handshake_age_ms) is not int
            or not 0 <= observed.handshake_at_ms <= now
            or not 1 <= observed.maximum_handshake_age_ms <= 180_000
            or now - observed.handshake_at_ms > observed.maximum_handshake_age_ms
            or re.fullmatch(r"[0-9a-f]{64}", observed.profile_fingerprint) is None
        ):
            raise Refusal("search_network_stale")

    def __call__(self, path: str) -> bytes:
        """GET one fixed route; the answer is returned only if the namespace never changed."""
        try:
            if (
                os.getpid() != self._pid
                or type(self._port) is not int
                or not 1 <= self._port <= 65535
                or not isinstance(path, str)
                or ROUTE.fullmatch(path) is None
            ):
                raise Refusal("search_route_refused")
            config = (
                f'url = "http://127.0.0.1:{self._port}{path}"\n'
                f'header = "X-Api-Key: {self._key.value(self._now())}"\n'
            )
            types = TORRENT_TYPES if "/download?" in path else JSON_TYPES
            started = self._clock()
            with runtime.locked(self._root):
                before = self._qualified()
                raw = self._execute(
                    ["docker", "exec", "-i", self._client, GUARD],
                    config.encode("ascii"),
                    MAX_METAINFO + MAX_HEADER,
                )
                data = _body(raw, types)
                after = self._qualified()
                if (
                    before.binding != after.binding
                    or before.profile_fingerprint != after.profile_fingerprint
                    or replace(before.view, observed_at_ms=0)
                    != replace(after.view, observed_at_ms=0)
                    or self._clock() - started > 24
                ):
                    raise Refusal("search_network_changed")
                self._key.value(self._now())  # Expired mid-flight: discard the answer.
                return data
        except (OSError, ValueError, UnicodeError, TypeError, KeyError):
            raise Refusal("search_fetch_unconfirmed") from None
