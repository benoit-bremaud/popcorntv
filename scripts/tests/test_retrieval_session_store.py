"""Use real disposable locks and markers without privileges or running any services."""

import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
import retrieval_lifetime as lifetime
import retrieval_session_store as store
from retrieval_config import Refusal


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
        handle.finish_close()
    with store.session_lock(token, closing=False) as current:
        with pytest.raises(Refusal, match="transition_invalid"):
            handle.issue()
        current.issue()
        with pytest.raises(Refusal, match="transition_invalid"):
            current.issue()
    assert (ledger / f"{token}.issued").is_file()


def test_interrupted_commands_require_exact_close_and_fresh_generation(
    ledger: Path,
) -> None:
    token, other = uuid4().hex, uuid4().hex
    with (
        pytest.raises(RuntimeError, match="interrupted"),
        store.session_lock(token, closing=False) as start,
    ):
        start.issue()
        raise RuntimeError("interrupted")
    with store.session_lock(token, closing=True):
        pass
    for generation, closing in [(token, False), (other, False), (other, True)]:
        with pytest.raises(Refusal), store.session_lock(generation, closing=closing):
            pytest.fail("unresolved session accepted")
    with store.session_lock(token, closing=True) as close:
        close.finish_close()
    for closing in (True, False):
        with pytest.raises(Refusal), store.session_lock(token, closing=closing):
            pytest.fail("spent generation accepted")
    with store.session_lock(other, closing=False) as new:
        new.issue()
    assert (ledger / f"{token}.issued").exists()


@pytest.mark.parametrize("closing", [True, False])
def test_one_lock_across_generations_and_operations(
    ledger: Path, closing: bool
) -> None:
    token = uuid4().hex
    with store.session_lock(token, closing=False) as start:
        start.issue()
        with (
            pytest.raises(Refusal, match="session_busy"),
            store.session_lock(token if closing else uuid4().hex, closing=closing),
        ):
            pytest.fail("lock bypassed")


@pytest.mark.parametrize(
    "bad", ["orphan", "multiple", "link", "unknown", "lock", "mode", "nonempty"]
)
def test_uncertain_history_denies_start(ledger: Path, bad: str) -> None:
    marker = ledger / f"{uuid4().hex}.issued"
    if bad == "orphan":
        (ledger / f"{uuid4().hex}.closed").touch(mode=0o600)
    elif bad == "multiple":
        marker.touch(mode=0o600)
        (ledger / f"{uuid4().hex}.issued").touch(mode=0o600)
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
    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", fail)
        with (
            store.session_lock(token, closing=False) as start,
            pytest.raises(Refusal, match="^session_commit_uncertain$"),
        ):
            start.issue()
    with pytest.raises(Refusal), store.session_lock(token, closing=False):
        pytest.fail("generation rearmed")


def test_process_exit_releases_lock_but_keeps_generation_spent(ledger: Path) -> None:
    token = uuid4().hex
    child = """
import os
import sys
from pathlib import Path
import retrieval_lifetime as lifetime
import retrieval_session_store as store
lifetime._ROOT_UID = os.geteuid()
store._ROOT = Path(sys.argv[1])
with store.session_lock(sys.argv[2], closing=False) as session:
    session.issue()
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
        close.finish_close()


def test_rejects_bad_generation_without_writing(ledger: Path) -> None:
    with pytest.raises(Refusal), store.session_lock("../invalid", closing=False):
        pytest.fail("invalid generation accepted")
    assert list(ledger.iterdir()) == [ledger / "session.lock"]


def test_restrictive_umask_does_not_prevent_close(ledger: Path) -> None:
    token = uuid4().hex
    previous = os.umask(0o777)
    try:
        with store.session_lock(token, closing=False) as start:
            start.issue()
        with store.session_lock(token, closing=True) as close:
            close.finish_close()
        with store.session_lock(uuid4().hex, closing=False):
            pass
    finally:
        os.umask(previous)
