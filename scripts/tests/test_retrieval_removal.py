"""Validate positive removal evidence without a daemon or any external process."""

from __future__ import annotations

import json

import pytest
from retrieval_config import Refusal
from retrieval_removal import (
    ContainerDestroyEvidence,
    destroy_fingerprint,
    event_window,
    parse_daemon_identity,
    parse_destroy_events,
)

CLIENT = "b" * 64
INSTALLATION = "a" * 16
IMAGE = "image@sha256:" + "c" * 64
REQUESTED = 1_000_000_000_000
UPPER = REQUESTED + 1_000_000


def event() -> dict[str, object]:
    return {
        "Type": "container",
        "Action": "destroy",
        "scope": "local",
        "time": 1000,
        "timeNano": REQUESTED + 123,
        "Actor": {
            "ID": CLIENT,
            "Attributes": {
                "org.popcorntv.retrieval": INSTALLATION,
                "com.docker.compose.project": "pctv-retrieval-" + INSTALLATION,
                "com.docker.compose.service": "client",
                "name": "pctv-retrieval-" + INSTALLATION + "-client",
                "image": IMAGE,
                "extra": "discard-this-field",
            },
        },
    }


def parse(raw: str) -> ContainerDestroyEvidence | None:
    return parse_destroy_events(
        raw,
        client=CLIENT,
        installation=INSTALLATION,
        image=IMAGE,
        requested_ns=REQUESTED,
        upper_ns=UPPER,
    )


def test_positive_event_selects_only_exact_incarnation_and_timestamp() -> None:
    proof = parse(json.dumps(event()))
    assert proof is not None
    assert proof.time_ns == REQUESTED + 123
    assert proof.fingerprint == destroy_fingerprint(
        CLIENT, INSTALLATION, IMAGE, proof.time_ns
    )
    assert "discard-this-field" not in repr(proof)


def test_empty_event_lookup_is_not_positive_evidence() -> None:
    assert parse("\n ") is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("Type", "image"),
        ("Action", "stop"),
        ("scope", "swarm"),
        ("timeNano", REQUESTED - 1),
        ("timeNano", UPPER + 1),
        ("timeNano", float(REQUESTED)),
        ("timeNano", True),
        ("time", 999),
        ("time", True),
    ],
)
def test_wrong_action_scope_or_time_refuses(field: str, value: object) -> None:
    raw = event()
    raw[field] = value
    if field == "timeNano" and type(value) is int:
        raw["time"] = value // 1_000_000_000
    payload = json.dumps(raw)
    with pytest.raises(Refusal):
        parse(payload)


@pytest.mark.parametrize(
    "field",
    [
        "org.popcorntv.retrieval",
        "com.docker.compose.project",
        "com.docker.compose.service",
        "name",
        "image",
    ],
)
def test_every_owned_attribute_is_required(field: str) -> None:
    raw = event()
    actor = raw["Actor"]
    assert isinstance(actor, dict)
    attributes = actor["Attributes"]
    assert isinstance(attributes, dict)
    attributes[field] = "foreign"
    payload = json.dumps(raw)
    with pytest.raises(Refusal, match="subject_mismatch"):
        parse(payload)


@pytest.mark.parametrize(
    "kind",
    [
        "other-id",
        "missing-actor",
        "duplicate",
        "nonfinite",
        "bad-json",
        "too-many",
        "too-large",
    ],
)
def test_ambiguous_or_malformed_event_data_refuses(kind: str) -> None:
    raw = event()
    if kind == "other-id":
        raw["Actor"] = {"ID": "d" * 64}
    elif kind == "missing-actor":
        del raw["Actor"]
    encoded = json.dumps(raw)
    if kind == "duplicate":
        encoded = encoded.replace('"Action":', '"Action":"stop","Action":')
    elif kind == "nonfinite":
        encoded = encoded.replace(str(REQUESTED + 123), "NaN")
    elif kind == "bad-json":
        encoded = "not-json"
    elif kind == "too-many":
        encoded = "\n".join([encoded] * 17)
    elif kind == "too-large":
        encoded += " " * (1024 * 1024)
    with pytest.raises(Refusal):
        parse(encoded)


def test_absolute_event_window_rounds_outward_by_one_millisecond() -> None:
    lower, upper, stamp = event_window(REQUESTED, 1_000_000)
    assert (lower, upper, stamp) == ("1000.000000000", "1000.001000000", UPPER)
    with pytest.raises(Refusal, match="clock_invalid"):
        event_window(REQUESTED + 2_000_000, 1_000_000)
    with pytest.raises(Refusal, match="clock_invalid"):
        event_window(REQUESTED, True)


def test_daemon_parse_identifies_without_qualifying_a_version() -> None:
    result = parse_daemon_identity(
        json.dumps(
            {
                "ID": "test-daemon",
                "ServerVersion": "unqualified-version",
                "extra": "discard",
            }
        )
    )
    assert result.identifier == "test-daemon"
    assert result.version == "unqualified-version"
    assert "discard" not in repr(result)
    with pytest.raises(Refusal):
        parse_daemon_identity('{"ID":"a","ID":"b","ServerVersion":"x"}')
