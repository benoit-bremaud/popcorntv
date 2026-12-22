"""Exercise native relocation/promotion with actual cache descriptors, plans and journals."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from retrieval_config import Refusal
from retrieval_control import NativeControlAuthority, NativeTransferController
from retrieval_native_preparation import NativePreparationBridge
from retrieval_native_socket import NativeControlService, NativeSocketCredential
from retrieval_source_pin import SourcePinInspector
from retrieval_writer import WriterLifecycle
from source_pin_fixture import source_pin_fixture
from test_retrieval_native_socket import decode, encode, mac
from test_retrieval_promotion import Fixture as PromotionFixture


class PreparationFixture(PromotionFixture):
    """Keep descriptor/SQL/controller work real; external client, helper and local policy are synthetic."""

    def __init__(self, base: Path, *, relocated: bool = False) -> None:
        super().__init__(base)
        self.source, self.app_database = source_pin_fixture(
            self.root, self.binding, self.destination, lambda: self.now
        )
        self.relocator = self.fresh_relocator(self.source)
        self.promoter = self.fresh_promoter(self.source)
        self.bridge = NativePreparationBridge(
            self.source, self.relocator, self.promoter
        )
        if not relocated:
            with closing(sqlite3.connect(self.root / "dispatch/state.sqlite3")) as db:
                db.execute("DELETE FROM relocations")
                db.commit()
            self.info[0]["save_path"] = "/data/" + self.binding.attempt_id
            self.info[0]["content_path"] = (
                "/data/" + self.binding.attempt_id + "/payload"
            )
            self.properties["save_path"] = "/data/" + self.binding.attempt_id
        self.calls.clear()

    def request(self, operation: str = "relocate") -> dict[str, object]:
        b, d = self.binding, self.destination
        return {
            "binding": {
                "attemptId": b.attempt_id,
                "backend": "qbittorrent",
                "expectedBytes": b.expected_bytes,
                "generationId": d.generation_id,
                "layoutFingerprint": b.layout_fingerprint,
                "sourceId": b.source_id,
                "upstreamReference": b.reference,
            },
            "client": {
                "clientId": b.client_id,
                "installationId": b.installation_id,
                "namespaceId": b.namespace_id,
                "storageId": b.storage_id,
            },
            "destination": {
                "device": str(d.device),
                "directoryInode": str(d.directory_inode),
                "inode": str(d.inode),
            },
            "issuedAtMs": self.now,
            "operation": operation,
            "rate": None,
            "requestId": str(uuid4()),
            "validUntilMs": self.now + 5000,
            "version": 3,
        }

    def update(self, sql: str) -> None:
        with closing(sqlite3.connect(self.app_database)) as db:
            db.execute(sql)
            db.commit()

    def service(self) -> NativeControlService:
        native = NativeTransferController(
            self.root,
            lambda _binding, _destination: NativeControlAuthority(
                replace(self.authority, payload_writes_blocked=not self.mounted),
                self.mounted,
                1000,
            ),
            lambda: "synthetic-password",
            lambda *_: True,
            source=self.source,
            execute=self.exchange,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
            sleep=self.sleep,
        )
        return NativeControlService(
            native,
            NativeSocketCredential(
                "retrieval-control-test", bytes(range(32)), self.now + 60_000
            ),
            WriterLifecycle(self.root, lambda _: False),
            now=lambda: self.now,
            preparation=self.bridge,
        )


def test_actual_two_transitions_and_completed_lookup_never_replay(
    tmp_path: Path,
) -> None:
    h = PreparationFixture(tmp_path)
    service = h.service()
    for operation in ("relocate", "promote", "relocate", "promote"):
        request = h.request(operation)
        raw = encode(request)
        result = decode(service.exchange(raw, mac(raw)), str(request["requestId"]), 3)
        assert result["kind"] == "preparation"
        assert result["snapshot"] == {
            "generationId": h.generation,
            "observedAtMs": h.now,
            "operation": operation,
        }
    assert h.state() == h.promotion_state() == "complete"
    assert h.calls.count("relocate") == 1
    assert len(h.helpers) == 1
    assert h.payload.read_bytes() == b""


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM retrieval_cache_pins",
        "DELETE FROM retrieval_cache_writers",
        "UPDATE retrieval_cache_runtime SET epoch='11111111-1111-4111-8111-111111111111'",
        "UPDATE preparation_attempts SET upstream_reference='different'",
        "UPDATE retrieval_registrations SET source_id='different'",
    ],
)
def test_changed_cache_source_or_barrier_blocks_both_transitions(
    tmp_path: Path, sql: str
) -> None:
    h = PreparationFixture(tmp_path)
    h.update(sql)
    request = h.request()
    with pytest.raises(Refusal):
        h.bridge.resolve(request)
    assert h.calls == []
    assert h.helpers == []
    assert h.state() is None


def test_pin_loss_during_relocation_prevents_completion_and_mount_change(
    tmp_path: Path,
) -> None:
    h = PreparationFixture(tmp_path)
    h.after_move = lambda: h.update("DELETE FROM retrieval_cache_pins")
    resolved = h.bridge.resolve(h.request())
    with pytest.raises(Refusal):
        h.bridge.apply("relocate", *resolved)
    assert h.state() == "started"
    assert h.promotion_state() is None
    assert h.helpers == []


def test_pin_loss_after_relocation_blocks_promotion(tmp_path: Path) -> None:
    h = PreparationFixture(tmp_path)
    h.bridge.apply("relocate", *h.bridge.resolve(h.request()))
    h.update("DELETE FROM retrieval_cache_pins")
    with pytest.raises(Refusal):
        h.bridge.apply("promote", h.binding, h.destination)
    assert h.helpers == []
    assert h.promotion_state() is None


def test_pin_loss_after_helper_keeps_promotion_uncertain(tmp_path: Path) -> None:
    h = PreparationFixture(tmp_path, relocated=True)
    h.after_helper = lambda: h.update("DELETE FROM retrieval_cache_pins")
    resolved = h.bridge.resolve(h.request("promote"))
    with pytest.raises(Refusal):
        h.bridge.apply("promote", *resolved)
    assert h.promotion_state() == "started"
    assert len(h.helpers) == 1
    with pytest.raises(Refusal):
        h.bridge.apply("promote", h.binding, h.destination)
    assert len(h.helpers) == 1


def test_physical_qualification_is_required_beside_actual_source_and_pin(
    tmp_path: Path,
) -> None:
    h = PreparationFixture(tmp_path, relocated=True)
    h.proof = replace(h.proof, physical_quota_qualified=False)
    resolved = h.bridge.resolve(h.request("promote"))
    with pytest.raises(Refusal):
        h.bridge.apply("promote", *resolved)
    assert h.helpers == []


def test_foreign_descriptor_selector_cannot_relocate(tmp_path: Path) -> None:
    h = PreparationFixture(tmp_path)
    request = h.request()
    request["destination"] = {
        "device": str(h.destination.device),
        "inode": "1",
        "directoryInode": str(h.destination.directory_inode),
    }
    with pytest.raises(Refusal):
        h.bridge.resolve(request)
    assert h.calls == []


def test_matching_paths_without_concrete_shared_inspection_are_not_a_bridge(
    tmp_path: Path,
) -> None:
    h = PreparationFixture(tmp_path)
    other = SourcePinInspector(h.root, h.app_database)
    with pytest.raises(Refusal, match="unqualified"):
        NativePreparationBridge(other, h.relocator, h.promoter)
