"""Interpret synthetic mountinfo snapshots only: no filesystem or process access."""

from __future__ import annotations

import os

import pytest
from retrieval_config import Refusal
from retrieval_mounts import MAX_MOUNTS, payload_access, verify_payload_mounts

DEVICE = os.makedev(0, 38)
OTHER = "0:39"
DOWNLOADS = "/retrieval/transfer/downloads"


def line(
    identifier: int,
    root: str = "/",
    target: str = "/",
    options: str = "ro,nosuid,nodev,noexec",
    *,
    device: str = "0:38",
    optional: str = "",
    filesystem: str = "ext4",
) -> str:
    extra = " " + optional if optional else ""
    return (
        f"{identifier} 1 {device} {root} {target} {options}{extra}"
        f" - {filesystem} /dev/synthetic rw\n"
    )


ROOT = line(1, device=OTHER)
DATA = line(2, DOWNLOADS, "/data", device="0:38")


# payload_access


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (ROOT, "absent"),
        (ROOT + line(2, "/retrieval/application", "/a", "rw"), "absent"),
        (ROOT + line(2, DOWNLOADS, "/a", "ro"), "ro"),
        (ROOT + line(2, DOWNLOADS, "/a", "rw"), "rw"),
        (ROOT + line(2, "/", "/a", "rw"), "rw"),
        (ROOT + line(2, "/retrieval", "/a", "rw"), "rw"),
        (ROOT + line(2, "/retrieval/transfer", "/a", "ro"), "ro"),
        (ROOT + line(2, DOWNLOADS + "/season", "/a", "rw"), "rw"),
        (ROOT + line(2, DOWNLOADS, "/a", "rw", device=OTHER), "absent"),
        (
            ROOT + line(2, DOWNLOADS, "/a", "ro") + line(3, DOWNLOADS, "/b", "rw"),
            "rw",
        ),
        (
            ROOT + line(2, DOWNLOADS, "/a", "rw") + line(3, DOWNLOADS, "/b", "ro"),
            "rw",
        ),
        (ROOT + line(2, DOWNLOADS + "x", "/a", "rw"), "absent"),
    ],
)
def test_payload_access_includes_every_alias_of_the_payload_tree(
    raw: str, expected: str
) -> None:
    assert payload_access(raw, DEVICE) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "\n",
        "garbage\n",
        ROOT + "garbage\n",
        ROOT + line(2, options="rw,rw"),
        ROOT + line(2, options="nosuid"),
        ROOT + line(2, options="ro,rw"),
        ROOT + line(2, options="ro,,nosuid"),
        ROOT + line(0, DOWNLOADS, "/a", "ro"),
        ROOT + line(2, "relative", "/a", "ro"),
        ROOT + line(2, "//double", "/a", "ro"),
        ROOT + line(2, DOWNLOADS + "/../x", "/a", "ro"),
        ROOT + line(2, DOWNLOADS, "/a\\x", "ro"),
        ROOT + "2 1 bad /r /a ro - ext4 /dev/s rw\n",
        ROOT + "2 1 0:38 /r /a ro - ext4 /dev/s\n",
    ],
)
def test_payload_access_reads_an_unreadable_snapshot_as_writable(raw: str) -> None:
    assert payload_access(raw, DEVICE) == "rw"


@pytest.mark.parametrize(
    "unrelated",
    [
        line(2, "/etc/environment//deleted", "/etc/environment", "rw", device=OTHER),
        line(2, "relative", "/a", "rw", device=OTHER),
        "2 1 8:1 /x /a rw\n",
    ],
)
def test_payload_access_skips_unparsed_lines_on_other_devices(unrelated: str) -> None:
    assert (
        payload_access(ROOT + unrelated + line(3, DOWNLOADS, "/b", "ro"), DEVICE)
        == "ro"
    )


def test_payload_access_reads_a_deleted_root_on_the_payload_device_as_writable() -> (
    None
):
    raw = ROOT + line(2, "/etc/environment//deleted", "/etc/environment", "ro")
    assert payload_access(raw, DEVICE) == "rw"


def test_payload_access_reads_a_repeated_mount_identifier_as_writable() -> None:
    raw = ROOT + line(1, DOWNLOADS, "/a", "ro")
    assert payload_access(raw, DEVICE) == "rw"


def test_payload_access_decodes_escaped_paths() -> None:
    raw = ROOT + line(2, DOWNLOADS + "/a\\040b", "/a\\134b", "rw")
    assert payload_access(raw, DEVICE) == "rw"


def test_payload_access_reads_a_host_table_longer_than_a_view_budget() -> None:
    raw = "".join(
        line(index + 1, "/x", f"/m{index}") for index in range(MAX_MOUNTS + 1)
    )
    assert payload_access(raw, DEVICE) == "absent"
    assert payload_access(raw + line(9999, DOWNLOADS, "/a", "rw"), DEVICE) == "rw"


# verify_payload_mounts


def test_the_client_phase_finds_exactly_the_private_read_only_payload() -> None:
    assert verify_payload_mounts(ROOT + DATA, DEVICE, client=True) == 2


def test_the_writable_client_phase_requires_a_writable_payload() -> None:
    raw = ROOT + line(2, DOWNLOADS, "/data", "rw,nosuid,nodev,noexec")
    assert verify_payload_mounts(raw, DEVICE, client=True, writable=True) == 2
    with pytest.raises(Refusal, match="^view_payload_not_private_readonly$"):
        verify_payload_mounts(raw, DEVICE, client=True)
    with pytest.raises(Refusal, match="^view_payload_not_private_writable$"):
        verify_payload_mounts(ROOT + DATA, DEVICE, client=True, writable=True)


def test_the_gateway_phase_requires_no_payload_and_returns_zero() -> None:
    assert verify_payload_mounts(ROOT, DEVICE, client=False) == 0


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (ROOT, "view_payload_mount_missing_or_stacked"),
        (
            ROOT + DATA + line(3, DOWNLOADS, "/data", device="0:38"),
            "view_payload_mount_missing_or_stacked",
        ),
        (
            ROOT + DATA + line(3, DOWNLOADS, "/data/sub"),
            "view_payload_alias_or_submount",
        ),
        (
            ROOT + DATA + line(3, "/retrieval", "/other", "ro"),
            "view_payload_alias_or_submount",
        ),
        (
            ROOT + DATA + line(3, "/retrieval/transfer", "/other", "ro"),
            "view_payload_alias_or_submount",
        ),
        (
            ROOT + DATA + line(3, DOWNLOADS + "/x", "/other", "ro"),
            "view_payload_alias_or_submount",
        ),
        (
            ROOT + line(2, "/", "/data", "ro,nosuid,nodev,noexec", device=OTHER),
            "view_payload_alias_or_submount",
        ),
        (
            ROOT + line(2, DOWNLOADS, "/data", filesystem="tmpfs"),
            "view_payload_alias_or_submount",
        ),
        (ROOT + line(2, "/retrieval/other", "/data"), "view_payload_alias_or_submount"),
        (
            ROOT + line(2, DOWNLOADS, "/data", "ro,nodev,noexec"),
            "view_payload_not_private_readonly",
        ),
        (
            ROOT + line(2, DOWNLOADS, "/data", optional="shared:1"),
            "view_payload_not_private_readonly",
        ),
        (line(1, device=OTHER, options="rw") + DATA, "view_root_writable"),
        (DATA, "view_root_mount_missing_or_stacked"),
        (ROOT + line(3, device=OTHER) + DATA, "view_root_mount_missing_or_stacked"),
        ("garbage\n", "view_mount_invalid"),
    ],
)
def test_the_client_phase_refuses_every_alternate_payload_exposure(
    raw: str, reason: str
) -> None:
    with pytest.raises(Refusal, match=f"^{reason}$"):
        verify_payload_mounts(raw, DEVICE, client=True)


@pytest.mark.parametrize("raw", [ROOT + DATA, ROOT + line(2, "/retrieval", "/x")])
def test_the_gateway_phase_refuses_any_payload_or_alias(raw: str) -> None:
    with pytest.raises(Refusal, match="^view_payload_alias_or_submount$"):
        verify_payload_mounts(raw, DEVICE, client=False)


@pytest.mark.parametrize(
    ("client", "writable"), [(False, True), (True, 1), (True, None)]
)
def test_an_invalid_phase_is_refused_before_any_parsing(
    client: bool, writable: object
) -> None:
    with pytest.raises(Refusal, match="^view_mount_phase_invalid$"):
        verify_payload_mounts("garbage", DEVICE, client=client, writable=writable)  # type: ignore[arg-type]
