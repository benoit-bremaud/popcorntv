"""Exercise composed stopped registration; only the private HTTP boundary is doubled."""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from retrieval_config import Refusal, write_private
from retrieval_dispatch import (
    DispatchBinding,
    DispatchJournal,
    initialize_dispatch_journal,
)
from retrieval_registration import (
    KnownRegistrationJob,
    RegistrationAuthority,
    StoppedRegistrationController,
)


class Fixture:
    """Use actual session parsing, wire receipts, lock and SQLite without any live client."""

    def __init__(self, base: Path, source_name: str = "movie.mp4") -> None:
        self.root = base / "retrieval"
        self.root.mkdir(mode=0o700)
        write_private(self.root / ".lock", "")
        installation, storage = secrets.token_hex(8), str(uuid4())
        write_private(
            self.root / "installation.json",
            json.dumps(
                {
                    "version": 2,
                    "identity": installation,
                    "storage_uuid": storage,
                    "wireguard_sha256": "a" * 64,
                    "subnet": "10.231.251.0/24",
                }
            ),
        )
        # Upstream metainfo admission is a separate boundary; this fixture binds its bytes.
        self.blob = b"already admitted synthetic bytes\x00\n"
        self.hashes = [hashlib.sha1(b"film").hexdigest()]
        layout = hashlib.sha256(
            json.dumps([4, 4, self.hashes], separators=(",", ":")).encode()
        ).hexdigest()
        self.binding = DispatchBinding(
            installation,
            "b" * 64,
            "net:[1234]",
            storage,
            str(uuid4()),
            "private-source",
            source_name,
            "c" * 40,
            layout,
            hashlib.sha256(self.blob).hexdigest(),
            4,
        )
        self.now = 1_000_000
        self.elapsed = 0.0
        self.authority = RegistrationAuthority(
            self.binding, self.now, True, True, True, True, True, ()
        )
        self.info: list[dict[str, object]] = []
        self.properties: dict[str, object] = {
            "save_path": "/data/" + self.binding.attempt_id,
            "total_size": 4,
            "piece_size": 4,
            "dl_limit": 1,
            "up_limit": 16384,
            "total_downloaded": 0,
        }
        self.files: list[dict[str, object]] = [
            {"index": 0, "name": source_name, "size": 4}
        ]
        self.states = [0]
        self.preferences: dict[str, object] = {
            "dht": False,
            "pex": False,
            "lsd": False,
            "upnp": False,
            "bypass_local_auth": False,
            "current_network_interface": "tun0",
        }
        self.cookie = secrets.token_urlsafe(24)
        self.calls: list[str] = []
        self.after_add: Callable[[], None] = lambda: None
        self.after_read: Callable[[str], None] = lambda _operation: None
        self.fail_add = False
        self.delayed_name = False
        self.rename_pending = False
        self.add_row = self.row(
            self.binding.reference, self.binding.attempt_id, source_name
        )
        initialize_dispatch_journal(self.root, lambda: True)
        self.journal = DispatchJournal(
            self.root, lambda _binding: True, lambda: self.now
        )
        self.controller = StoppedRegistrationController(
            self.root,
            lambda _binding: self.authority,
            lambda: secrets.token_urlsafe(24),
            execute=self.exchange,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
            sleep=self.sleep,
        )

    def row(self, reference: str, attempt: str, filename: str) -> dict[str, object]:
        return {
            "hash": reference,
            "infohash_v1": reference,
            "infohash_v2": "",
            "has_metadata": True,
            "save_path": "/data/" + attempt,
            "content_path": "/data/" + attempt + "/" + filename,
            "tags": "pctv-attempt-" + attempt,
            "auto_tmm": False,
            "force_start": False,
            "seq_dl": True,
            "state": "stoppedDL",
            "total_size": 4,
            "dl_limit": 1,
            "up_limit": 16384,
            "downloaded": 0,
            "completed": 0,
            "progress": 0,
            "untrusted_extra": "discard",
        }

    def sleep(self, seconds: float) -> None:
        self.elapsed += seconds
        if self.rename_pending:
            self.rename_pending = False
            self.rename()

    def rename(self) -> None:
        if len(self.files) == 1:
            self.add_row["content_path"] = (
                "/data/" + self.binding.attempt_id + "/payload"
            )
        self.files[0]["name"] = "payload"

    def exchange(self, args: list[str], data: bytes, _limit: int) -> bytes:
        if "/usr/local/bin/client-upload-guard" in args:
            self.calls.append("add")
            assert args[-1] == self.binding.attempt_id
            assert data == b"SID=" + self.cookie.encode() + b"\n" + self.blob
            self.info.append(self.add_row)
            self.after_add()
            if self.fail_add:
                raise Refusal("client_exchange_unconfirmed")
            return b"HTTP/1.1 200 OK\r\n\r\nOk."
        config = data.decode()
        if "/auth/login" in config:
            self.calls.append("login")
            return (
                b"HTTP/1.1 200 OK\r\nSet-Cookie: SID="
                + self.cookie.encode()
                + b"; HttpOnly\r\n\r\nOk."
            )
        if "/filePrio" in config:
            self.calls.append("exclude")
            assert (
                'data = "hash=' + self.binding.reference + '&id=2%7C9&priority=0"'
                in config
            )
            for row in self.files[1:]:
                row["priority"] = 0
            self.after_read("exclude")
            return b"HTTP/1.1 200 OK\r\n\r\n"
        if "/renameFile" in config:
            self.calls.append("rename")
            if self.delayed_name:
                self.rename_pending = True
            else:
                self.rename()
            return b"HTTP/1.1 200 OK\r\n\r\nOk."
        operation = config.split("/api/v2/", 1)[1].split('"', 1)[0].split("?", 1)[0]
        self.calls.append(operation)
        responses: dict[str, object] = {
            "app/preferences": self.preferences,
            "torrents/info": self.info,
            "torrents/properties": self.properties,
            "torrents/files": self.files,
            "torrents/pieceHashes": self.hashes,
            "torrents/pieceStates": self.states,
        }
        body = json.dumps(responses[operation]).encode()
        self.after_read(operation)
        return b"HTTP/1.1 200 OK\r\n\r\n" + body

    def register(self) -> bytes | None:
        return self.controller.register(self.binding, self.blob, lambda: True)


def test_complete_registration_emits_fresh_sanitized_packet_without_replaying(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    packet = h.register()
    assert packet is not None
    result = json.loads(packet)
    assert result["proof"] == {
        "installationId": h.binding.installation_id,
        "clientId": h.binding.client_id,
        "namespaceId": h.binding.namespace_id,
        "storageId": h.binding.storage_id,
        "attemptId": h.binding.attempt_id,
        "observedAtMs": h.now,
        "payloadWritesBlocked": True,
        "dispatcherFinal": True,
        "sourcePolicyEnforced": True,
    }
    assert result["client"]["files"] == [{"index": 0, "name": "payload", "size": 4}]
    assert result["client"]["pieceStates"] == [0]
    assert b"untrusted_extra" not in packet
    assert h.cookie.encode() not in packet
    assert h.journal.pending() is None
    assert h.register() == packet
    assert h.calls.count("add") == h.calls.count("rename") == 1
    h.add_row["downloaded"] = 1
    assert result["client"]["info"][0]["downloaded"] == 0
    with pytest.raises(Refusal, match="payload_progress"):
        h.controller.observe(h.binding)


def test_payload_basename_needs_no_rename(tmp_path: Path) -> None:
    h = Fixture(tmp_path, "payload")
    assert h.register() is not None
    assert "rename" not in h.calls


def test_pending_or_absent_dispatch_does_not_even_log_in(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    assert h.controller.observe(h.binding) is None
    assert h.calls == []
    h.fail_add = True
    with pytest.raises(Refusal, match="exchange_unconfirmed"):
        h.register()
    assert h.journal.pending() == h.binding
    before = len(h.calls)
    assert h.controller.observe(h.binding) is None
    with pytest.raises(Refusal, match="recovery_required"):
        h.register()
    assert len(h.calls) == before


@pytest.mark.parametrize(
    "field",
    [
        "vpn_ready",
        "rate_policy_enforced",
        "payload_writes_blocked",
        "source_policy_enforced",
        "credentials_current",
        "observed_at_ms",
        "binding",
    ],
)
def test_local_authority_is_mandatory_before_contact(
    tmp_path: Path, field: str
) -> None:
    h = Fixture(tmp_path)
    h.authority = replace(
        h.authority,
        vpn_ready=False if field == "vpn_ready" else h.authority.vpn_ready,
        rate_policy_enforced=False
        if field == "rate_policy_enforced"
        else h.authority.rate_policy_enforced,
        payload_writes_blocked=False
        if field == "payload_writes_blocked"
        else h.authority.payload_writes_blocked,
        source_policy_enforced=False
        if field == "source_policy_enforced"
        else h.authority.source_policy_enforced,
        credentials_current=False
        if field == "credentials_current"
        else h.authority.credentials_current,
        observed_at_ms=h.now - 5001
        if field == "observed_at_ms"
        else h.authority.observed_at_ms,
        binding=replace(h.binding, client_id="e" * 64)
        if field == "binding"
        else h.authority.binding,
    )
    with pytest.raises(Refusal, match="authority"):
        h.register()
    assert h.calls == []
    assert h.journal.pending() is None


def test_wrong_metainfo_cannot_create_a_pending_fence(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    with pytest.raises(Refusal, match="metainfo_mismatch"):
        h.controller.register(h.binding, h.blob + b"x", lambda: True)
    assert h.calls == []
    assert h.journal.pending() is None


@pytest.mark.parametrize(
    "kind",
    [
        "duplicate-reference",
        "duplicate-attempt",
        "duplicate-directory",
        "malformed-reference",
        "malformed-directory",
    ],
)
def test_invalid_local_job_map_is_not_trusted(tmp_path: Path, kind: str) -> None:
    h = Fixture(tmp_path)
    job = KnownRegistrationJob("e" * 40, str(uuid4()), str(uuid4()))
    if kind == "duplicate-reference":
        job = replace(job, reference=h.binding.reference)
    elif kind == "duplicate-attempt":
        job = replace(job, attempt_id=h.binding.attempt_id)
    elif kind == "duplicate-directory":
        job = replace(job, directory_id=h.binding.attempt_id)
    elif kind == "malformed-reference":
        job = replace(job, reference="not-a-reference")
    else:
        job = replace(job, directory_id="not-a-directory")
    h.authority = replace(h.authority, other_jobs=(job,))
    with pytest.raises(Refusal, match="inventory|snapshot"):
        h.register()
    assert h.calls == []
    assert h.journal.pending() is None


def test_checking_metadata_polling_is_bounded_and_never_renames(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.add_row["state"] = "checkingResumeData"
    with pytest.raises(Refusal, match="readback_unconfirmed"):
        h.register()
    assert (
        h.calls.count("torrents/info") == 6
    )  # Preflight and five bounded observations.
    assert "rename" not in h.calls
    assert h.journal.pending() == h.binding


def test_overall_operation_deadline_prevents_upload(tmp_path: Path) -> None:
    h = Fixture(tmp_path)

    def delay(_operation: str) -> None:
        h.elapsed += 20

    h.after_read = delay
    with pytest.raises(Refusal, match="operation_timeout"):
        h.register()
    assert "add" not in h.calls
    assert h.journal.pending() == h.binding


@pytest.mark.parametrize("kind", ["foreign", "missing", "duplicate", "remapped"])
def test_unreconciled_inventory_refuses_before_add(tmp_path: Path, kind: str) -> None:
    h = Fixture(tmp_path)
    other = KnownRegistrationJob("e" * 40, str(uuid4()), str(uuid4()))
    row = h.row(other.reference, other.attempt_id, "payload")
    row["save_path"] = "/data/" + other.directory_id
    row["content_path"] = "/data/" + other.directory_id + "/payload"
    h.authority = replace(h.authority, other_jobs=(other,))
    h.info = [row]
    if kind == "foreign":
        h.authority = replace(h.authority, other_jobs=())
    elif kind == "missing":
        h.info = []
    elif kind == "duplicate":
        h.info.append(dict(row))
    else:
        row["content_path"] = "/data/" + str(uuid4()) + "/payload"
    with pytest.raises(Refusal, match="foreign_job|inventory"):
        h.register()
    assert "add" not in h.calls
    assert h.journal.pending() == h.binding


def test_known_other_job_and_delayed_rename_are_reconciled_without_duplicate_write(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    other = KnownRegistrationJob("e" * 40, str(uuid4()), str(uuid4()))
    row = h.row(other.reference, other.attempt_id, "payload")
    row.update(
        save_path="/data/" + other.directory_id,
        content_path="/data/" + other.directory_id + "/payload",
    )
    h.info = [row]
    h.authority = replace(h.authority, other_jobs=(other,))
    h.delayed_name = True
    assert h.register() is not None
    assert h.elapsed == 0.1
    assert h.calls.count("add") == h.calls.count("rename") == 1


@pytest.mark.parametrize(
    "kind",
    ["active", "size", "file", "layout", "piece-state", "counter", "rate", "policy"],
)
def test_positive_http_receipt_cannot_override_invalid_stopped_readback(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    if kind == "active":
        h.add_row["state"] = "downloading"
    elif kind == "size":
        h.properties["total_size"] = 5
    elif kind == "file":
        h.files.append({"index": 1, "name": "hidden", "size": 1})
    elif kind == "layout":
        h.hashes = ["e" * 40]
    elif kind == "piece-state":
        h.states = [2]
    elif kind == "counter":
        h.properties["total_downloaded"] = 1
    elif kind == "rate":
        h.properties["dl_limit"] = 2
    else:
        h.after_add = lambda: h.preferences.update(dht=True)
    with pytest.raises(Refusal):
        h.register()
    assert h.calls.count("add") == 1
    assert "rename" not in h.calls
    assert h.journal.pending() == h.binding


def test_second_inventory_read_catches_change_during_collection(tmp_path: Path) -> None:
    h = Fixture(tmp_path)

    def change(operation: str) -> None:
        if operation == "torrents/pieceStates":
            h.add_row["state"] = "downloading"

    h.after_read = change
    with pytest.raises(Refusal, match="not_stopped"):
        h.register()
    assert "rename" not in h.calls
    assert h.journal.pending() == h.binding


def test_slow_readback_never_issues_fresh_proof(tmp_path: Path) -> None:
    h = Fixture(tmp_path)

    def delay(operation: str) -> None:
        if operation == "torrents/pieceStates":
            h.elapsed += 5.001

    h.after_read = delay
    with pytest.raises(Refusal, match="snapshot_changed"):
        h.register()
    assert h.journal.pending() == h.binding


def test_authority_loss_during_readback_leaves_dispatch_unresolved(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)

    def revoke(operation: str) -> None:
        if operation == "torrents/pieceStates":
            h.authority = replace(h.authority, payload_writes_blocked=False)

    h.after_read = revoke
    with pytest.raises(Refusal, match="authority"):
        h.register()
    assert h.journal.pending() == h.binding


def archive_fixture(tmp_path: Path) -> Fixture:
    h = Fixture(tmp_path)
    h.add_row.update(total_size=12, content_path=h.properties["save_path"])
    h.properties["total_size"] = 12
    h.files = [
        {
            "name": name,
            "size": 4,
            "priority": 1,
            "progress": 0,
            "piece_range": [piece, piece],
            "index": index,
        }
        for name, index, piece in [
            ("movie.mp4", 6, 1),
            ("sound.mp3", 9, 2),
            ("low.mp4", 2, 0),
        ]
    ]
    h.hashes = ["a" * 40, *h.hashes, "b" * 40]
    h.states = [0, 0, 0]
    return h


def test_archive_excludes_siblings_once_then_rechecks_at_each_observation(
    tmp_path: Path,
) -> None:
    h = archive_fixture(tmp_path)
    packet = h.register()
    assert packet
    snap = json.loads(packet)["client"]
    assert snap["pieceHashes"] == h.hashes[1:2]
    assert snap["pieceStates"] == [0]
    assert snap["info"][0]["total_size"] == 4
    assert [row["priority"] for row in h.files] == [1, 0, 0]
    assert h.register() == packet
    assert [c for c in h.calls if c in ("add", "rename", "exclude")] == [
        "add",
        "exclude",
        "rename",
    ]
    h.files[2]["priority"] = 1
    with pytest.raises(Refusal):
        h.controller.observe(h.binding)


@pytest.mark.parametrize(
    "case",
    [
        "duplicate",
        "overlap",
        "changed_hash",
        "running",
        "readback",
        "progress",
        "missing",
        "path",
    ],
)
def test_archive_refuses_unconfirmed_selection_before_rename(
    tmp_path: Path, case: str
) -> None:
    h = archive_fixture(tmp_path)
    if case == "duplicate":
        h.files[1]["index"] = 6
    elif case == "overlap":
        h.files[1]["piece_range"] = [1, 1]
    elif case == "changed_hash":
        h.hashes[1] = "a" * 40
    elif case == "running":
        h.add_row["state"] = "downloading"
    elif case == "readback":

        def reset(op: str) -> None:
            if op == "exclude":
                h.files[2]["priority"] = 1

        h.after_read = reset
    elif case == "progress":
        h.files[2]["progress"] = 0.2
    elif case == "missing":
        h.files[0]["name"] = "another.mp4"
    else:
        h.files[1]["name"] = "../outside"
    with pytest.raises(Refusal):
        h.register()
    assert "rename" not in h.calls
    assert h.calls.count("exclude") == int(case == "readback")


def test_archive_padded_terminal_piece_is_bound_to_the_file(tmp_path: Path) -> None:
    h = archive_fixture(tmp_path)
    layout = hashlib.sha256(
        json.dumps([3, 4, h.hashes[1:2], 1], separators=(",", ":")).encode()
    ).hexdigest()
    h.binding = replace(h.binding, expected_bytes=3, layout_fingerprint=layout)
    h.authority = replace(h.authority, binding=h.binding)
    h.files[0]["size"] = 3
    packet = h.register()
    assert packet
    snap = json.loads(packet)["client"]
    assert snap["properties"]["tailPaddingBytes"] == 1
    assert snap["files"][0]["size"] == 3
    h.files.pop()
    with pytest.raises(Refusal):
        h.controller.observe(h.binding)


@pytest.mark.parametrize("case", ["missing", "unlimited", "both_changed"])
def test_stopped_registration_requires_peer_upload_budget(
    tmp_path: Path, case: str
) -> None:
    h = Fixture(tmp_path)
    if case == "missing":
        del h.add_row["up_limit"]
    elif case == "unlimited":
        h.properties["up_limit"] = -1
    else:
        h.properties["up_limit"] = h.add_row["up_limit"] = 32768
    with pytest.raises(Refusal, match="registration_upload_limit_unconfirmed"):
        h.register()
    assert "rename" not in h.calls
