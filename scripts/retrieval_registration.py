"""Compose stopped registration with exact readback; local authority remains independently measured."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from retrieval_client import (
    MAX_METAINFO,
    Executor,
    PrivateClientSession,
    ReadOperation,
    bounded_exchange,
)
from retrieval_config import Refusal
from retrieval_dispatch import (
    DispatchBinding,
    DispatchJournal,
    DispatchReceipt,
    RegistrationDispatch,
)

PEER_UPLOAD_BYTES_PER_SECOND = 16_384
MAX_PIECES = 65_536
MAX_PIECE_BYTES = 4 * 1024 * 1024
MAX_PACKET_BYTES = 4 * 1024 * 1024
MAX_OTHER_JOBS = 128
SAFE_INTEGER = 9007199254740991


@dataclass(frozen=True, repr=False)
class KnownRegistrationJob:
    """An independently reconciled other job; directory may be its allocated generation."""

    reference: str
    attempt_id: str
    directory_id: str


@dataclass(frozen=True, repr=False)
class RegistrationAuthority:
    """Measured local facts; none of these attestations are supplied by the client API."""

    binding: DispatchBinding
    observed_at_ms: int
    vpn_ready: bool
    rate_policy_enforced: bool
    payload_writes_blocked: bool
    source_policy_enforced: bool
    credentials_current: bool
    other_jobs: tuple[KnownRegistrationJob, ...]


@dataclass(frozen=True, repr=False)
class StoppedRegistrationObservation:
    """Private immutable client bytes; no observed piece hint grants access to file bytes."""

    binding: DispatchBinding
    observed_at_ms: int
    client_json: bytes

    def transport_packet(self, receipt: DispatchReceipt, now: int) -> bytes:
        """Encode a fresh internal transport envelope, never a browser response."""
        _fresh(self.observed_at_ms, now)
        _fresh(receipt.observed_at_ms, now)
        if receipt.binding != self.binding:
            raise Refusal("registration_receipt_mismatch")
        proof = {
            "installationId": self.binding.installation_id,
            "clientId": self.binding.client_id,
            "namespaceId": self.binding.namespace_id,
            "storageId": self.binding.storage_id,
            "attemptId": self.binding.attempt_id,
            "observedAtMs": min(self.observed_at_ms, receipt.observed_at_ms),
            "payloadWritesBlocked": True,
            "dispatcherFinal": True,
            "sourcePolicyEnforced": True,
        }
        value: object = json.loads(self.client_json)
        return _encode({"client": value, "proof": proof})


def _encode(value: object) -> bytes:
    result = json.dumps(value, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(result) > MAX_PACKET_BYTES:
        raise Refusal("registration_snapshot_budget")
    return result


def _fresh(observed: int, now: int) -> None:
    if (
        type(observed) is not int
        or type(now) is not int
        or not 0 <= observed <= now <= SAFE_INTEGER
        or now - observed > 5000
    ):
        raise Refusal("registration_authority_stale")


def _record(value: object) -> dict[str, object]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise Refusal("registration_snapshot_invalid")
    return value


def _integer(value: object, minimum: int, maximum: int = SAFE_INTEGER) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise Refusal("registration_snapshot_invalid")
    return value


def _quantity(value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not 0 <= value <= SAFE_INTEGER
    ):
        raise Refusal("registration_payload_progress")
    return float(value)


def _uuid(value: object) -> None:
    if not isinstance(value, str):
        raise Refusal("registration_inventory_invalid")
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError):
        raise Refusal("registration_inventory_invalid") from None
    if str(parsed) != value or parsed.version != 4:
        raise Refusal("registration_inventory_invalid")


def _hash(value: object) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 40
        or any(char not in "0123456789abcdef" for char in value)
    ):
        raise Refusal("registration_snapshot_invalid")
    return value


def _preferences(value: object) -> None:
    prefs = _record(value)
    if (
        any(
            prefs.get(key) is not False
            for key in ("dht", "pex", "lsd", "upnp", "bypass_local_auth")
        )
        or prefs.get("current_network_interface") != "tun0"
    ):
        raise Refusal("registration_client_policy")


def _headers(
    info: dict[str, object], reference: str, attempt: str, directory: str, filename: str
) -> None:
    root = "/data/" + directory
    tags = info.get("tags")
    if not isinstance(tags, str) or len(tags) > 4096:
        raise Refusal("registration_snapshot_invalid")
    owned = [
        tag.strip()
        for tag in tags.split(",")
        if tag.strip().startswith("pctv-attempt-")
    ]
    if (
        info.get("hash") != reference
        or info.get("infohash_v1") != reference
        or info.get("infohash_v2") != ""
        or owned != ["pctv-attempt-" + attempt]
        or info.get("save_path") not in (root, root + "/")
        or info.get("content_path") not in (root + "/" + filename, root, root + "/")
        or info.get("auto_tmm") is not False
        or info.get("force_start") is not False
    ):
        raise Refusal("registration_inventory_invalid")


def _inventory(
    binding: DispatchBinding,
    authority: RegistrationAuthority,
    raw: object,
    filename: str,
    require_absent: bool,
    directory_id: str | None = None,
    pending_directory_id: str | None = None,
) -> dict[str, object] | None:
    if not isinstance(raw, list) or len(raw) > MAX_OTHER_JOBS + 1:
        raise Refusal("registration_inventory_invalid")
    directory = binding.attempt_id if directory_id is None else directory_id
    _uuid(directory)
    if directory in {job.directory_id for job in authority.other_jobs}:
        raise Refusal("registration_inventory_invalid")
    expected = {job.reference: job for job in authority.other_jobs}
    seen: set[str] = set()
    current: dict[str, object] | None = None
    for item in raw:
        info = _record(item)
        reference = _hash(info.get("hash"))
        if reference in seen:
            raise Refusal("registration_inventory_invalid")
        seen.add(reference)
        if reference == binding.reference:
            if require_absent:
                raise Refusal("registration_slot_occupied")
            # Metadata may still be arriving; no positive result can escape until complete.
            observed_name = filename
            if (
                filename == "payload"
                and directory == binding.attempt_id
                and info.get("content_path")
                == "/data/" + directory + "/" + binding.source_name
            ):
                observed_name = binding.source_name
            observed_directory = directory
            if pending_directory_id is not None:
                _uuid(pending_directory_id)
                if info.get("save_path") in (
                    "/data/" + pending_directory_id,
                    "/data/" + pending_directory_id + "/",
                ) and info.get("content_path") in (
                    "/data/" + pending_directory_id + "/payload",
                    "/data/" + pending_directory_id,
                    "/data/" + pending_directory_id + "/",
                ):
                    observed_directory = pending_directory_id
                    observed_name = "payload"
            _headers(
                info, reference, binding.attempt_id, observed_directory, observed_name
            )
            current = info
        else:
            known = expected.get(reference)
            if known is None:
                raise Refusal("registration_foreign_job")
            if info.get("content_path") != "/data/" + known.directory_id + "/payload":
                raise Refusal("registration_inventory_invalid")
            _headers(info, reference, known.attempt_id, known.directory_id, "payload")
            if info.get("has_metadata") is not True:
                raise Refusal("registration_inventory_invalid")
    if seen - {binding.reference} != set(expected):
        raise Refusal("registration_inventory_changed")
    return current


def _archive_projection(
    binding: DispatchBinding,
    filename: str,
    files: object,
    hashes: object,
    states: object,
    piece_size: int,
    total: int,
    selecting: bool,
) -> tuple[list[int], list[str], list[int], int]:
    """Project the NoSubfolder client view onto the exact aligned, admitted MP4."""
    if (
        not binding.source_name.endswith(".mp4")
        or not isinstance(files, list)
        or not 2 <= len(files) <= 512
        or not isinstance(hashes, list)
        or not isinstance(states, list)
        or len(states) != len(hashes)
        or len(hashes) != (total + piece_size - 1) // piece_size
        or len(hashes) > MAX_PIECES
    ):
        raise Refusal("registration_archive_invalid")
    names: set[str] = set()
    ids: set[int] = set()
    unwanted: list[int] = []
    selected: tuple[int, int] | None = None
    ranges: list[tuple[int, int]] = []
    for raw in files:
        row = _record(raw)
        name = row.get("name")
        index = _integer(row.get("index"), 0, 65535)
        priority = _integer(row.get("priority"), 0, 7)
        span = row.get("piece_range")
        size = _integer(row.get("size"), 1)
        if (
            not isinstance(name, str)
            or not name
            or name in (".", "..")
            or name in names
            or any(c in "/\\:" or ord(c) < 32 for c in name)
            or index in ids
            or not isinstance(span, list)
            or len(span) != 2
        ):
            raise Refusal("registration_archive_file")
        names.add(name)
        ids.add(index)
        start = _integer(span[0], 0, len(hashes) - 1)
        end = _integer(span[1], start, len(hashes) - 1)
        if (size + piece_size - 1) // piece_size != end - start + 1:
            raise Refusal("registration_archive_range")
        ranges.append((start, end))
        if name == filename:
            if size != binding.expected_bytes or priority != 1:
                raise Refusal("registration_archive_target")
            selected = (start, end)
        else:
            if (
                name in (binding.source_name, "payload")
                or priority != (1 if selecting else 0)
                or _quantity(row.get("progress")) != 0
            ):
                raise Refusal("registration_archive_priority")
            unwanted.append(index)
    # Every piece belongs to exactly one visible file, including its trailing pad.
    cursor = 0
    for start, end in sorted(ranges):
        if start != cursor:
            raise Refusal("registration_archive_range")
        cursor = end + 1
    if selected is None or cursor != len(hashes):
        raise Refusal("registration_archive_range")
    first, last = selected
    for i, state in enumerate(states):
        if (
            type(state) is not int
            or state not in (0, 1, 2)
            or (state and not first <= i <= last)
        ):
            raise Refusal("registration_archive_progress")
    padding = (
        min(total, (last + 1) * piece_size)
        - first * piece_size
        - binding.expected_bytes
    )
    if padding not in (0, (-binding.expected_bytes) % piece_size):
        raise Refusal("registration_archive_padding")
    return sorted(unwanted), hashes[first : last + 1], states[first : last + 1], padding


def _client_bytes(
    binding: DispatchBinding,
    authority: RegistrationAuthority,
    info: dict[str, object],
    properties: object,
    files: object,
    hashes: object,
    states: object,
    filename: str,
    observed: int,
    directory_id: str | None = None,
    *,
    stopped_empty: bool = True,
    exclusions: list[int] | None = None,
) -> bytes:
    props = _record(properties)
    directory = binding.attempt_id if directory_id is None else directory_id
    _uuid(directory)
    root = "/data/" + directory
    if (
        info.get("has_metadata") is not True
        or info.get("state")
        not in (
            ("stoppedDL", "stoppedUP")
            if stopped_empty
            else (
                "stoppedDL",
                "stoppedUP",
                "downloading",
                "stalledDL",
                "uploading",
                "stalledUP",
                "error",
                "missingFiles",
            )
        )
        or type(info.get("seq_dl")) is not bool
        or (stopped_empty and info.get("seq_dl") is not True)
    ):
        raise Refusal("registration_not_stopped")
    padding = 0
    if info.get("content_path") in (root, root + "/"):
        total = _integer(info.get("total_size"), 1)
        if _integer(props.get("total_size"), 1) != total:
            raise Refusal("registration_size_mismatch")
        blocked, hashes, states, padding = _archive_projection(
            binding,
            filename,
            files,
            hashes,
            states,
            _integer(props.get("piece_size"), 1, MAX_PIECE_BYTES),
            total,
            exclusions is not None,
        )
        if exclusions is not None:
            exclusions.extend(blocked)
        # Expose only the selected logical file to the existing playback contract.
        info = {
            **info,
            "content_path": root + "/" + filename,
            "total_size": binding.expected_bytes,
        }
        props = {**props, "total_size": binding.expected_bytes}
        files = [{"name": filename, "size": binding.expected_bytes, "index": 0}]
    if (
        props.get("save_path") not in (root, root + "/")
        or _integer(props.get("total_size"), 1) != binding.expected_bytes
        or _integer(info.get("total_size"), 1) != binding.expected_bytes
    ):
        raise Refusal("registration_size_mismatch")
    for value in (
        info.get("downloaded"),
        info.get("completed"),
        info.get("progress"),
        props.get("total_downloaded"),
    ):
        if _quantity(value) != 0 and stopped_empty:
            raise Refusal("registration_payload_progress")
    if not stopped_empty and (
        _integer(info.get("completed"), 0) > binding.expected_bytes
        or not 0 <= _quantity(info.get("progress")) <= 1
    ):
        raise Refusal("registration_payload_progress")
    if _integer(info.get("dl_limit"), -1) != _integer(props.get("dl_limit"), -1):
        raise Refusal("registration_rate_mismatch")
    # Preserve the stop path even if a running client lost its upload limit.
    upload_confirmed = all(
        type(row.get("up_limit")) is int
        and row["up_limit"] == PEER_UPLOAD_BYTES_PER_SECOND
        for row in (info, props)
    )
    if stopped_empty and not upload_confirmed:
        raise Refusal("registration_upload_limit_unconfirmed")
    if not isinstance(files, list) or len(files) != 1:
        raise Refusal("registration_files_invalid")
    file = _record(files[0])
    if (
        _integer(file.get("index"), 0) != 0
        or file.get("name") != filename
        or _integer(file.get("size"), 1) != binding.expected_bytes
    ):
        raise Refusal("registration_files_invalid")
    piece_size = _integer(props.get("piece_size"), 1, MAX_PIECE_BYTES)
    if (
        not isinstance(hashes, list)
        or not 1 <= len(hashes) <= MAX_PIECES
        or len(hashes) != (binding.expected_bytes + piece_size - 1) // piece_size
    ):
        raise Refusal("registration_layout_invalid")
    piece_hashes = [_hash(value) for value in hashes]
    fingerprint = hashlib.sha256(
        json.dumps(
            [binding.expected_bytes, piece_size, piece_hashes]
            + ([padding] if padding else []),
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    if fingerprint != binding.layout_fingerprint:
        raise Refusal("registration_layout_mismatch")
    if (
        not isinstance(states, list)
        or len(states) != len(hashes)
        or any(
            type(value) is not int
            or value not in ((0,) if stopped_empty else (0, 1, 2))
            for value in states
        )
    ):
        raise Refusal("registration_payload_progress")
    keys = (
        "hash",
        "infohash_v1",
        "infohash_v2",
        "has_metadata",
        "content_path",
        "save_path",
        "auto_tmm",
        "force_start",
        "seq_dl",
        "total_size",
        "state",
        "dl_limit",
        "tags",
        "downloaded",
        "completed",
        "progress",
    )
    clean_info = {key: info[key] for key in keys}
    clean_properties = {
        key: props[key]
        for key in (
            "save_path",
            "total_size",
            "piece_size",
            "dl_limit",
            "total_downloaded",
        )
    }
    if padding:
        clean_properties["tailPaddingBytes"] = padding
    return _encode(
        {
            "authority": {
                "installationId": binding.installation_id,
                "clientId": binding.client_id,
                "namespaceId": binding.namespace_id,
                "storageId": binding.storage_id,
                "observedAtMs": observed,
                "vpnReady": authority.vpn_ready,
                "ratePolicyEnforced": authority.rate_policy_enforced
                and upload_confirmed,
            },
            "info": [clean_info],
            "properties": clean_properties,
            "files": [{"index": 0, "name": filename, "size": binding.expected_bytes}],
            "pieceHashes": piece_hashes,
            "pieceStates": list(states),
        }
    )


class StoppedRegistrationController:
    """Compose existing operator primitives; no listener, automatic startup or proof defaults."""

    def __init__(
        self,
        root: Path,
        authority: Callable[[DispatchBinding], RegistrationAuthority],
        password: Callable[[], str],
        *,
        execute: Executor = bounded_exchange,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._root = root.absolute()
        self._authority_provider = authority
        self._password = password
        self._execute = execute
        self._now = now
        self._monotonic = monotonic
        self._sleep = sleep
        self._journal = DispatchJournal(
            root, lambda binding: self._authority(binding) is not None, now
        )

    @property
    def installation_root(self) -> Path:
        return self._root

    def _authority(self, binding: DispatchBinding) -> RegistrationAuthority:
        binding.validate()
        proof = self._authority_provider(binding)
        if not isinstance(proof, RegistrationAuthority) or proof.binding != binding:
            raise Refusal("registration_authority_invalid")
        _fresh(proof.observed_at_ms, self._now())
        if any(
            value is not True
            for value in (
                proof.vpn_ready,
                proof.rate_policy_enforced,
                proof.payload_writes_blocked,
                proof.source_policy_enforced,
                proof.credentials_current,
            )
        ):
            raise Refusal("registration_authority_unqualified")
        if (
            type(proof.other_jobs) is not tuple
            or len(proof.other_jobs) > MAX_OTHER_JOBS
        ):
            raise Refusal("registration_inventory_invalid")
        references: set[str] = {binding.reference}
        attempts: set[str] = {binding.attempt_id}
        directories: set[str] = {binding.attempt_id}
        for job in proof.other_jobs:
            if not isinstance(job, KnownRegistrationJob):
                raise Refusal("registration_inventory_invalid")
            _hash(job.reference)
            _uuid(job.attempt_id)
            _uuid(job.directory_id)
            if (
                job.reference in references
                or job.attempt_id in attempts
                or job.directory_id in directories
            ):
                raise Refusal("registration_inventory_invalid")
            references.add(job.reference)
            attempts.add(job.attempt_id)
            directories.add(job.directory_id)
        return proof

    def authority_locked(self, binding: DispatchBinding) -> RegistrationAuthority:
        """Revalidate complete local registration facts under the caller-held lifecycle lock."""
        return self._authority(binding)

    def _client(self, binding: DispatchBinding) -> PrivateClientSession:
        return PrivateClientSession(
            binding.client_id,
            lambda: self._authority(binding) is not None,
            execute=self._execute,
        )

    def _budget(self, deadline: float) -> None:
        if self._monotonic() >= deadline:
            raise Refusal("registration_operation_timeout")

    def _read(
        self, client: PrivateClientSession, operation: ReadOperation, deadline: float
    ) -> object:
        self._budget(deadline)
        result = client.read(operation)
        self._budget(deadline)
        return result

    def _collect(
        self,
        binding: DispatchBinding,
        client: PrivateClientSession,
        filename: str,
        deadline: float,
        directory_id: str | None = None,
        pending_directory_id: str | None = None,
        exclusions: list[int] | None = None,
    ) -> StoppedRegistrationObservation | None:
        directory = binding.attempt_id if directory_id is None else directory_id
        _uuid(directory)
        started = self._monotonic()
        first = self._authority(binding)
        _preferences(self._read(client, "preferences", deadline))
        current = _inventory(
            binding,
            first,
            self._read(client, "torrents", deadline),
            filename,
            False,
            directory,
            pending_directory_id,
        )
        if current is None:
            return None
        transient = ("checkingResumeData", "checkingDL", "checkingUP") + (
            ("moving",) if pending_directory_id is not None else ()
        )
        if pending_directory_id is not None and any(
            type(current.get(key)) not in (int, float) or current.get(key) != 0
            for key in ("downloaded", "completed", "progress")
        ):
            raise Refusal("registration_payload_progress")
        if current.get("has_metadata") is not True or current.get("state") in transient:
            return None
        if current.get("state") not in ("stoppedDL", "stoppedUP"):
            raise Refusal("registration_not_stopped")
        if current.get("content_path") not in (
            "/data/" + directory + "/" + filename,
            "/data/" + directory,
            "/data/" + directory + "/",
        ):
            return None
        values: list[object] = []
        operations: tuple[ReadOperation, ...] = (
            "properties",
            "files",
            "piece_hashes",
            "piece_states",
        )
        for operation in operations:
            self._budget(deadline)
            values.append(client.read(operation, binding.reference))
            self._budget(deadline)
        current = _inventory(
            binding,
            first,
            self._read(client, "torrents", deadline),
            filename,
            False,
            directory,
            pending_directory_id,
        )
        if (
            current is not None
            and pending_directory_id is not None
            and any(
                type(current.get(key)) not in (int, float) or current.get(key) != 0
                for key in ("downloaded", "completed", "progress")
            )
        ):
            raise Refusal("registration_payload_progress")
        if (
            current is None
            or current.get("has_metadata") is not True
            or current.get("state") in transient
        ):
            return None
        if current.get("state") not in ("stoppedDL", "stoppedUP"):
            raise Refusal("registration_not_stopped")
        if current.get("content_path") not in (
            "/data/" + directory + "/" + filename,
            "/data/" + directory,
            "/data/" + directory + "/",
        ):
            return None
        last = self._authority(binding)
        if last.other_jobs != first.other_jobs or self._monotonic() - started > 5:
            raise Refusal("registration_snapshot_changed")
        observed = min(first.observed_at_ms, last.observed_at_ms)
        _fresh(observed, self._now())
        payload = _client_bytes(
            binding,
            last,
            current,
            values[0],
            values[1],
            values[2],
            values[3],
            filename,
            observed,
            directory,
            exclusions=exclusions,
        )
        return StoppedRegistrationObservation(binding, observed, payload)

    def observe_stopped_locked(
        self,
        binding: DispatchBinding,
        directory_id: str,
        *,
        pending_directory_id: str | None = None,
    ) -> StoppedRegistrationObservation:
        """Read exact zero-progress stopped state at an authorized fixed directory under a held lock.

        This grants no dispatcher finality, cache ownership, relocation or transfer start.
        The caller must independently verify operator dispatch history and generation policy.
        """
        _uuid(directory_id)
        if pending_directory_id is not None and (
            pending_directory_id != binding.attempt_id
            or directory_id == binding.attempt_id
        ):
            raise Refusal("registration_inventory_invalid")
        client = self._client(binding)
        deadline = self._monotonic() + 20
        try:
            client.login(self._password())
            for attempt in range(5):
                result = self._collect(
                    binding,
                    client,
                    "payload",
                    deadline,
                    directory_id,
                    pending_directory_id,
                )
                if result is not None:
                    self._budget(deadline)
                    _fresh(result.observed_at_ms, self._now())
                    return result
                if pending_directory_id is None or attempt == 4:
                    break
                self._budget(deadline)
                self._sleep(0.1)
            raise Refusal("registration_readback_unconfirmed")
        finally:
            client.close()

    def _wait(
        self,
        binding: DispatchBinding,
        client: PrivateClientSession,
        filename: str,
        deadline: float,
        exclusions: list[int] | None = None,
    ) -> StoppedRegistrationObservation:
        for attempt in range(5):
            result = self._collect(
                binding, client, filename, deadline, exclusions=exclusions
            )
            if result is not None:
                return result
            if attempt < 4:
                self._budget(deadline)
                self._sleep(0.1)
        raise Refusal("registration_readback_unconfirmed")

    def register(
        self, binding: DispatchBinding, metainfo: bytes, permit: Callable[[], bool]
    ) -> bytes | None:
        """Register once and return only newly observed private proof; no cache/start grant."""
        binding.validate()
        if (
            type(metainfo) is not bytes
            or not 1 <= len(metainfo) <= MAX_METAINFO
            or hashlib.sha256(metainfo).hexdigest() != binding.metainfo_digest
        ):
            raise Refusal("registration_metainfo_mismatch")
        client = self._client(binding)
        deadline = self._monotonic() + 20

        def write(lease: RegistrationDispatch) -> None:
            self._budget(deadline)
            client.login(self._password())
            self._budget(deadline)
            proof = self._authority(binding)
            _preferences(self._read(client, "preferences", deadline))
            _inventory(
                binding,
                proof,
                self._read(client, "torrents", deadline),
                binding.source_name,
                True,
            )
            lease.add(client, metainfo)
            if binding.source_name != "payload":
                exclusions: list[int] = []
                self._wait(binding, client, binding.source_name, deadline, exclusions)
                if exclusions:
                    self._budget(deadline)
                    lease.exclude(client, tuple(exclusions))
                    self._wait(binding, client, binding.source_name, deadline)
                lease.rename(client)

        try:
            self._journal.dispatch(
                binding,
                write,
                lambda: self._wait(binding, client, "payload", deadline) is not None,
                permit=permit,
            )
        finally:
            client.close()
        return self.observe(binding)

    def observe(self, binding: DispatchBinding) -> bytes | None:
        """Observe an existing complete dispatch under its lock; never add or rename on lookup."""
        client = self._client(binding)
        deadline = self._monotonic() + 20
        found: list[StoppedRegistrationObservation] = []

        def readback() -> bool:
            self._budget(deadline)
            client.login(self._password())
            self._budget(deadline)
            found.append(self._wait(binding, client, "payload", deadline))
            return True

        try:
            receipt = self._journal.receipt(binding, readback)
            if receipt is None:
                return None
            if len(found) != 1:
                raise Refusal("registration_readback_unconfirmed")
            return found[0].transport_packet(receipt, self._now())
        finally:
            client.close()
