"""Authenticated local control bridge; caller selectors never become native authority."""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
import socket
import socketserver
import sqlite3
import stat
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

import local_retrieval as runtime
from retrieval_config import Refusal
from retrieval_control import NativeTransferController
from retrieval_dispatch import DispatchBinding, _decode_binding, operator_database
from retrieval_film import FilmFileController
from retrieval_native_preparation import NativePreparationBridge
from retrieval_native_registration import NativeRegistrationBridge
from retrieval_readonly_runtime import ReadonlyRuntimeInspector
from retrieval_registration import _fresh, _record, _uuid
from retrieval_relocation import RelocationDestination
from retrieval_retirement import observe_cache_retirement
from retrieval_source_pin import SourcePinInspector
from retrieval_view import _json
from retrieval_writer import WriterLifecycle

MAX_REQUEST = 3 * 1024 * 1024
MAX_RESPONSE = 4 * 1024 * 1024
REQUEST_DOMAIN = b"pctv-native-request-v1\n"
RESPONSE_DOMAIN = b"pctv-native-response-v1\n"
# Two reads of one check differ, for example because a restarting server wrote its new epoch.
LEDGER_CHANGED = frozenset(
    {
        "control_snapshot_changed",
        "rate_grant_changed",
        "runtime_observation_changed",
        "source_pin_snapshot_changed",
    }
)
CLIENT_KEYS = {"clientId", "installationId", "namespaceId", "storageId"}
BINDING_KEYS = {
    "attemptId",
    "backend",
    "expectedBytes",
    "generationId",
    "layoutFingerprint",
    "sourceId",
    "upstreamReference",
}


@dataclass(frozen=True, repr=False)
class NativeSocketCredential:
    """Independent named application credential; never a source or native policy grant."""

    name: str
    key: bytes
    expires_at_ms: int

    def validate(self, now: int) -> None:
        if (
            not isinstance(self.name, str)
            or re.fullmatch(r"[a-z][a-z0-9-]{0,63}", self.name) is None
            or type(self.key) is not bytes
            or len(self.key) != 32
            or type(now) is not int
            or type(self.expires_at_ms) is not int
            or not 0
            <= now
            < self.expires_at_ms
            <= min(now + 90 * 86_400_000, 9007199254740991)
        ):
            raise Refusal("native_credential_unavailable")


def _encode(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _destination(encoded: str) -> RelocationDestination:
    raw = _record(_json(encoded))
    if (
        set(raw) != {"generation_id", "device", "inode", "directory_inode"}
        or not isinstance(raw["generation_id"], str)
        or any(
            type(raw[key]) is not int for key in ("device", "inode", "directory_inode")
        )
    ):
        raise Refusal("native_binding_unavailable")
    value = RelocationDestination(
        raw["generation_id"],
        cast(int, raw["device"]),
        cast(int, raw["inode"]),
        cast(int, raw["directory_inode"]),
    )
    if value.encode() != encoded:
        raise Refusal("native_binding_unavailable")
    return value


class NativeControlService:
    """Resolve existing native history and call the real gated controller, never arbitrary commands."""

    def __init__(
        self,
        controller: NativeTransferController,
        credential: NativeSocketCredential,
        writer: WriterLifecycle,
        *,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        inventory: Callable[[dict[str, object], str], int] | None = None,
        registration: NativeRegistrationBridge | None = None,
        preparation: NativePreparationBridge | None = None,
        films: FilmFileController | None = None,
        readonly_runtime: ReadonlyRuntimeInspector | None = None,
    ) -> None:
        self._now = now
        if (
            not isinstance(controller, NativeTransferController)
            or not isinstance(writer, WriterLifecycle)
            or writer.installation_root != controller.installation_root
            or not isinstance(controller.source_inspector, SourcePinInspector)
        ):
            raise Refusal("native_controller_unqualified")
        if registration is not None and (
            not isinstance(registration, NativeRegistrationBridge)
            or registration.installation_root != controller.installation_root
        ):
            raise Refusal("native_registration_unqualified")
        if preparation is not None and (
            not isinstance(preparation, NativePreparationBridge)
            or preparation.installation_root != controller.installation_root
            or preparation.source_inspector is not controller.source_inspector
        ):
            raise Refusal("native_preparation_unqualified")
        if films is not None and (
            not isinstance(films, FilmFileController)
            or films.installation_root != controller.installation_root
        ):
            raise Refusal("native_films_unqualified")
        if readonly_runtime is not None and (
            not isinstance(readonly_runtime, ReadonlyRuntimeInspector)
            or readonly_runtime.installation_root != controller.installation_root
            or readonly_runtime.writer is not writer
        ):
            raise Refusal("native_readonly_runtime_unqualified")
        self._accepting = True
        self._inventory = inventory
        self._readonly_runtime = readonly_runtime
        self._preparation = preparation
        self._films = films
        self._registration = registration
        credential.validate(self._now())
        self._controller, self._credential, self._pid = (
            controller,
            credential,
            os.getpid(),
        )
        self._writer = writer
        self._owned_client: str | None = None

    def _withdraw(self, binding: DispatchBinding) -> None:
        self._withdraw_client(binding.client_id)

    def _withdraw_client(self, client: str) -> None:
        try:
            self._writer.fence(client)
        except (
            Refusal,
            OSError,
            sqlite3.Error,
            ValueError,
            UnicodeError,
            TypeError,
            KeyError,
        ):
            logging.getLogger("retrieval").warning(
                "retrieval.native_withdrawal_unconfirmed"
            )

    def withdraw_owned(self) -> bool:
        """Drain has already completed; require independent permission and positive owned-writer fencing."""
        try:
            if self._owned_client is not None:
                self._writer.fence(self._owned_client)
            else:
                anchor = self._writer.pending()
                if anchor is not None:
                    self._owned_client = anchor.client_id
                    self._writer.fence(anchor.client_id)
            return True
        except (
            Refusal,
            OSError,
            sqlite3.Error,
            ValueError,
            UnicodeError,
            TypeError,
            KeyError,
        ):
            logging.getLogger("retrieval").warning(
                "retrieval.native_shutdown_unconfirmed"
            )
            return False

    def supervise(self) -> bool:
        """Withdraw on a failed check, but look again once if the ledger only changed meanwhile."""
        result = self._supervise(True)
        return self._supervise(False) is True if result is None else result

    def _supervise(self, retry: bool) -> bool | None:
        """Derive the actual readonly/writable phase from private history; never adopt a caller victim."""
        selected: str | None = None
        work: tuple[DispatchBinding, RelocationDestination] | None = None
        try:
            root = self._controller.installation_root
            with runtime.locked(root), operator_database(root, readonly=True) as db:
                manifest = runtime.installation_manifest(root)
                if db.execute(
                    "SELECT version,installation,storage FROM runtime WHERE id=1"
                ).fetchone() != (1, manifest["identity"], manifest["storage_uuid"]):
                    raise Refusal("native_supervision_installation_changed")
                rows = db.execute(
                    "SELECT client,state,launch_state FROM writer_fences WHERE state NOT IN ('fenced','retired','prepared') LIMIT 2"
                ).fetchall()
                if len(rows) > 1:
                    raise Refusal("native_supervision_inventory_conflict")
                if rows:
                    client, state, launch = rows[0]
                    if (
                        not isinstance(client, str)
                        or re.fullmatch(r"[0-9a-f]{64}", client) is None
                    ):
                        raise Refusal("native_supervision_identity_invalid")
                    if self._owned_client is not None and client != self._owned_client:
                        raise Refusal("native_supervision_replacement_refused")
                    self._owned_client = selected = client
                    if (state, launch) != ("running", "settled"):
                        raise Refusal("native_supervision_writer_unsettled")
                    row = db.execute(
                        "SELECT binding,destination,state FROM promotions WHERE client=?",
                        (client,),
                    ).fetchone()
                    if row is None:
                        if self._readonly_runtime is None:
                            raise Refusal("native_supervision_readonly_unqualified")
                        self._readonly_runtime.observe_locked(client)
                    else:
                        if row[2] != "complete":
                            raise Refusal("native_supervision_promotion_unsettled")
                        binding = _decode_binding(row[0])
                        destination = _destination(row[1])
                        if binding.client_id != client:
                            raise Refusal("native_supervision_identity_invalid")
                        work = binding, destination
            self._credential.validate(self._now())
            if work is not None:
                self._controller.supervise(*work)
            self._credential.validate(self._now())
            return True
        except (
            Refusal,
            OSError,
            sqlite3.Error,
            ValueError,
            UnicodeError,
            TypeError,
            KeyError,
        ) as error:
            if retry and str(error) in LEDGER_CHANGED:
                return None
            if selected is not None:
                self._withdraw_client(selected)
            logging.getLogger("retrieval").warning(
                "retrieval.native_supervision_unavailable"
            )
            return False

    def begin_shutdown(self) -> None:
        """Latch new request refusal without I/O/locks; accepted operations and withdrawal remain owned."""
        self._accepting = False

    def _request(self, raw: bytes, mac: bytes) -> dict[str, object]:
        self._credential.validate(self._now())
        if (
            not self._accepting
            or os.getpid() != self._pid
            or not 1 <= len(raw) <= MAX_REQUEST
            or len(mac) != 32
            or not hmac.compare_digest(
                mac, hmac.digest(self._credential.key, REQUEST_DOMAIN + raw, "sha256")
            )
        ):
            raise Refusal("native_request_unavailable")
        value = _record(_json(raw.decode("utf-8", errors="strict")))
        version = value.get("version")
        keys = {
            "binding",
            "client",
            "issuedAtMs",
            "operation",
            "rate",
            "requestId",
            "validUntilMs",
            "version",
        }
        if version == 2:
            keys.add("artifact")
        elif version in (3, 5):
            keys.add("destination")
        if (
            type(version) is not int
            or version not in (1, 2, 3, 4, 5, 8)
            or set(value) != keys
            or _encode(value) != raw
            or (version != 2 and len(raw) > 16 * 1024)
        ):
            raise Refusal("native_request_invalid")
        _uuid(value.get("requestId"))
        issued, expiry, now = (
            value.get("issuedAtMs"),
            value.get("validUntilMs"),
            self._now(),
        )
        if (
            type(issued) is not int
            or type(expiry) is not int
            or not 0 <= issued <= now < expiry <= issued + 5000
            or expiry > 9007199254740991
            or type(value.get("version")) is not int
        ):
            raise Refusal("native_request_stale")
        operation, rate = value.get("operation"), value.get("rate")
        if version == 4:
            digest = value["binding"]
            if (
                self._inventory is None
                or operation != "inventory"
                or rate is not None
                or not isinstance(digest, str)
                or re.fullmatch(r"[a-f0-9]{64}", digest) is None
                or set(_record(value["client"])) != CLIENT_KEYS
            ):
                raise Refusal("native_inventory_invalid")
            return value
        if version == 2:
            if (
                self._registration is None
                or operation not in ("register", "read_registration")
                or rate is not None
            ):
                raise Refusal("native_registration_unavailable")
            return value
        if (
            operation
            not in (
                ("read_retirement",)
                if version == 5
                else ("relocate", "promote")
                if version == 3
                else ("create_payload",)
                if version == 8
                else ("read", "start", "stop", "set_rate")
            )
            or (version == 3 and self._preparation is None)
            or (version == 8 and self._films is None)
            or (
                operation == "set_rate"
                and (type(rate) is not int or not 1 <= rate <= 2147483647)
            )
            or (operation != "set_rate" and rate is not None)
        ):
            raise Refusal("native_operation_invalid")
        client, binding = _record(value.get("client")), _record(value.get("binding"))
        if (
            set(client) != CLIENT_KEYS
            or any(
                not isinstance(item, str) or not 1 <= len(item) <= 128
                for item in client.values()
            )
            or set(binding) != BINDING_KEYS
        ):
            raise Refusal("native_selector_invalid")
        _uuid(binding.get("attemptId"))
        _uuid(binding.get("generationId"))
        if (
            binding.get("backend") != "qbittorrent"
            or type(binding.get("expectedBytes")) is not int
            or not 1 <= cast(int, binding["expectedBytes"]) <= 9007199254740991
            or any(
                not isinstance(binding.get(key), str)
                for key in ("layoutFingerprint", "sourceId", "upstreamReference")
            )
            or re.fullmatch(r"[0-9a-f]{64}", str(binding["layoutFingerprint"])) is None
            or re.fullmatch(r"[0-9a-f]{40}", str(binding["upstreamReference"])) is None
            or not 1 <= len(str(binding["sourceId"])) <= 256
            or any(
                ord(char) < 32 or 127 <= ord(char) <= 159
                for char in str(binding["sourceId"])
            )
        ):
            raise Refusal("native_selector_invalid")
        return value

    def _resolve(
        self, value: dict[str, object]
    ) -> tuple[DispatchBinding, RelocationDestination]:
        root = self._controller.installation_root
        selected, client = _record(value["binding"]), _record(value["client"])
        with runtime.locked(root), operator_database(root, readonly=True) as db:
            row = db.execute(
                "SELECT d.binding,r.destination FROM dispatches d JOIN relocations r ON r.attempt=d.attempt WHERE d.attempt=? AND d.state=? AND r.state='complete' AND d.binding=r.binding",
                (
                    selected["attemptId"],
                    "retired" if value["version"] == 5 else "complete",
                ),
            ).fetchone()
            if row is None:
                raise Refusal("native_binding_unavailable")
            binding = _decode_binding(row[0])
            raw = _record(_json(row[1]))
            if (
                set(raw) != {"generation_id", "device", "inode", "directory_inode"}
                or not isinstance(raw["generation_id"], str)
                or any(
                    type(raw[key]) is not int
                    for key in ("device", "inode", "directory_inode")
                )
            ):
                raise Refusal("native_binding_unavailable")
            destination = RelocationDestination(
                raw["generation_id"],
                cast(int, raw["device"]),
                cast(int, raw["inode"]),
                cast(int, raw["directory_inode"]),
            )
            if (
                destination.encode() != row[1]
                or client
                != {
                    "clientId": binding.client_id,
                    "installationId": binding.installation_id,
                    "namespaceId": binding.namespace_id,
                    "storageId": binding.storage_id,
                }
                or selected
                != {
                    "attemptId": binding.attempt_id,
                    "backend": "qbittorrent",
                    "expectedBytes": binding.expected_bytes,
                    "generationId": destination.generation_id,
                    "layoutFingerprint": binding.layout_fingerprint,
                    "sourceId": binding.source_id,
                    "upstreamReference": binding.reference,
                }
            ):
                raise Refusal("native_binding_unavailable")
        return binding, destination

    def exchange(self, raw: bytes, mac: bytes) -> bytes:
        """Authenticate before parsing/resolution; retain controller completion after disconnect."""
        value = self._request(raw, mac)
        request = str(value["requestId"])
        resolved: DispatchBinding | None = None
        try:
            if value["version"] == 5:
                binding, destination = self._resolve(value)
                if _record(value["destination"]) != {
                    "device": str(destination.device),
                    "directoryInode": str(destination.directory_inode),
                    "inode": str(destination.inode),
                }:
                    raise Refusal("native_retirement_destination")
                stamp = observe_cache_retirement(self._writer, binding, destination)
                _fresh(stamp, self._now())
                result = {
                    "kind": "retirement",
                    "requestId": request,
                    "version": 5,
                    "snapshot": {
                        "binding": value["binding"],
                        "destination": value["destination"],
                        "observedAtMs": stamp,
                        "transferRemoved": True,
                        "descriptorsClosed": True,
                    },
                }
            elif value["version"] == 4:
                if self._inventory is None:
                    raise Refusal("native_inventory_unavailable")
                digest = str(value["binding"])
                stamp = self._inventory(_record(value["client"]), digest)
                result = {
                    "kind": "inventory",
                    "requestId": request,
                    "version": 4,
                    "snapshot": {"digest": digest, "observedAtMs": stamp},
                }
            elif value["version"] == 2:
                if self._registration is None:
                    raise Refusal("native_registration_unavailable")

                def permit() -> bool:
                    self._credential.validate(self._now())
                    return self._now() < cast(int, value["validUntilMs"])

                packet = self._registration.exchange(value, permit)
                if packet is None:
                    raise Refusal("native_registration_unavailable")
                if not 1 <= len(packet) <= MAX_RESPONSE:
                    raise Refusal("native_response_budget")
                result = {
                    "kind": "registration",
                    "requestId": request,
                    "snapshot": _record(_json(packet.decode("utf-8"))),
                    "version": 2,
                }
            elif value["version"] == 3:
                if self._preparation is None:
                    raise Refusal("native_preparation_unavailable")
                binding, destination = self._preparation.resolve(value)
                resolved = binding
                observed = self._preparation.apply(
                    str(value["operation"]), binding, destination
                )
                result = {
                    "kind": "preparation",
                    "requestId": request,
                    "version": 3,
                    "snapshot": {
                        "generationId": destination.generation_id,
                        "observedAtMs": observed,
                        "operation": value["operation"],
                    },
                }
            elif value["version"] == 8:
                # A failure keeps the client: the server asks again for the same generation.
                if self._films is None:
                    raise Refusal("native_films_unavailable")
                destination, stamp = self._films.create(value)
                result = {
                    "kind": "payload",
                    "requestId": request,
                    "version": 8,
                    "snapshot": {
                        "device": str(destination.device),
                        "directoryInode": str(destination.directory_inode),
                        "generationId": destination.generation_id,
                        "inode": str(destination.inode),
                        "observedAtMs": stamp,
                    },
                }
            else:
                result, resolved = self._control(value)
        except (
            Refusal,
            OSError,
            sqlite3.Error,
            ValueError,
            UnicodeError,
            TypeError,
            KeyError,
        ):
            if resolved is not None:
                self._withdraw(resolved)
            result = {
                "kind": "unavailable",
                "requestId": request,
                "version": value["version"],
            }
        try:
            self._credential.validate(self._now())
        except Refusal:
            if resolved is not None:
                self._withdraw(resolved)
            raise
        body = _encode(result)
        if len(body) > MAX_RESPONSE:
            raise Refusal("native_response_budget")
        signature = hmac.digest(
            self._credential.key,
            RESPONSE_DOMAIN + request.encode("ascii") + b"\n" + body,
            "sha256",
        )
        return struct.pack("!I", len(body)) + body + signature

    def _control(
        self, value: dict[str, object]
    ) -> tuple[dict[str, object], DispatchBinding]:
        binding, destination = self._resolve(value)
        try:
            if value["operation"] == "read":
                packet = self._controller.observe(binding, destination)
            else:
                packet = self._controller.apply(
                    str(value["requestId"]),
                    binding,
                    destination,
                    cast(Literal["start", "stop", "set_rate"], value["operation"]),
                    cast(int | None, value["rate"]),
                )
            if not 1 <= len(packet) <= MAX_RESPONSE:
                raise Refusal("native_response_budget")
            snapshot = _record(_json(packet.decode("utf-8")))
            authority = _record(snapshot.get("authority"))
            if (
                authority.get("vpnReady") is not True
                or authority.get("ratePolicyEnforced") is not True
            ):
                raise Refusal("native_policy_withdrawn")
            return {
                "kind": "snapshot",
                "requestId": str(value["requestId"]),
                "snapshot": snapshot,
                "version": 1,
            }, binding
        except (
            Refusal,
            OSError,
            sqlite3.Error,
            ValueError,
            UnicodeError,
            TypeError,
            KeyError,
        ) as error:
            # A read changes nothing: the next one-second check decides on the new ledger state.
            if value["operation"] != "read" or str(error) not in LEDGER_CHANGED:
                self._withdraw(binding)
            raise


def _receive(connection: socket.socket, size: int, deadline: float) -> bytes:
    data = bytearray()
    while len(data) < size:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Refusal("native_frame_deadline")
        connection.settimeout(remaining)
        part = connection.recv(size - len(data))
        if not part:
            raise Refusal("native_frame_incomplete")
        data.extend(part)
    return bytes(data)


class _Handler(socketserver.BaseRequestHandler):
    request: socket.socket

    def handle(self) -> None:
        server = self.server
        if not isinstance(server, NativeControlServer) or not server._lifecycle.acquire(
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


class NativeControlServer(socketserver.UnixStreamServer):
    """Private Linux socket, one native operation at a time; shutdown/drain precedes close.

    Construction is operator-owned and requires an already independently qualified controller.
    No main/CLI, TCP listener, automatic startup or stale-socket replacement is provided.
    """

    request_queue_size = 4

    def __init__(
        self,
        path: Path,
        service: NativeControlService,
        *,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._path, self._service = path.absolute(), service
        self._quiescing = False
        self._lifecycle, self._closed = threading.Lock(), False
        self._identity: tuple[int, int] | None = None
        self._clock, self._next_check, self._qualified = monotonic, 0.0, False
        self._monitor_started = False
        self.withdrawal_confirmed: bool | None = None
        if (
            os.getuid() != 1000
            or os.geteuid() != 1000
            or path != path.absolute()
            or path.name != "control.sock"
            or len(os.fsencode(path)) > 103
            or path.parent.resolve() != path.parent
        ):
            raise Refusal("native_socket_path_invalid")
        parent = path.parent.lstat()
        if (
            not stat.S_ISDIR(parent.st_mode)
            or parent.st_uid != 1000
            or stat.S_IMODE(parent.st_mode) != 0o700
            or path.exists()
            or path.is_symlink()
        ):
            raise Refusal("native_socket_path_invalid")
        self._parent = (parent.st_dev, parent.st_ino)
        super().__init__(str(path), _Handler, bind_and_activate=False)
        try:
            self.server_bind()
            info = path.lstat()
            self._identity = (info.st_dev, info.st_ino)
            path.chmod(0o600)
            self.service_actions()
            if not self._qualified:
                raise Refusal("native_supervision_unavailable")
            self.server_activate()
        except BaseException:
            self.server_close()
            raise

    @property
    def accepting_requests(self) -> bool:
        """Current admission latch only; never an independent runtime qualification receipt."""
        return self._qualified and not self._closed and not self._quiescing

    def begin_shutdown(self) -> None:
        """Signal-safe state latch; the owning main loop closes only after accepted work drains."""
        self._quiescing = True
        self._qualified = False
        self._service.begin_shutdown()

    def service_actions(self) -> None:
        """Periodic checks run between serialized bounded requests, even without application traffic."""
        if self._closed or self._quiescing or self._clock() < self._next_check:
            return
        if not self._lifecycle.acquire(blocking=False):
            return
        try:
            if not self._monitor_started or self._qualified:
                self._qualified = self._service.supervise()
                self._monitor_started = True
            elif self.withdrawal_confirmed is not True:
                self.withdrawal_confirmed = self._service.withdraw_owned()
            self._next_check = self._clock() + 1.0
        finally:
            self._lifecycle.release()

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
                self.accepting_requests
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
        logging.getLogger("retrieval").warning("retrieval.native_control_unavailable")

    def server_close(self) -> None:
        if not self._lifecycle.acquire(blocking=False):
            raise Refusal("native_socket_drain_required")
        try:
            was_closed = self._closed
            self._closed = True
            self._qualified = False
            super().server_close()
            if not was_closed and self._monitor_started:
                self.withdrawal_confirmed = self._service.withdraw_owned()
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
