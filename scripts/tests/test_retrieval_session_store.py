"""Use real disposable locks and markers without privileges or running any services."""

import os
import subprocess
import sys
from pathlib import Path
from typing import Literal
from unittest.mock import Mock
from uuid import uuid4

import pytest
import retrieval_lifetime as lifetime
import retrieval_session_store as store
from retrieval_config import Refusal
from retrieval_tracked import TrackedIds, write_record


@pytest.fixture
def ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(lifetime, "_ROOT_UID", os.geteuid())
    monkeypatch.setattr(store, "_ROOT", tmp_path)
    root = tmp_path / store._DIRECTORY
    root.mkdir(mode=0o700, parents=True)
    for parent in root.parents:
        if parent == tmp_path:
            break
        parent.chmod(0o755)
    (root / "session.lock").touch(mode=0o600)
    return root


def test_preflight_has_no_effect_and_expired_handle_is_useless(ledger: Path) -> None:
    token = uuid4().hex
    with (
        store.session_lock(token, closing=False) as handle,
        pytest.raises(Refusal, match="transition_invalid"),
    ):
        handle.finish_empty_close(lambda _: ())
    with store.session_lock(token, closing=False) as current:
        with pytest.raises(Refusal, match="transition_invalid"):
            handle.issue("a" * 16)
        current.issue("a" * 16)
        with pytest.raises(Refusal, match="transition_invalid"):
            current.issue("a" * 16)
    assert (ledger / f"{token}.issued-aaaaaaaaaaaaaaaa").is_file()


def test_interrupted_commands_require_exact_close_and_fresh_generation(
    ledger: Path,
) -> None:
    token, other = uuid4().hex, uuid4().hex

    def interrupted() -> None:
        with store.session_lock(token, closing=False) as start:
            start.issue("a" * 16)
            raise RuntimeError("interrupted")

    with pytest.raises(RuntimeError, match="interrupted"):
        interrupted()
    with store.session_lock(token, closing=True):
        pass
    for generation, closing in [(token, False), (other, False), (other, True)]:
        with pytest.raises(Refusal), store.session_lock(generation, closing=closing):
            pytest.fail("unresolved session accepted")
    with store.session_lock(token, closing=True) as close:
        close.finish_empty_close(lambda _: ())
    for closing in (True, False):
        with pytest.raises(Refusal), store.session_lock(token, closing=closing):
            pytest.fail("spent generation accepted")
    with store.session_lock(other, closing=False) as new:
        new.issue("a" * 16)
    assert (ledger / f"{token}.issued-aaaaaaaaaaaaaaaa").exists()


@pytest.mark.parametrize("closing", [True, False])
def test_one_lock_across_generations_and_operations(
    ledger: Path, closing: bool
) -> None:
    token = uuid4().hex
    with store.session_lock(token, closing=False) as start:
        start.issue("a" * 16)
        with (
            pytest.raises(Refusal, match="session_busy"),
            store.session_lock(token if closing else uuid4().hex, closing=closing),
        ):
            pytest.fail("lock bypassed")


@pytest.mark.parametrize(
    "bad", ["orphan", "multiple", "link", "unknown", "lock", "mode", "nonempty"]
)
def test_uncertain_history_denies_start(ledger: Path, bad: str) -> None:
    marker = ledger / f"{uuid4().hex}.issued-aaaaaaaaaaaaaaaa"
    if bad == "orphan":
        (ledger / f"{uuid4().hex}.closed").touch(mode=0o600)
    elif bad == "multiple":
        marker.touch(mode=0o600)
        (ledger / f"{uuid4().hex}.issued-aaaaaaaaaaaaaaaa").touch(mode=0o600)
    elif bad == "link":
        marker.symlink_to(ledger / "session.lock")
    elif bad == "unknown":
        (ledger / "unknown").touch()
    elif bad == "lock":
        (ledger / "session.lock").unlink()
    elif bad == "mode":
        ledger.chmod(0o755)
    else:
        marker.write_text("invalid")
        marker.chmod(0o600)
    with pytest.raises(Refusal), store.session_lock(uuid4().hex, closing=False):
        pytest.fail("unsafe ledger accepted")


def test_failed_sync_never_rearms(
    ledger: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(fd: int) -> None:
        raise OSError("private diagnostic")

    token = uuid4().hex
    with (
        store.session_lock(token, closing=False) as start,
        monkeypatch.context() as patch,
    ):
        patch.setattr(os, "fsync", fail)
        with pytest.raises(Refusal, match="^session_commit_uncertain$"):
            start.issue("a" * 16)
    with pytest.raises(Refusal), store.session_lock(token, closing=False):
        pytest.fail("generation rearmed")


def test_process_exit_releases_lock_but_keeps_generation_spent(ledger: Path) -> None:
    token = uuid4().hex
    child = """
import os
import sys
from pathlib import Path
from typing import Literal
import retrieval_lifetime as lifetime
import retrieval_session_store as store
lifetime._ROOT_UID = os.geteuid()
store._ROOT = Path(sys.argv[1])
with store.session_lock(sys.argv[2], closing=False) as session:
    session.issue("a" * 16)
    os._exit(23)
"""
    result = subprocess.run(
        [sys.executable, "-c", child, str(store._ROOT), token],
        cwd=Path(store.__file__).parent,
        timeout=10,
        check=False,
    )
    assert result.returncode == 23
    with (
        pytest.raises(Refusal, match="session_start_refused"),
        store.session_lock(token, closing=False),
    ):
        pytest.fail("crash rearmed a spent generation")
    with store.session_lock(token, closing=True) as close:
        close.finish_empty_close(lambda _: ())


def test_rejects_bad_generation_without_writing(ledger: Path) -> None:
    with pytest.raises(Refusal), store.session_lock("../invalid", closing=False):
        pytest.fail("invalid generation accepted")
    assert list(ledger.iterdir()) == [ledger / "session.lock"]


def test_restrictive_umask_does_not_prevent_close(ledger: Path) -> None:
    token = uuid4().hex
    previous = os.umask(0o777)
    try:
        with store.session_lock(token, closing=False) as start:
            start.issue("a" * 16)
        with store.session_lock(token, closing=True) as close:
            close.finish_empty_close(lambda _: ())
        with store.session_lock(uuid4().hex, closing=False):
            pass
    finally:
        os.umask(previous)


IDS = TrackedIds(gateway="a" * 64, client="b" * 64, prowlarr="c" * 64)
ORDER = [IDS.prowlarr, IDS.client, IDS.gateway]


@pytest.fixture
def tracked(ledger: Path, tmp_path: Path) -> tuple[str, bytes]:
    write_record(tmp_path, IDS)
    token = uuid4().hex
    with store.session_lock(token, closing=False) as session:
        session.issue("a" * 16)
        session.installing()
        session.installed((tmp_path / "tracked.json").read_bytes())
    return token, (tmp_path / "tracked.json").read_bytes()


@pytest.mark.parametrize("cut", ORDER)
@pytest.mark.parametrize("after", [False, True])
def test_resume_at_exact_removal_intent(
    ledger: Path, tracked: tuple[str, bytes], cut: str, after: bool
) -> None:
    token, raw = tracked
    removed: list[str] = []

    def inspect(identifier: str) -> Literal["absent", "stopped"]:
        return "absent" if identifier in removed else "stopped"

    def interrupt(identifier: str) -> None:
        assert (ledger / f"{token}.removing-{identifier}").is_file()
        if identifier != cut or after:
            removed.append(identifier)
        if identifier == cut:
            raise RuntimeError("interrupted")

    def interrupted() -> None:
        with store.session_lock(token, closing=True) as session:
            session.begin_close(raw)
            session.remove_stopped(inspect, interrupt)

    with pytest.raises(RuntimeError, match="interrupted"):
        interrupted()
    with store.session_lock(token, closing=True) as retry:
        retry.begin_close(raw)
        with pytest.raises(Refusal, match="removal_unconfirmed"):
            retry.finish_close(raw)
        retry.remove_stopped(inspect, removed.append)
        with pytest.raises(Refusal, match="archive_mismatch"):
            retry.finish_close(raw + b" ")
        retry.finish_close(raw)
    assert removed == ORDER
    assert all(
        (ledger / f"{token}.removed-{identifier}").is_file() for identifier in ORDER
    )


@pytest.mark.parametrize("bad", ["running", "unknown"])
def test_all_must_be_stopped_before_first_removal(
    tracked: tuple[str, bytes], bad: Literal["running", "unknown"]
) -> None:
    token, raw = tracked
    removed: list[str] = []
    with store.session_lock(token, closing=True) as session:
        session.begin_close(raw)
        with pytest.raises(Refusal, match="stop_unconfirmed"):
            session.remove_stopped(
                lambda identifier: bad if identifier == IDS.gateway else "stopped",
                removed.append,
            )
    assert not removed


@pytest.mark.parametrize("missing", [ORDER[:1], ORDER[2:], ORDER])
def test_a_container_removed_by_something_else_needs_one_confirmation(
    ledger: Path, tracked: tuple[str, bytes], missing: list[str]
) -> None:
    token, raw = tracked
    gone = list(missing)

    def inspect(identifier: str) -> Literal["absent", "stopped"]:
        return "absent" if identifier in gone else "stopped"

    with store.session_lock(token, closing=True) as session:
        session.begin_close(raw)
        with pytest.raises(store.ConfirmationNeeded) as refused:
            session.remove_stopped(inspect, gone.append)
    assert str(refused.value) == "session_container_missing"
    assert refused.value.containers == IDS.by_role()
    assert gone == missing

    def interrupted() -> None:
        with (
            store.session_lock(token, closing=True) as session,
            pytest.MonkeyPatch.context() as patch,
        ):
            session.begin_close(raw, IDS.by_role())
            patch.setattr(
                session, "_remove_one", Mock(side_effect=RuntimeError("interrupted"))
            )
            session.remove_stopped(inspect, gone.append)

    # The confirmation is durable: the interrupted close ends without a second one.
    with pytest.raises(RuntimeError, match="interrupted"):
        interrupted()
    with store.session_lock(token, closing=True) as retry:
        retry.begin_close(raw)
        retry.remove_stopped(inspect, gone.append)
        retry.finish_close(raw)
    assert sorted(gone) == sorted(ORDER)
    assert {
        path.name.rpartition("-")[2] for path in ledger.glob(f"{token}.missing-*")
    } == set(missing)


def test_a_missing_container_that_returns_is_refused(
    tracked: tuple[str, bytes],
) -> None:
    token, raw = tracked
    removed: list[str] = []
    with store.session_lock(token, closing=True) as session:
        session.begin_close(raw, IDS.by_role())
        with pytest.raises(Refusal, match="removal_unconfirmed"):
            session.remove_stopped(
                lambda item: "absent" if item == IDS.gateway else "stopped",
                removed.append,
            )
        with pytest.raises(Refusal, match="container_returned"):
            session.remove_stopped(lambda _: "stopped", removed.append)


@pytest.mark.parametrize(
    "raw",
    [b"", b" " * 4097, b"[]", b"{", b'{"kind": "other"}', b"\xff"],
)
def test_an_unclear_tracking_record_is_refused(
    tracked: tuple[str, bytes], raw: bytes
) -> None:
    token, record = tracked
    with store.session_lock(token, closing=True) as session:
        for wrong in (raw, record + b"\n"):
            with pytest.raises(Refusal, match="tracking_invalid"):
                session.begin_close(wrong)


def test_the_close_steps_cannot_be_skipped(tracked: tuple[str, bytes]) -> None:
    token, raw = tracked
    box, look, remove = Mock(identity="a" * 16), Mock(), Mock()
    with store.session_lock(token, closing=True) as session:
        with pytest.raises(Refusal, match="transition_invalid"):
            session.stop_and_remove(box)
        with pytest.raises(Refusal, match="transition_invalid"):
            session.remove_stopped(look, remove)
        session.begin_close(raw)
        with pytest.raises(Refusal, match="tracking_missing"):
            session.begin_partial_close("a" * 16, None)
        session.begin_close(raw)
        states: list[Literal["stopped", "absent"]] = ["stopped"] * 3
        states += ["stopped", "absent"] * 3
        answers = iter([*states, "stopped"])
        with pytest.raises(Refusal, match="removal_unconfirmed"):
            session.remove_stopped(lambda _: next(answers), remove)
    box.stop.assert_not_called()


def test_a_foreign_missing_marker_refuses(
    ledger: Path, tracked: tuple[str, bytes]
) -> None:
    token, raw = tracked
    (ledger / f"{token}.missing-{IDS.gateway}").touch(mode=0o600)
    with (
        store.session_lock(token, closing=True) as early,
        pytest.raises(Refusal, match="tracking_changed"),
    ):
        early.begin_close(raw)


def test_changed_tracking_or_out_of_order_history_refuses(
    ledger: Path, tracked: tuple[str, bytes]
) -> None:
    token, raw = tracked
    with store.session_lock(token, closing=True) as session:
        session.begin_close(raw)
    with store.session_lock(token, closing=True) as retry:
        changed = raw.replace(IDS.client.encode(), b"d" * 64)
        with pytest.raises(Refusal, match="tracking_changed"):
            retry.begin_close(changed)
        with pytest.raises(Refusal, match="tracking_invalid"):
            retry.begin_close(raw + b" ")
    (ledger / f"{token}.removed-{IDS.gateway}").touch(mode=0o600)
    with (
        store.session_lock(token, closing=True) as broken,
        pytest.raises(Refusal, match="tracking_changed"),
    ):
        broken.begin_close(raw)


def test_removal_requires_absence_and_refuses_a_returned_id(
    tracked: tuple[str, bytes],
) -> None:
    token, raw = tracked
    removed: list[str] = []
    with store.session_lock(token, closing=True) as session:
        session.begin_close(raw)
        with pytest.raises(Refusal, match="removal_unconfirmed"):
            session.remove_stopped(lambda _: "stopped", removed.append)
        assert removed == [IDS.prowlarr]
        session.remove_stopped(
            lambda item: "absent" if item in removed else "stopped", removed.append
        )
    with store.session_lock(token, closing=True) as retry:
        retry.begin_close(raw)
        with pytest.raises(Refusal, match="container_returned"):
            retry.remove_stopped(lambda _: "stopped", removed.append)
    assert removed == ORDER


def test_rejected_record_cannot_be_treated_as_an_empty_installation(
    tracked: tuple[str, bytes],
) -> None:
    token, raw = tracked
    with store.session_lock(token, closing=True) as session:
        with pytest.raises(Refusal, match="tracking_invalid"):
            session.begin_close(b"invalid")
        with pytest.raises(Refusal, match="removal_unconfirmed"):
            session.finish_close(raw)
        with pytest.raises(Refusal, match="empty_unconfirmed"):
            session.finish_empty_close(lambda _: ())
    with (
        pytest.raises(Refusal, match="start_refused"),
        store.session_lock(uuid4().hex, closing=False),
    ):
        pytest.fail("unresolved installation accepted")


@pytest.mark.parametrize("found", [None, (IDS.gateway,)])
def test_partial_or_uncertain_installation_blocks_empty_close(
    ledger: Path, found: tuple[str, ...] | None
) -> None:
    token = uuid4().hex
    with store.session_lock(token, closing=False) as session:
        session.issue("a" * 16)
    with (
        store.session_lock(token, closing=True) as close,
        pytest.raises(Refusal, match="empty_unconfirmed"),
    ):
        close.finish_empty_close(lambda generation: found)


def test_conflicting_installation_markers_block_closing(ledger: Path) -> None:
    token = uuid4().hex
    with store.session_lock(token, closing=False) as session:
        with pytest.raises(Refusal, match="installation_invalid"):
            session.issue("../invalid")
        session.issue("a" * 16)
    (ledger / f"{token}.issued-bbbbbbbbbbbbbbbb").touch(mode=0o600)
    with (
        pytest.raises(Refusal, match="identity_ambiguous"),
        store.session_lock(token, closing=True),
    ):
        pytest.fail("conflicting ownership accepted")


def test_start_phases_never_skip_repeat_or_accept_another_record(
    ledger: Path, tmp_path: Path
) -> None:
    write_record(tmp_path, IDS)
    raw = (tmp_path / "tracked.json").read_bytes()
    token = uuid4().hex
    with store.session_lock(token, closing=False) as session:
        for early in (session.installing, lambda: session.installed(raw)):
            with pytest.raises(Refusal, match="transition_invalid"):
                early()
        session.issue("a" * 16)
        with pytest.raises(Refusal, match="transition_invalid"):
            session.installed(raw)
        session.installing()
        with pytest.raises(Refusal, match="transition_invalid"):
            session.installing()
        with pytest.raises(Refusal, match="tracking_invalid"):
            session.installed(raw + b" ")
        session.installed(raw)
        with pytest.raises(Refusal, match="transition_invalid"):
            session.installed(raw)
    with store.session_lock(token, closing=True) as close:
        with pytest.raises(Refusal, match="transition_invalid"):
            close.installing()
        other = raw.replace(IDS.client.encode(), b"d" * 64)
        with pytest.raises(Refusal, match="tracking_changed"):
            close.begin_close(other)


@pytest.mark.parametrize(
    "kinds",
    [
        ["installed-" + "a" * 64],
        ["installing", "installed-" + "a" * 64, "installed-" + "b" * 64],
        ["installed-short"],
    ],
)
def test_an_impossible_phase_blocks_start_and_close(
    ledger: Path, kinds: list[str]
) -> None:
    token = uuid4().hex
    for kind in ["issued-" + "a" * 16, *kinds]:
        (ledger / f"{token}.{kind}").touch(mode=0o600)
    for generation, closing in ((token, True), (uuid4().hex, False)):
        with pytest.raises(Refusal), store.session_lock(generation, closing=closing):
            pytest.fail("impossible phase accepted")


def test_a_phase_without_issue_blocks_everything(ledger: Path) -> None:
    (ledger / f"{uuid4().hex}.installing").touch(mode=0o600)
    with (
        pytest.raises(Refusal, match="history_uncertain"),
        store.session_lock(uuid4().hex, closing=False),
    ):
        pytest.fail("orphan phase accepted")


def test_an_installation_that_created_nothing_can_be_closed(ledger: Path) -> None:
    token = uuid4().hex
    with store.session_lock(token, closing=False) as session:
        session.issue("a" * 16)
        session.installing()
    with store.session_lock(token, closing=True) as close:
        close.finish_empty_close(lambda _: ())
    with store.session_lock(uuid4().hex, closing=False):
        pass


def test_a_confirmed_installation_is_never_closed_as_empty_or_partial(
    tracked: tuple[str, bytes],
) -> None:
    token, _ = tracked
    with store.session_lock(token, closing=True) as close:
        with pytest.raises(Refusal, match="empty_unconfirmed"):
            close.finish_empty_close(lambda _: ())
        ids = IDS.by_role()
        with pytest.raises(Refusal, match="tracking_missing"):
            close.begin_partial_close("a" * 16, ids)


def test_a_record_without_its_marker_needs_the_owner_to_confirm_the_ids(
    ledger: Path, tmp_path: Path
) -> None:
    write_record(tmp_path, IDS)
    raw = (tmp_path / "tracked.json").read_bytes()
    token = uuid4().hex
    with store.session_lock(token, closing=False) as session:
        session.issue("a" * 16)
        session.installing()
    wrong = dict(IDS.by_role(), client="f" * 64)
    for attempt in range(2):
        with store.session_lock(token, closing=True) as close:
            with pytest.raises(Refusal, match="confirmation_mismatch"):
                close.begin_close(raw, wrong)
            if attempt == 0:
                with pytest.raises(Refusal, match="confirmation_mismatch"):
                    close.begin_close(raw)
                assert close.begin_close(raw, IDS.by_role()) == IDS
            else:
                assert close.begin_close(raw) == IDS
