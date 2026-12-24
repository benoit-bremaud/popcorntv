"""Prepare and archive session files on a temporary installation, with interruptions."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import local_retrieval as runtime
import pytest
import retrieval_dispatch as dispatch
import retrieval_session_files as files
from retrieval_config import Refusal, write_private
from retrieval_tracked import RECORD, TrackedIds, write_record

RATE = 1024 * 1024
PARTIAL = b'{"kind": "partial-install-v1"}'


class Installation:
    def __init__(self, base: Path) -> None:
        self.root = base / "retrieval"
        self.token = uuid4().hex
        for name in ("", "config", "config/qBittorrent", "downloads", "transfer"):
            (self.root / name).mkdir(mode=0o700)
        (self.root / "transfer/downloads").mkdir(mode=0o700)
        write_private(self.root / "password", "p" * 64)
        write_private(self.root / "config/qBittorrent/qBittorrent.conf", "initial")
        write_private(self.root / runtime.LOCK_FILE, "")
        write_private(self.root / runtime.GATEWAY_ROLES_FILE, runtime.GATEWAY_ROLES)
        write_private(
            self.root / runtime.MANIFEST_FILE,
            json.dumps(
                {
                    "version": 2,
                    "identity": "a" * 16,
                    "storage_uuid": str(uuid4()),
                    "subnet": "172.30.200.0/24",
                    "wireguard_sha256": "b" * 64,
                }
            ),
        )
        self.folder = self.root / files.ARCHIVE / self.token

    def record(self) -> bytes:
        write_record(self.root, TrackedIds("1" * 64, "2" * 64, "3" * 64))
        return (self.root / RECORD).read_bytes()

    def used(self) -> None:
        backup = self.root / "config/qBittorrent/BT_backup"
        backup.mkdir()
        (backup / "x.fastresume").write_text("state")


@pytest.fixture
def item(tmp_path: Path) -> Installation:
    return Installation(tmp_path)


def test_prepare_archive_and_prepare_again(item: Installation) -> None:
    files.prepare(item.root, RATE, lambda: True)
    first = (item.root / "config/qBittorrent/qBittorrent.conf").read_text()
    assert "GlobalDLSpeedLimit" in first
    raw = item.record()
    item.used()
    assert files.archive(item.root, item.token, raw) == raw
    assert not (item.root / "config").exists()
    assert not (item.root / dispatch.JOURNAL_DIRECTORY).exists()
    assert (item.folder / "config/qBittorrent/BT_backup/x.fastresume").exists()
    assert (item.folder / "dispatch" / dispatch.DATABASE).exists()
    assert files.tracked_record(item.root, item.token) == raw
    # The next session never loads the saved transfers.
    files.prepare(item.root, RATE, lambda: True)
    assert not (item.root / "config/qBittorrent/BT_backup").exists()
    assert (
        item.root / "config/qBittorrent/qBittorrent.conf"
    ).stat().st_mode & 0o777 == 0o600


def test_prepare_refuses_a_client_state_that_was_used(item: Installation) -> None:
    item.used()
    with pytest.raises(Refusal, match="^session_client_state_present$"):
        files.prepare(item.root, RATE, lambda: True)
    assert not (item.root / "dispatch").exists()


def test_a_failed_preflight_creates_no_journal_and_can_be_closed(
    item: Installation,
) -> None:
    def failed() -> bool:
        with (
            pytest.raises(Refusal, match="^installation_busy$"),
            runtime.locked(item.root),
        ):
            pytest.fail("the preflight must run under the installation lock")
        return False

    with pytest.raises(Refusal, match="^dispatch_initialization_unqualified$"):
        files.prepare(item.root, RATE, failed)
    assert not (item.root / dispatch.JOURNAL_DIRECTORY).exists()
    assert files.archive(item.root, item.token, None) is None


def test_prepare_refuses_an_open_session(item: Installation) -> None:
    item.record()
    with pytest.raises(Refusal, match="^session_not_archived$"):
        files.prepare(item.root, RATE, lambda: True)


@pytest.mark.parametrize("folder", ["downloads", "transfer/downloads"])
def test_a_film_blocks_prepare_and_archive(item: Installation, folder: str) -> None:
    files.prepare(item.root, RATE, lambda: True)
    raw = item.record()
    (item.root / folder / "film").write_bytes(b"x")
    with pytest.raises(Refusal, match="^session_holds_files$"):
        files.archive(item.root, item.token, raw)
    (item.root / RECORD).unlink()
    with pytest.raises(Refusal, match="^session_holds_files$"):
        files.prepare(item.root, RATE, lambda: True)
    assert (item.root / "dispatch").exists()
    assert not (item.root / files.ARCHIVE).exists()


@pytest.mark.parametrize("kind", ["tracked", "partial", "empty"])
@pytest.mark.parametrize("cut", range(4))
def test_an_interrupted_archive_is_finished_by_a_second_run(
    item: Installation, monkeypatch: pytest.MonkeyPatch, kind: str, cut: int
) -> None:
    files.prepare(item.root, RATE, lambda: True)
    raw: bytes | None = PARTIAL if kind == "partial" else None
    if kind == "tracked":
        raw = item.record()
    rename = os.rename
    count = 0

    def interrupted(source: Path, target: Path) -> None:
        nonlocal count
        count += 1
        if count > cut:
            raise OSError
        rename(source, target)

    def run() -> bytes | None:
        return files.archive(item.root, item.token, raw, partial=kind == "partial")

    monkeypatch.setattr(os, "rename", interrupted)
    moves = 2 if kind == "empty" else 3
    if cut < moves:
        with pytest.raises(OSError):
            run()
        if kind == "tracked":
            assert files.tracked_record(item.root, item.token) == raw
    monkeypatch.setattr(os, "rename", rename)
    assert run() == raw
    assert run() == raw
    assert sorted(path.name for path in item.folder.iterdir()) == sorted(
        {"config", "dispatch"}
        | {"tracked": {RECORD}, "partial": {files.PARTIAL}, "empty": set()}[kind]
    )


def test_a_partial_close_is_not_read_as_a_tracked_record(item: Installation) -> None:
    files.prepare(item.root, RATE, lambda: True)
    files.archive(item.root, item.token, PARTIAL, partial=True)
    assert files.tracked_record(item.root, item.token) is None
    with pytest.raises(Refusal, match="^session_archive_mismatch$"):
        files.archive(item.root, item.token, b"other", partial=True)


def _other_record(item: Installation) -> None:
    (item.root / RECORD).unlink()
    write_record(item.root, TrackedIds("1" * 64, "2" * 64, "4" * 64))


def _missing_record(item: Installation) -> None:
    (item.root / RECORD).unlink()


def _missing_journal(item: Installation) -> None:
    (item.root / "dispatch").rename(item.root / "gone")


def _both(item: Installation) -> None:
    for name in ("", item.token, item.token + "/config"):
        (item.root / files.ARCHIVE / name).mkdir(mode=0o700)


def _open_mode(item: Installation) -> None:
    (item.root / "config").chmod(0o750)


def _link(item: Installation) -> None:
    (item.root / "dispatch").rename(item.root / "gone")
    (item.root / "dispatch").symlink_to(item.root / "gone")


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (_other_record, "session_archive_mismatch"),
        (_missing_record, "session_archive_mismatch"),
        (_missing_journal, "session_state_missing"),
        (_both, "session_archive_conflict"),
        (_open_mode, "session_file_unsafe"),
        (_link, "session_file_unsafe"),
    ],
)
def test_ambiguous_state_never_completes(
    item: Installation, change: Callable[[Installation], None], reason: str
) -> None:
    files.prepare(item.root, RATE, lambda: True)
    raw = item.record()
    change(item)
    with pytest.raises(Refusal, match=f"^{reason}$"):
        files.archive(item.root, item.token, raw)
    assert not (item.folder / RECORD).exists()


def test_a_tracked_session_never_closes_as_an_empty_one(item: Installation) -> None:
    files.prepare(item.root, RATE, lambda: True)
    item.record()
    for raw, partial in ((None, False), (PARTIAL, True)):
        with pytest.raises(Refusal, match="^session_tracking_present$"):
            files.archive(item.root, item.token, raw, partial=partial)
    assert (item.root / "dispatch").exists()


def test_two_copies_of_the_record_are_refused(item: Installation) -> None:
    files.prepare(item.root, RATE, lambda: True)
    raw = item.record()
    files.archive(item.root, item.token, raw)
    item.record()
    with pytest.raises(Refusal, match="^session_archive_conflict$"):
        files.tracked_record(item.root, item.token)


def test_an_oversized_record_is_refused(item: Installation) -> None:
    write_private(item.root / RECORD, "x" * 4097)
    with pytest.raises(Refusal, match="^session_tracking_invalid$"):
        files.tracked_record(item.root, item.token)
