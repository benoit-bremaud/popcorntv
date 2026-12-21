"""Bound the operator's private qBittorrent wire without exposing an application ingress."""

from __future__ import annotations

import hashlib
import json
import os
import re
import selectors
import signal
import subprocess
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from retrieval_config import Refusal

BASE_URL = "http://127.0.0.1:8080"
MAX_RESPONSE = 3 * 1024 * 1024
MAX_STDERR = 16 * 1024
MAX_CONTROL_REQUEST = 128 * 1024
MAX_METAINFO = 2 * 1024 * 1024
MAX_REQUEST = MAX_METAINFO + 1024
MAX_HEADER = 16 * 1024
ReadOperation = Literal[
    "preferences", "torrents", "properties", "files", "piece_hashes", "piece_states"
]
ControlOperation = Literal["stop", "start", "set_rate"]
Executor = Callable[[list[str], bytes, int], bytes]
READ_PATHS: dict[str, str] = {
    "preferences": "/api/v2/app/preferences",
    "torrents": "/api/v2/torrents/info",
    "properties": "/api/v2/torrents/properties",
    "files": "/api/v2/torrents/files",
    "piece_hashes": "/api/v2/torrents/pieceHashes",
    "piece_states": "/api/v2/torrents/pieceStates",
}
CONTROL_PATHS: dict[str, str] = {
    "stop": "/api/v2/torrents/stop",
    "start": "/api/v2/torrents/start",
    "set_rate": "/api/v2/torrents/setDownloadLimit",
}


@dataclass(frozen=True, repr=False)
class RegistrationWireReceipt:
    """In-process foreground success only; never client-state or dispatcher-finality proof."""

    container_id: str
    operation: Literal["add", "rename", "relocate", "exclude"]
    selector: str
    binding_value: str
    permit: Callable[[], bool] = field(repr=False, compare=False)


@dataclass(frozen=True, repr=False)
class ControlWireReceipt:
    """Foreground completion only; desired-state and future-writer finality stay separate."""

    container_id: str
    operation: ControlOperation
    selector: str
    rate: int | None
    permit: Callable[[], bool] = field(repr=False, compare=False)


def bounded_exchange(
    arguments: list[str], data: bytes, limit: int, *, seconds: float = 12
) -> bytes:
    """Drain bounded local pipes; failure never attests remote command finality."""
    if (
        len(data) > MAX_REQUEST
        or not 1 <= limit <= MAX_RESPONSE
        or not 0 < seconds <= 30
    ):
        raise Refusal("client_io_budget")
    try:
        child = subprocess.Popen(
            arguments,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            bufsize=0,
        )
    except OSError:
        raise Refusal("client_io_unavailable") from None
    output = bytearray()
    sent = 0
    errors = 0
    deadline = time.monotonic() + seconds
    try:
        with selectors.DefaultSelector() as selector:
            if child.stdin is None or child.stdout is None or child.stderr is None:
                raise Refusal("client_io_unavailable")
            streams = (child.stdin, child.stdout, child.stderr)
            for stream in streams:
                os.set_blocking(stream.fileno(), False)
            selector.register(child.stdin, selectors.EVENT_WRITE, "input")
            selector.register(child.stdout, selectors.EVENT_READ, "output")
            selector.register(child.stderr, selectors.EVENT_READ, "error")
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise Refusal("client_io_unconfirmed")
                for key, _event in selector.select(remaining):
                    if key.data == "input":
                        if sent < len(data):
                            sent += os.write(key.fd, data[sent : sent + 65536])
                        if sent == len(data):
                            selector.unregister(key.fd)
                            child.stdin.close()
                        continue
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        selector.unregister(key.fd)
                        continue
                    if key.data == "output":
                        if len(output) + len(chunk) > limit:
                            raise Refusal("client_response_too_large")
                        output.extend(chunk)
                    else:
                        errors += len(chunk)
                        if errors > MAX_STDERR:
                            raise Refusal("client_diagnostics_too_large")
            if child.wait(timeout=max(0.001, deadline - time.monotonic())) != 0:
                raise Refusal("client_io_unconfirmed")
            return bytes(output)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise Refusal("client_io_unconfirmed") from None
    finally:
        # A local group kill is cleanup only; remote curl has its own fixed time limit.
        if child.poll() is None:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass  # The owned child exited concurrently; wait still confirms reaping.
        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            raise Refusal("client_local_cleanup_unconfirmed") from None
        finally:
            for owned_stream in (child.stdin, child.stdout, child.stderr):
                if owned_stream is not None:
                    owned_stream.close()


def _added(body: bytes, reference: str | None) -> bool:
    """qBittorrent 5.3 returns counts and a digest for the submitted torrent."""
    if reference is None:
        return False
    try:
        result = json.loads(
            body.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant
        )
    except (ValueError, RecursionError, Refusal):
        return False
    return (
        isinstance(result, dict)
        and result
        == {
            "added_torrent_ids": [reference],
            "success_count": 1,
            "failure_count": 0,
            "pending_count": 0,
        }
        and all(
            type(result[key]) is int
            for key in ("success_count", "failure_count", "pending_count")
        )
    )


def _response(raw: bytes, *, allow_empty: bool = False) -> tuple[list[bytes], bytes]:
    header, separator, body = raw.partition(b"\r\n\r\n")
    if not separator or len(header) > MAX_HEADER:
        raise Refusal("client_http_response")
    lines = header.split(b"\r\n")
    if not lines or (
        re.fullmatch(rb"HTTP/1\.[01] 200(?: [\x20-\x7e]*)?", lines[0]) is None
        and not (
            allow_empty
            and not body
            and re.fullmatch(rb"HTTP/1\.[01] 204(?: [\x20-\x7e]*)?", lines[0])
        )
    ):
        raise Refusal("client_http_status")
    if any(
        re.fullmatch(rb"[A-Za-z0-9-]+:[\t\x20-\x7e]*", line) is None
        for line in lines[1:]
    ):
        raise Refusal("client_http_response")
    return lines[1:], body


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in pairs:
        if key in value:
            raise Refusal("client_json_duplicate_key")
        value[key] = item
    return value


def _reference(reference: str) -> None:
    if re.fullmatch(r"[0-9a-f]{40}", reference) is None:
        raise Refusal("client_reference_invalid")


def _constant(_value: str) -> object:
    raise Refusal("client_json_invalid")


class PrivateClientSession:
    """Caller holds the installation lock throughout login/use; this grants no cache authority."""

    def __init__(
        self,
        container_id: str,
        authority: Callable[[], bool],
        *,
        execute: Executor = bounded_exchange,
    ) -> None:
        if re.fullmatch(r"[0-9a-f]{64}", container_id) is None:
            raise Refusal("client_identity_invalid")
        self._container = container_id
        self._authority = authority
        self._execute = execute
        self._cookie: str | None = None

    @property
    def container_id(self) -> str:
        """The immutable Docker identifier selected when constructing this channel."""
        return self._container

    def login(self, password: str) -> None:
        """Authenticate with stdin-only credentials; failure invalidates the old session."""
        self._cookie = None
        if (
            not password
            or len(password.encode()) > 16384
            or any(ord(char) < 32 or ord(char) == 127 for char in password)
        ):
            raise Refusal("client_credential_invalid")
        body = urllib.parse.urlencode({"username": "operator", "password": password})
        headers, response = self._exchange("/api/v2/auth/login", body, MAX_HEADER * 2)
        cookies: list[str] = []
        for line in headers:
            name, _, value = line.partition(b":")
            if name.lower() != b"set-cookie":
                continue
            match = re.fullmatch(
                rb"\s*((?:SID|QBT_SID_\d{1,5})=[a-zA-Z0-9_~.+/=-]{1,512});[^\r\n]*",
                value,
            )
            if match is None:
                raise Refusal("client_authentication")
            cookies.append(match[1].decode("ascii"))
        if len(cookies) != 1 or response.strip() not in (b"", b"Ok."):
            raise Refusal("client_authentication")
        self._cookie = cookies[0]

    def read(self, operation: ReadOperation, reference: str | None = None) -> object:
        """Read only fixed bounded endpoints; no caller URL or arbitrary query is accepted."""
        if self._cookie is None or operation not in READ_PATHS:
            raise Refusal("client_session_unavailable")
        path = READ_PATHS[operation]
        if reference is not None:
            _reference(reference)
            if operation == "preferences":
                raise Refusal("client_read_selector")
            key = "hashes" if operation == "torrents" else "hash"
            path += "?" + urllib.parse.urlencode({key: reference})
        elif operation not in ("preferences", "torrents"):
            raise Refusal("client_read_selector")
        _, body = self._exchange(path, None, MAX_RESPONSE)
        try:
            value: object = json.loads(
                body.decode("utf-8"),
                object_pairs_hook=_object,
                parse_constant=_constant,
            )
            return value
        except (ValueError, UnicodeError, RecursionError):
            raise Refusal("client_json_invalid") from None

    def control(
        self,
        operation: ControlOperation,
        reference: str,
        permit: Callable[[], bool],
        *,
        rate: int | None = None,
    ) -> ControlWireReceipt:
        """Send one permitted command; callers must separately confirm actual client state."""
        if self._cookie is None or operation not in CONTROL_PATHS:
            raise Refusal("client_session_unavailable")
        _reference(reference)
        fields = {"hashes": reference}
        if operation == "set_rate":
            if type(rate) is not int or not 1 <= rate <= 2147483647:
                raise Refusal("client_rate_invalid")
            fields["limit"] = str(rate)
        elif rate is not None:
            raise Refusal("client_rate_invalid")
        _headers, body = self._exchange(
            CONTROL_PATHS[operation],
            urllib.parse.urlencode(fields),
            MAX_HEADER * 2,
            permit=permit,
        )
        if body not in (b"", b"Ok."):
            raise Refusal("client_control_unconfirmed")
        return ControlWireReceipt(self._container, operation, reference, rate, permit)

    def close(self) -> None:
        """Forget the local cookie; this is not remote logout, transfer stop or writer finality."""
        self._cookie = None

    def add_stopped(
        self,
        attempt_id: str,
        metainfo: bytes,
        permit: Callable[[], bool],
        *,
        reference: str | None = None,
    ) -> RegistrationWireReceipt:
        """Upload already-admitted bytes under a proved read-only view; never acknowledge a job.

        The binding permit must also attest current metainfo/source policy and the sole
        durable dispatch. A successful receipt still needs stopped/finality reconciliation.
        """
        if self._cookie is None:
            raise Refusal("client_session_unavailable")
        if (
            re.fullmatch(
                r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}",
                attempt_id,
            )
            is None
        ):
            raise Refusal("client_attempt_invalid")
        if type(metainfo) is not bytes or not 1 <= len(metainfo) <= MAX_METAINFO:
            raise Refusal("client_metainfo_size")
        if reference is not None:
            _reference(reference)
        private_bytes = bytes(metainfo)
        arguments = [
            "docker",
            "exec",
            "-i",
            self._container,
            "/usr/bin/env",
            "-i",
            "PATH=/usr/bin:/bin",
            "LC_ALL=C",
            "/usr/local/bin/client-upload-guard",
            attempt_id,
        ]
        data = self._cookie.encode("ascii") + b"\n" + private_bytes
        _, body = self._perform(arguments, data, MAX_HEADER * 2, permit)
        if body.strip() not in (b"", b"Ok.") and not _added(body, reference):
            self._cookie = None
            raise Refusal("client_registration_unconfirmed")
        return RegistrationWireReceipt(
            self._container,
            "add",
            attempt_id,
            hashlib.sha256(private_bytes).hexdigest(),
            permit,
        )

    def exclude_registration_files(
        self, reference: str, indices: tuple[int, ...], permit: Callable[[], bool]
    ) -> RegistrationWireReceipt:
        """Only disable files. Never start, raise priorities or change global preferences."""
        if self._cookie is None:
            raise Refusal("client_session_unavailable")
        _reference(reference)
        if (
            not 1 <= len(indices) <= 511
            or any(type(i) is not int or not 0 <= i < 65536 for i in indices)
            or tuple(sorted(set(indices))) != indices
        ):
            raise Refusal("client_file_indices_invalid")
        selector = "|".join(map(str, indices))
        _, body = self._exchange(
            "/api/v2/torrents/filePrio",
            urllib.parse.urlencode({"hash": reference, "id": selector, "priority": 0}),
            MAX_HEADER * 2,
            permit=permit,
        )
        if body.strip() not in (b"", b"Ok."):
            raise Refusal("client_priority_unconfirmed")
        return RegistrationWireReceipt(
            self._container, "exclude", reference, selector, permit
        )

    def rename_registration_file(
        self, reference: str, source_name: str, permit: Callable[[], bool]
    ) -> RegistrationWireReceipt:
        """Map only one admitted basename to payload while stopped behind the write barrier."""
        if self._cookie is None:
            raise Refusal("client_session_unavailable")
        _reference(reference)
        try:
            size = len(source_name.encode("utf-8"))
        except UnicodeError:
            raise Refusal("client_source_name_invalid") from None
        if (
            not 1 <= size <= 255
            or source_name in (".", "..")
            or any(
                ord(char) < 32 or 127 <= ord(char) <= 159 or char in "/\\:"
                for char in source_name
            )
        ):
            raise Refusal("client_source_name_invalid")
        self._exchange(
            "/api/v2/torrents/renameFile",
            urllib.parse.urlencode(
                {"hash": reference, "oldPath": source_name, "newPath": "payload"}
            ),
            MAX_HEADER * 2,
            permit=permit,
        )
        return RegistrationWireReceipt(
            self._container, "rename", reference, source_name, permit
        )

    def relocate_stopped(
        self, reference: str, generation_id: str, permit: Callable[[], bool]
    ) -> RegistrationWireReceipt:
        """Change only the exact stopped job's fixed generation path under a one-shot permit."""
        if self._cookie is None:
            raise Refusal("client_session_unavailable")
        _reference(reference)
        if (
            not isinstance(generation_id, str)
            or re.fullmatch(
                r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}",
                generation_id,
            )
            is None
        ):
            raise Refusal("client_generation_invalid")
        _, body = self._exchange(
            "/api/v2/torrents/setLocation",
            urllib.parse.urlencode(
                {"hashes": reference, "location": "/data/" + generation_id}
            ),
            MAX_HEADER * 2,
            permit=permit,
        )
        if body.strip() not in (b"", b"Ok."):
            raise Refusal("client_relocation_unconfirmed")
        return RegistrationWireReceipt(
            self._container, "relocate", reference, generation_id, permit
        )

    def _exchange(
        self,
        path: str,
        body: str | None,
        limit: int,
        *,
        permit: Callable[[], bool] | None = None,
    ) -> tuple[list[bytes], bytes]:
        config = f'url = "{BASE_URL}{path}"\nheader = "Referer: {BASE_URL}/"\n'
        if self._cookie is not None:
            config += f'cookie = "{self._cookie}"\n'
        if body is not None:
            config += f'data = "{body}"\n'
        arguments = [
            "docker",
            "exec",
            "-i",
            self._container,
            "/usr/local/bin/client-http-guard",
        ]
        encoded = config.encode("utf-8")
        if len(encoded) > MAX_CONTROL_REQUEST:
            raise Refusal("client_io_budget")
        return self._perform(
            arguments, encoded, limit, permit, login=path == "/api/v2/auth/login"
        )

    def _perform(
        self,
        arguments: list[str],
        data: bytes,
        limit: int,
        permit: Callable[[], bool] | None,
        *,
        login: bool = False,
    ) -> tuple[list[bytes], bytes]:
        if self._authority() is not True:
            self._cookie = None
            raise Refusal("client_authority_unavailable")
        if permit is not None and permit() is not True:
            raise Refusal("client_permit_unavailable")
        try:
            raw = self._execute(arguments, data, limit)
            if len(raw) > limit:
                raise Refusal("client_response_too_large")
            return _response(raw, allow_empty=login or permit is not None)
        except (Refusal, OSError):
            self._cookie = None
            raise Refusal("client_exchange_unconfirmed") from None
