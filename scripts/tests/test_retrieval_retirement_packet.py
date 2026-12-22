"""Share exact canonical retirement bytes with the TypeScript private transport tests."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding
from retrieval_removal import ContainerRemovalEvidence, WriterDaemonIdentity
from retrieval_retirement import DispatchRetirementReceipt, RetirementApplicationContext
from retrieval_writer import WriterAnchor, WriterObjectRetiredObservation

PACKET = (
    Path(__file__).resolve().parents[2]
    / "apps/server/src/retrieval/fixtures/registration-retired-v1.packet"
)


def fixture() -> tuple[DispatchRetirementReceipt, RetirementApplicationContext]:
    binding = DispatchBinding(
        "a" * 16,
        "b" * 64,
        "net:[1234]",
        "33333333-3333-4333-8333-333333333333",
        "11111111-1111-4111-8111-111111111111",
        "private-source",
        "film-é.mp4",
        "c" * 40,
        "d" * 64,
        "e" * 64,
        4,
    )
    parent = (
        "/pctv-writer-"
        + binding.installation_id
        + "-44444444-4444-4444-8444-444444444444"
    )
    anchor = WriterAnchor(
        binding.installation_id,
        binding.client_id,
        binding.storage_id,
        parent,
        parent,
        "55555555-5555-4555-8555-555555555555",
        "synthetic-daemon",
        "sha256:" + "f" * 64,
        1,
        2,
        1,
        3,
    )
    writer = WriterObjectRetiredObservation(
        anchor,
        1_000_000,
        WriterDaemonIdentity("synthetic-daemon", "synthetic-1"),
        ContainerRemovalEvidence("foreground", "a" * 64),
    )
    return DispatchRetirementReceipt(
        binding, writer, 1_000_000
    ), RetirementApplicationContext(
        binding.attempt_id, "22222222-2222-4222-8222-222222222222", 1_000_000
    )


def test_python_encoder_matches_shared_exact_unicode_packet() -> None:
    receipt, context = fixture()
    assert receipt.transport_packet(context, 1_000_000) == PACKET.read_bytes()
    assert receipt.transport_packet(context, 1_005_000) == PACKET.read_bytes()


@pytest.mark.parametrize(
    "kind",
    [
        "attempt",
        "target",
        "dispatch-future",
        "dispatch-negative",
        "dispatch-bool",
        "stale",
        "clock-backward",
        "writer-time",
        "writer-client",
    ],
)
def test_context_or_writer_mismatch_never_emits_positive_packet(kind: str) -> None:
    receipt, context = fixture()
    now = 1_000_000
    if kind == "attempt":
        context = replace(context, attempt_id=context.target_id)
    elif kind == "target":
        context = replace(context, target_id="invalid")
    elif kind == "dispatch-future":
        context = replace(context, dispatched_at_ms=1_000_001)
    elif kind == "dispatch-negative":
        context = replace(context, dispatched_at_ms=-1)
    elif kind == "dispatch-bool":
        context = replace(context, dispatched_at_ms=True)
    elif kind == "stale":
        now += 5001
    elif kind == "clock-backward":
        now -= 1
    elif kind == "writer-time":
        receipt = replace(
            receipt, writer=replace(receipt.writer, observed_at_ms=999_999)
        )
    else:
        receipt = replace(
            receipt,
            writer=replace(
                receipt.writer,
                anchor=replace(receipt.writer.anchor, client_id="e" * 64),
            ),
        )
    with pytest.raises(Refusal):
        receipt.transport_packet(context, now)
