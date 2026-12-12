"""Exercise the fixed quota helper transport against actual writer/view observers and synthetic IO."""

from __future__ import annotations

import json
from pathlib import Path

import local_retrieval as runtime
import pytest
from retrieval_config import Refusal
from test_retrieval_writable_runtime import Fixture, Kernel


def test_fresh_request_binding_and_inspection_only_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    wire = Kernel(h, monkeypatch)
    seen: list[dict[str, object]] = []

    def exchange(args: list[str], data: bytes, limit: int) -> bytes:
        seen.append(json.loads(data))
        return wire.exchange(args, data, limit)

    monkeypatch.setattr(h.reader._quota_reader, "_execute", exchange)
    with runtime.locked(h.root):
        first = h.reader._quota_reader.read_locked(h.binding, 101)
        second = h.reader._quota_reader.read_locked(h.binding, 101)
    assert (
        first == second and first.inspection_only is True and first.hard_bytes == 4096
    )
    assert seen[0]["requestId"] != seen[1]["requestId"]
    assert all(item["projectId"] == 101 and item["uid"] == 1000 for item in seen)
    assert h.count("stop") == 0


@pytest.mark.parametrize(
    "kind",
    [
        "nonce",
        "project",
        "device",
        "extra",
        "numeric-bool",
        "quantity",
        "overflow",
        "inspection",
        "budget",
        "pid",
        "expiry",
    ],
)
def test_unknown_malformed_or_changed_receipts_are_never_adopted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    h = Fixture(tmp_path)
    wire = Kernel(h, monkeypatch)

    def exchange(args: list[str], data: bytes, limit: int) -> bytes:
        packet = json.loads(wire.exchange(args, data, limit))
        if kind == "nonce":
            packet["request"]["requestId"] = "11111111-1111-4111-8111-111111111111"
        elif kind == "numeric-bool":
            packet["request"]["version"] = True
        elif kind == "project":
            packet["reading"]["projectId"] = 102
        elif kind == "device":
            packet["reading"]["device"] = "1"
        elif kind == "extra":
            packet["reading"]["physicalQuotaQualified"] = True
        elif kind == "quantity":
            packet["reading"]["usedBytes"] = 0
        elif kind == "overflow":
            packet["reading"]["usedBytes"] = str(2**63)
        elif kind == "inspection":
            packet["inspectionOnly"] = False
        elif kind == "budget":
            return b"x" * 4097
        elif kind == "expiry":
            h.now += 5000
        else:
            path = h.view.proc / "101/stat"
            path.write_text(path.read_text().removesuffix("42") + "43")
        return json.dumps(packet, sort_keys=True, separators=(",", ":")).encode("ascii")

    monkeypatch.setattr(h.reader._quota_reader, "_execute", exchange)
    with runtime.locked(h.root), pytest.raises(Refusal):
        h.reader._quota_reader.read_locked(h.binding, 101)
    assert wire.reads == 1 and h.count("stop") == 0
