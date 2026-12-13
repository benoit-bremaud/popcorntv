"""Resolve native registration history and compose pinned relocation with guarded promotion."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import local_retrieval as runtime
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding, _decode_binding, operator_database
from retrieval_promotion import MountPromotionController
from retrieval_registration import _record
from retrieval_relocation import RelocationDestination, StoppedRelocationController
from retrieval_source_pin import SourcePinInspector


class NativePreparationBridge:
    """Use actual source inspection at every controller permit; request identities are selectors."""

    def __init__(
        self,
        source: SourcePinInspector,
        relocation: StoppedRelocationController,
        promotion: MountPromotionController,
    ) -> None:
        if (
            not isinstance(source, SourcePinInspector)
            or not isinstance(relocation, StoppedRelocationController)
            or not isinstance(promotion, MountPromotionController)
            or relocation.installation_root != source.installation_root
            or promotion.installation_root != source.installation_root
            or relocation.source_inspector is not source
            or promotion.source_inspector is not source
        ):
            raise Refusal("native_preparation_unqualified")
        self._source, self._relocation, self._promotion = source, relocation, promotion

    @property
    def source_inspector(self) -> SourcePinInspector:
        return self._source

    @property
    def installation_root(self) -> Path:
        return self._source.installation_root

    def resolve(
        self, value: dict[str, object]
    ) -> tuple[DispatchBinding, RelocationDestination]:
        """Resolve only completed original registration; never adopt a caller-supplied native binding."""
        selected, client, identity = (
            _record(value.get("binding")),
            _record(value.get("client")),
            _record(value.get("destination")),
        )
        if set(identity) != {"device", "directoryInode", "inode"}:
            raise Refusal("native_preparation_destination")
        numbers: dict[str, int] = {}
        for key, raw in identity.items():
            if (
                not isinstance(raw, str)
                or not raw.isascii()
                or not raw.isdigit()
                or not 1 <= len(raw) <= 20
            ):
                raise Refusal("native_preparation_destination")
            number = int(raw)
            if not 0 < number < 2**64 or str(number) != raw:
                raise Refusal("native_preparation_destination")
            numbers[key] = number
        destination = RelocationDestination(
            cast(str, selected.get("generationId")),
            numbers["device"],
            numbers["inode"],
            numbers["directoryInode"],
        )
        destination.encode()
        with (
            runtime.locked(self.installation_root),
            operator_database(self.installation_root, readonly=True) as db,
        ):
            row = db.execute(
                "SELECT binding FROM dispatches WHERE attempt=? AND state='complete'",
                (selected.get("attemptId"),),
            ).fetchone()
            if row is None:
                raise Refusal("native_preparation_registration_unavailable")
            binding = _decode_binding(row[0])
            if client != {
                "clientId": binding.client_id,
                "installationId": binding.installation_id,
                "namespaceId": binding.namespace_id,
                "storageId": binding.storage_id,
            } or selected != {
                "attemptId": binding.attempt_id,
                "backend": "qbittorrent",
                "expectedBytes": binding.expected_bytes,
                "generationId": destination.generation_id,
                "layoutFingerprint": binding.layout_fingerprint,
                "sourceId": binding.source_id,
                "upstreamReference": binding.reference,
            }:
                raise Refusal("native_preparation_binding_changed")
            measured = self._source.observe_locked(binding, destination)
            if not measured.pins:
                raise Refusal("native_preparation_pin_unavailable")
        return binding, destination

    def apply(
        self,
        operation: str,
        binding: DispatchBinding,
        destination: RelocationDestination,
    ) -> int:
        """Return only actual transition observation time; no transfer start or payload readiness grant."""
        if operation == "relocate":
            with (
                runtime.locked(self.installation_root),
                operator_database(self.installation_root, readonly=True) as db,
            ):
                promoted = db.execute(
                    "SELECT binding,destination,state FROM promotions WHERE client=?",
                    (binding.client_id,),
                ).fetchone()
            if promoted is not None:
                if promoted != (binding.encode(), destination.encode(), "complete"):
                    raise Refusal("native_preparation_promotion_unsettled")
                return self._promotion.promote(binding, destination).observed_at_ms
            receipt = self._relocation.relocate(binding, destination)
            return receipt.observed_at_ms
        if operation == "promote":
            view = self._promotion.promote(binding, destination)
            return view.observed_at_ms
        raise Refusal("native_preparation_operation")
