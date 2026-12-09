"""Parse bounded positive Docker destruction evidence; absence never creates a tombstone."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Literal

from retrieval_config import Refusal

MAX_BYTES = 1024 * 1024
MAX_EVENTS = 16
MAX_NS = 2**63 - 1


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in pairs:
        if key in value:
            raise Refusal("writer_removal_evidence_invalid")
        value[key] = item
    return value


def _constant(_value: str) -> object:
    raise Refusal("writer_removal_evidence_invalid")


def _json(raw: str) -> dict[str, object]:
    try:
        if len(raw.encode("utf-8")) > MAX_BYTES:
            raise Refusal("writer_removal_evidence_budget")
        value: object = json.loads(
            raw, object_pairs_hook=_object, parse_constant=_constant
        )
    except (ValueError, RecursionError):
        raise Refusal("writer_removal_evidence_invalid") from None
    if not isinstance(value, dict):
        raise Refusal("writer_removal_evidence_invalid")
    return value


@dataclass(frozen=True, repr=False)
class WriterDaemonIdentity:
    """Identity/version to qualify independently; parsing alone does not approve a daemon."""

    identifier: str
    version: str

    def validate(self) -> None:
        """Keep scope tokens bounded and safe to persist, without assuming one ID format."""
        if (
            not isinstance(self.identifier, str)
            or re.fullmatch(r"[A-Za-z0-9:-]{1,128}", self.identifier) is None
            or not isinstance(self.version, str)
            or re.fullmatch(r"[A-Za-z0-9_.+-]{1,128}", self.version) is None
        ):
            raise Refusal("writer_daemon_identity_invalid")


def parse_daemon_identity(raw: str) -> WriterDaemonIdentity:
    """Select only daemon identity/version from the private bounded info response."""
    value = _json(raw)
    identifier, version = value.get("ID"), value.get("ServerVersion")
    if not isinstance(identifier, str) or not isinstance(version, str):
        raise Refusal("writer_daemon_identity_invalid")
    result = WriterDaemonIdentity(identifier, version)
    result.validate()
    return result


@dataclass(frozen=True, repr=False)
class ContainerDestroyEvidence:
    """An exact positive event; unrelated event fields never leave the parser."""

    time_ns: int
    fingerprint: str


@dataclass(frozen=True, repr=False)
class ContainerRemovalEvidence:
    """Recorded foreground completion or a matching positive destruction event."""

    kind: Literal["foreground", "event"]
    fingerprint: str
    event_ns: int | None = None


def foreground_fingerprint(
    anchor: str, daemon: WriterDaemonIdentity, requested_ns: int
) -> str:
    """Identify the settled exact-ID operation without retaining raw CLI output."""
    return hashlib.sha256(
        json.dumps(
            [
                "foreground_remove",
                anchor,
                daemon.identifier,
                daemon.version,
                requested_ns,
            ],
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def destroy_fingerprint(
    client: str, installation: str, image: str, time_ns: int
) -> str:
    """Bind persisted evidence to the exact owned incarnation, not a mutable name alone."""
    value = [
        "container",
        "destroy",
        "local",
        client,
        installation,
        "pctv-retrieval-" + installation,
        "client",
        "pctv-retrieval-" + installation + "-client",
        image,
        time_ns,
    ]
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def event_window(requested_ns: int, now_ms: int) -> tuple[str, str, int]:
    """Use absolute Unix time and one millisecond of outward rounding, without timezone input."""
    if (
        type(requested_ns) is not int
        or type(now_ms) is not int
        or not 0 <= now_ms <= MAX_NS // 1_000_000 - 1
    ):
        raise Refusal("writer_removal_clock_invalid")
    upper = (now_ms + 1) * 1_000_000
    if not 0 <= requested_ns < upper:
        raise Refusal("writer_removal_clock_invalid")
    return (
        f"{requested_ns // 1_000_000_000}.{requested_ns % 1_000_000_000:09d}",
        f"{upper // 1_000_000_000}.{upper % 1_000_000_000:09d}",
        upper,
    )


def parse_destroy_events(
    raw: str,
    *,
    client: str,
    installation: str,
    image: str,
    requested_ns: int,
    upper_ns: int,
) -> ContainerDestroyEvidence | None:
    """Require one exact filtered destroy event; empty, stale or foreign data cannot approve."""
    if (
        type(requested_ns) is not int
        or type(upper_ns) is not int
        or not 0 <= requested_ns <= upper_ns <= MAX_NS
    ):
        raise Refusal("writer_removal_event_time_invalid")
    try:
        if len(raw.encode("utf-8")) > MAX_BYTES:
            raise Refusal("writer_removal_evidence_budget")
    except UnicodeError:
        raise Refusal("writer_removal_evidence_invalid") from None
    lines = [line for line in raw.splitlines() if line.strip()]
    if len(lines) > MAX_EVENTS:
        raise Refusal("writer_removal_evidence_budget")
    if not lines:
        return None
    if len(lines) != 1:
        raise Refusal("writer_removal_evidence_ambiguous")
    value = _json(lines[0])
    actor = value.get("Actor")
    if not isinstance(actor, dict) or actor.get("ID") != client:
        raise Refusal("writer_removal_subject_mismatch")
    attrs = actor.get("Attributes")
    expected = {
        "org.popcorntv.retrieval": installation,
        "com.docker.compose.project": "pctv-retrieval-" + installation,
        "com.docker.compose.service": "client",
        "name": "pctv-retrieval-" + installation + "-client",
        "image": image,
    }
    stamp, seconds = value.get("timeNano"), value.get("time")
    if (
        value.get("Type") != "container"
        or value.get("Action") != "destroy"
        or value.get("scope") != "local"
        or not isinstance(attrs, dict)
        or any(attrs.get(key) != item for key, item in expected.items())
    ):
        raise Refusal("writer_removal_subject_mismatch")
    if (
        type(stamp) is not int
        or type(seconds) is not int
        or not 0 <= requested_ns <= stamp <= upper_ns <= MAX_NS
        or seconds != stamp // 1_000_000_000
    ):
        raise Refusal("writer_removal_event_time_invalid")
    return ContainerDestroyEvidence(
        stamp, destroy_fingerprint(client, installation, image, stamp)
    )
