"""Replace and restore engines in a temporary root; never as root, never on the host tree."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import stat
import subprocess
from collections.abc import Callable
from functools import partial
from pathlib import Path
from uuid import uuid4

import install_retrieval_engine as installer
import pytest
import replace_retrieval_engine as replacer
import retrieval_lifetime as lifetime
import retrieval_service as service
import retrieval_session_config as config
import retrieval_session_store as store
from retrieval_config import Refusal, write_private
from test_install_retrieval_engine import REPO, Rig, _archive
from test_retrieval_session_config import IDENTITY, STORAGE_ID, Records

HELPER_SOURCE = "scripts/retrieval_lifetime.py"
CHANGED = {
    name: (REPO / name).read_bytes() + b"# corrected\n"
    for name in (HELPER_SOURCE, "scripts/retrieval_search.py")
}


class Cut(BaseException):
    """The power is lost: no handler of the command may treat it as a normal error."""


class Bench(Rig):
    """The installed engine is `old`; `new` has another helper and another module."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(tmp_path, monkeypatch)
        (self.root / "var/lib").mkdir(parents=True)
        for directory in (self.root / "var", self.root / "var/lib"):
            directory.chmod(0o755)
        monkeypatch.setattr(store, "_ROOT", self.root)
        monkeypatch.setattr(lifetime, "_ROOT_UID", os.getuid())
        self.new = tmp_path / "new.tar"
        self.new_digest = _archive(self.new, replace=CHANGED)
        self.engine = self.root / service.ENGINE_ROOT
        self.previous = self.root / replacer.PREVIOUS_ROOT
        self.helper = self.root / service.HELPER_PATH

    def replace(
        self, archive: Path | None = None, digest: str = "", damaged: bool = False
    ) -> dict[str, object]:
        args = argparse.Namespace(
            operation="replace",
            archive=archive or self.new,
            sha256=digest or self.new_digest,
            delete_damaged=damaged,
        )
        return replacer.run(args, self.root, chown=self.chown, euid=lambda: 0)

    def restore(self, engine: str | None) -> dict[str, object]:
        args = argparse.Namespace(operation="restore", engine=engine)
        return replacer.run(args, self.root, chown=self.chown, euid=lambda: 0)

    def install_new(self, generation: str) -> dict[str, object]:
        self.archive, self.digest = self.new, self.new_digest
        return self.install(generation)

    def shows(self, tree: Path, files: dict[str, bytes]) -> bool:
        return installer.read_tree(tree) == files

    def tidy(self) -> bool:
        names = {path.name for path in (self.root / "opt").iterdir()}
        helpers = [path.name for path in self.helper.parent.iterdir()]
        return names <= {self.engine.name, self.previous.name} and helpers == [
            self.helper.name
        ]


OLD = {name: (REPO / name).read_bytes() for name in service.ENGINE_FILES}
NEW = OLD | CHANGED


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bench:
    bench = Bench(tmp_path, monkeypatch)
    bench.install(uuid4().hex)
    return bench


def test_a_newer_engine_replaces_the_old_one_and_keeps_it(bench: Bench) -> None:
    assert bench.replace() == {
        "engine": replacer.engine_digest(NEW),
        "engine_replaced": True,
        "previous_engine": replacer.engine_digest(OLD),
        "next": "plan a new generation, then install its units",
    }
    assert bench.shows(bench.engine, NEW)
    assert bench.shows(bench.previous, OLD)
    assert bench.helper.read_bytes() == NEW[HELPER_SOURCE]
    assert stat.S_IMODE(bench.helper.stat().st_mode) == 0o444
    assert stat.S_IMODE(bench.engine.stat().st_mode) == 0o755
    assert bench.tidy()
    # The normal installer accepts the new engine and its helper for the next generation.
    result = bench.install_new(uuid4().hex)
    assert result["engine_installed"] is False


def test_the_same_engine_twice_keeps_the_previous_one(bench: Bench) -> None:
    first = bench.replace()
    second = bench.replace()
    assert second == {**first, "engine_replaced": False}
    assert bench.shows(bench.previous, OLD)


def test_only_the_last_replaced_engine_is_kept(bench: Bench, tmp_path: Path) -> None:
    bench.replace()
    third = {
        "scripts/retrieval_search.py": OLD["scripts/retrieval_search.py"] + b"#3\n"
    }
    digest = _archive(tmp_path / "third.tar", replace=third)
    result = bench.replace(tmp_path / "third.tar", digest)
    assert result["previous_engine"] == replacer.engine_digest(NEW)
    assert bench.shows(bench.engine, OLD | third)
    assert bench.tidy()


def test_the_previous_engine_comes_back_with_its_helper(bench: Bench) -> None:
    kept = str(bench.replace()["previous_engine"])
    assert bench.restore(kept) == {
        "engine": kept,
        "engine_restored": True,
        "next": "plan a new generation, then install its units",
    }
    assert bench.shows(bench.engine, OLD)
    assert bench.helper.read_bytes() == OLD[HELPER_SOURCE]
    assert not bench.previous.exists()
    assert bench.tidy()
    assert bench.restore(kept)["engine_restored"] is False


@pytest.mark.parametrize("named", [None, "0" * 64])
def test_a_restore_needs_the_exact_engine(bench: Bench, named: str | None) -> None:
    kept = bench.replace()["previous_engine"]
    with pytest.raises(replacer.EngineConfirmationNeeded) as refusal:
        bench.restore(named)
    assert refusal.value.engine == kept
    assert bench.shows(bench.engine, NEW)
    assert bench.shows(bench.previous, OLD)


def test_nothing_to_restore_is_refused(bench: Bench) -> None:
    with pytest.raises(installer.InstallRefusal, match="replace_previous_unusable"):
        bench.restore("0" * 64)
    assert bench.shows(bench.engine, OLD)


def _steps(monkeypatch: pytest.MonkeyPatch, cut: int) -> list[str]:
    """Lose the power just before the durable step number `cut`."""
    seen: list[str] = []

    def guard(name: str, real: object) -> object:
        def step(*args: object, **kwargs: object) -> object:
            seen.append(name)
            if len(seen) == cut:
                raise Cut
            return real(*args, **kwargs)  # type: ignore[operator]

        return step

    monkeypatch.setattr(os, "rename", guard("rename", os.rename))
    monkeypatch.setattr(replacer, "_sync", guard("sync", replacer._sync))
    monkeypatch.setattr(installer, "_write", guard("write", installer._write))
    monkeypatch.setattr(shutil, "rmtree", guard("rmtree", shutil.rmtree))
    return seen


def _cuts(seen: list[str]) -> list[int]:
    """Every step, but only the middle one of a run of file writes: they are all alike."""
    runs: list[list[int]] = []
    for number, name in enumerate(seen, 1):
        if name == "write" and runs and seen[number - 2] == "write":
            runs[-1].append(number)
        else:
            runs.append([number])
    return [run[len(run) // 2] for run in runs]


def _count(bench: Bench, operation: str, kept: str, tmp_path: Path) -> list[int]:
    """Run the operation once on a copy, to know how many steps can be cut."""
    copy = tmp_path / "copy"
    shutil.copytree(bench.root, copy)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(store, "_ROOT", copy)
        original, bench.root = bench.root, copy
        seen = _steps(patch, 0)
        bench.restore(kept) if operation == "restore" else bench.replace()
        bench.root = original
    shutil.rmtree(copy)
    return _cuts(seen)


@pytest.mark.parametrize("operation", ["replace", "restore"])
def test_every_cut_is_finished_or_undone(
    bench: Bench, tmp_path: Path, operation: str
) -> None:
    old = replacer.engine_digest(OLD)
    if operation == "restore":
        bench.replace()
    cuts = _count(bench, operation, old, tmp_path)
    saved = tmp_path / "saved"
    shutil.copytree(bench.root, saved)
    missing = 0
    for number in cuts:
        for recovery in ("again", "back") if operation == "replace" else ("again",):
            shutil.rmtree(bench.root)
            shutil.copytree(saved, bench.root)
            with pytest.MonkeyPatch.context() as patch:
                _steps(patch, number)
                with pytest.raises(Cut):
                    bench.restore(old) if operation == "restore" else bench.replace()
            # Whatever the moment, the engine is whole or absent, never a mixture.
            if bench.engine.exists():
                assert installer.read_tree(bench.engine) in (OLD, NEW)
            else:
                missing += 1
                assert bench.shows(bench.previous, OLD)
            if operation == "replace" and recovery == "again":
                bench.replace()
                expected = NEW
                assert bench.shows(bench.previous, OLD)
            else:
                bench.restore(old)
                expected = OLD
            assert bench.shows(bench.engine, expected)
            assert bench.helper.read_bytes() == expected[HELPER_SOURCE]
            assert bench.tidy()
    assert missing


def test_an_open_session_refuses_both_operations(bench: Bench) -> None:
    replaced = bench.replace()
    token = uuid4().hex
    marker = bench.root / store._DIRECTORY / f"{token}.issued-{'a' * 16}"
    write_private(marker, "")
    operations: tuple[Callable[[], object], ...] = (
        bench.replace,
        lambda: bench.restore(str(replaced["engine"])),
    )
    for operation in operations:
        with pytest.raises(installer.InstallRefusal, match="replace_session_open"):
            operation()
    assert bench.shows(bench.engine, NEW)
    write_private(marker.with_name(f"{token}.closed"), "")
    assert bench.replace()["engine_replaced"] is False


def test_a_running_session_command_refuses_the_replacement(bench: Bench) -> None:
    bench.replace()
    with (bench.root / store._DIRECTORY / store._LOCK).open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(Refusal, match="session_busy"):
            bench.replace()


def test_the_lock_is_held_while_the_engine_changes(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = replacer._Engines.move
    refused: list[str] = []

    def move(engines: replacer._Engines, source: str, target: str) -> None:
        with (
            pytest.raises(Refusal) as error,
            store.session_lock(uuid4().hex, closing=False),
        ):
            pass
        refused.append(str(error.value))
        real(engines, source, target)

    monkeypatch.setattr(replacer._Engines, "move", move)
    publish = replacer._Engines.publish_helper

    def helper(engines: replacer._Engines, files: dict[str, bytes]) -> None:
        with (
            pytest.raises(Refusal) as error,
            store.session_lock(uuid4().hex, closing=False),
        ):
            pass
        refused.append(str(error.value))
        publish(engines, files)

    monkeypatch.setattr(replacer._Engines, "publish_helper", helper)
    bench.replace()
    assert refused == ["session_busy"] * 3


@pytest.mark.parametrize("damage", ["mode", "missing", "link", "builder", "folder"])
def test_a_damaged_engine_is_deleted_only_when_the_owner_says_so(
    bench: Bench, damage: str
) -> None:
    bench.replace()
    target = bench.engine / "scripts/retrieval_search.py"
    if damage == "mode":
        target.chmod(0o644)
    elif damage == "folder":
        target.parent.chmod(0o700)
    elif damage == "missing":
        target.unlink()
    elif damage == "link":
        shutil.rmtree(bench.engine)
        bench.engine.symlink_to(bench.previous)
    else:
        builder = bench.engine / "scripts/retrieval_service.py"
        builder.chmod(0o644)
        builder.write_text("print('rubbish')\n")
        builder.chmod(0o444)
    with pytest.raises(installer.InstallRefusal, match="replace_engine_damaged"):
        bench.replace()
    assert bench.engine.is_symlink() or target.exists() or damage == "missing"
    result = bench.replace(damaged=True)
    assert result["previous_engine"] == replacer.engine_digest(OLD)
    assert bench.shows(bench.engine, NEW)
    assert bench.shows(bench.previous, OLD)
    assert bench.tidy()


def test_a_damaged_engine_can_be_replaced_by_the_previous_one(bench: Bench) -> None:
    kept = str(bench.replace()["previous_engine"])
    (bench.engine / "scripts/retrieval_service.py").unlink()
    assert bench.restore(kept)["engine_restored"] is True
    assert bench.shows(bench.engine, OLD)


def test_a_damaged_previous_engine_is_not_restored(bench: Bench) -> None:
    kept = str(bench.replace()["previous_engine"])
    (bench.previous / "scripts/retrieval_search.py").unlink()
    with pytest.raises(installer.InstallRefusal, match="replace_previous_unusable"):
        bench.restore(kept)
    assert bench.shows(bench.engine, NEW)
    assert bench.replace()["previous_engine"] is None


def test_an_archive_of_another_file_list_changes_nothing(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The command and the archive must come from the same commit."""
    shorter = tuple(name for name in service.ENGINE_FILES if name != "Makefile")
    monkeypatch.setattr(installer, "ENGINE_FILES", shorter)
    with pytest.raises(installer.InstallRefusal, match="replace_engine_incomplete"):
        bench.replace()
    assert bench.shows(bench.engine, OLD)
    assert not bench.previous.exists()
    assert {path.name for path in (bench.root / "opt").iterdir()} == {"popcorntv"}


@pytest.mark.parametrize("kind", ["link", "folder"])
def test_an_unsafe_helper_is_refused_before_any_change(bench: Bench, kind: str) -> None:
    bench.helper.unlink()
    if kind == "link":
        bench.helper.symlink_to(REPO / HELPER_SOURCE)
    else:
        bench.helper.mkdir()
    with pytest.raises(installer.InstallRefusal, match="replace_helper_unsafe"):
        bench.replace()
    assert bench.shows(bench.engine, OLD)
    assert not bench.previous.exists()


def test_a_missing_helper_is_left_to_the_installer(bench: Bench) -> None:
    bench.helper.unlink()
    bench.replace()
    assert not bench.helper.exists()
    bench.install_new(uuid4().hex)
    assert bench.helper.read_bytes() == NEW[HELPER_SOURCE]


def test_a_session_planned_with_the_old_engine_is_refused_by_the_new_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The start reads its own tree, so run its real check on what the new engine builds."""
    records = Records(tmp_path / "old", monkeypatch)
    records.require()
    new = tmp_path / "new"
    new.mkdir()
    installer.write_tree(new, NEW, lambda *_args: None)
    monkeypatch.setattr(service, "_ENGINE_SOURCE", new)
    with pytest.raises(Refusal, match="^session_package_mismatch$"):
        records.require()
    monkeypatch.setattr(service, "_ENGINE_SOURCE", REPO)
    template = config.load_template(records.token)
    template.require(records.storage, IDENTITY, STORAGE_ID)


def test_cli_refusals_and_answers(
    bench: Bench, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def call(*args: str) -> tuple[int, dict[str, object]]:
        code = replacer.main(args, root=bench.root)
        return code, json.loads(capsys.readouterr().out)

    assert replacer.main([], root=bench.root) == 2
    assert replacer.main(["--help"], root=bench.root) == 0
    capsys.readouterr()
    invalid = {"refused": "install_arguments_invalid"}
    assert call("restore", "--engine", "x") == (2, invalid)
    run = replacer.run
    monkeypatch.setattr(replacer, "run", partial(run, euid=lambda: 1000))
    assert call("restore") == (1, {"refused": "install_root_required"})
    monkeypatch.setattr(replacer, "run", partial(run, euid=lambda: 0))
    monkeypatch.setattr(installer, "_chown", lambda *_args: None)
    args = ("replace", "--archive", str(bench.new), "--sha256")
    assert call(*args, "0" * 64)[1] == {"refused": "install_archive_digest_mismatch"}
    gone = ("replace", "--archive", str(bench.new) + "x", "--sha256", "0" * 64)
    assert call(*gone) == (1, {"refused": "replace_unavailable"})
    kept = replacer.engine_digest(OLD)
    code, answer = call(*args, bench.new_digest)
    assert (code, answer["previous_engine"]) == (0, kept)
    needed = {"refused": "replace_confirmation_required", "previous_engine": kept}
    assert call("restore") == (1, needed)
    # Between the two renames, the answer says that no engine is installed.
    shutil.rmtree(bench.engine)
    assert call("restore") == (1, {**needed, "engine_missing": True})
    assert call("restore", "--engine", kept)[0] == 0
    monkeypatch.setattr(replacer, "restore", _interrupted)
    assert call("restore") == (1, {"refused": "replace_interrupted"})


def _interrupted(*_args: object) -> dict[str, object]:
    raise KeyboardInterrupt


def test_a_cut_while_two_engines_move_never_loses_the_previous_one(
    bench: Bench, tmp_path: Path
) -> None:
    """A is kept, B is installed, and C arrives: A may go only once B is kept."""
    bench.replace()
    name = "scripts/retrieval_search.py"
    third = {name: OLD[name] + b"#3\n"}
    archive = tmp_path / "third.tar"
    digest = _archive(archive, replace=third)
    saved = tmp_path / "saved"
    shutil.copytree(bench.root, saved)
    for number in range(1, 4):
        shutil.rmtree(bench.root)
        shutil.copytree(saved, bench.root)
        with pytest.MonkeyPatch.context() as patch:
            renames: list[str] = []
            real = os.rename

            def rename(
                source: Path,
                target: Path,
                renames: list[str] = renames,
                number: int = number,
                real: Callable[[Path, Path], None] = real,
            ) -> None:
                renames.append(str(target))
                if len(renames) == number:
                    raise Cut
                real(source, target)

            patch.setattr(os, "rename", rename)
            with pytest.raises(Cut):
                bench.replace(archive, digest)
        # Before B is kept, A comes back. After that, B does.
        kept = OLD if number < 3 else NEW
        assert bench.restore(replacer.engine_digest(kept))["engine_restored"] is True
        assert bench.shows(bench.engine, kept)
        assert bench.tidy()


def test_bytecode_left_by_root_is_not_a_damage(bench: Bench) -> None:
    bench.replace()
    for tree in (bench.engine, bench.previous):
        cache = tree / "scripts/__pycache__"
        cache.mkdir()
        (cache / "retrieval_search.cpython-313.pyc").write_bytes(b"bytecode")
    result = bench.replace()
    assert result["engine_replaced"] is False
    assert result["previous_engine"] == replacer.engine_digest(OLD)
    assert not list((bench.root / "opt").rglob("__pycache__"))


@pytest.mark.parametrize("failure", ["killed", "slow", "unreadable"])
def test_an_unproven_engine_is_never_deleted_without_the_owner(
    bench: Bench, failure: str
) -> None:
    """A builder killed once, or one bad read, says nothing about the engine itself."""
    with pytest.MonkeyPatch.context() as patch:
        if failure == "unreadable":
            real_read = installer.read_tree

            def read_tree(tree: Path) -> dict[str, bytes]:
                if tree == bench.engine:
                    raise OSError(5, "synthetic")
                return real_read(tree)

            patch.setattr(installer, "read_tree", read_tree)
        else:
            real_build = replacer._Engines.helper_of

            def helper_of(
                engines: replacer._Engines, name: str, files: dict[str, bytes]
            ) -> bytes:
                if name == service.ENGINE_ROOT:
                    if failure == "slow":
                        raise subprocess.TimeoutExpired("synthetic", 60)
                    raise installer.InstallRefusal("install_package_unavailable")
                return real_build(engines, name, files)

            patch.setattr(replacer._Engines, "helper_of", helper_of)
        with pytest.raises(installer.InstallRefusal, match="replace_engine_damaged"):
            bench.replace()
    assert bench.shows(bench.engine, OLD)
    assert bench.replace()["previous_engine"] == replacer.engine_digest(OLD)


def test_a_strict_umask_does_not_close_the_engine(bench: Bench) -> None:
    mask = os.umask(0o077)
    try:
        bench.replace()
    finally:
        os.umask(mask)
    folders = [bench.engine, *(p for p in bench.engine.rglob("*") if p.is_dir())]
    assert {stat.S_IMODE(folder.stat().st_mode) for folder in folders} == {0o755}


def test_every_folder_is_synced_before_the_first_move_and_after_each(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    real_rename, real_fsync = os.rename, os.fsync

    def rename(source: Path, target: Path) -> None:
        real_rename(source, target)
        events.append("rename " + str(Path(target).parent))

    def fsync(fd: int) -> None:
        real_fsync(fd)
        events.append("sync " + os.readlink(f"/proc/self/fd/{fd}"))

    monkeypatch.setattr(os, "rename", rename)
    monkeypatch.setattr(os, "fsync", fsync)
    bench.replace()
    first = next(i for i, event in enumerate(events) if event.startswith("rename"))
    staged = {event.partition(" ")[2] for event in events[:first]}
    base = str(bench.root / replacer._NEXT)
    folders = {f"{base}/{Path(name).parent}" for name in service.ENGINE_FILES}
    assert {folder.removesuffix("/.") for folder in folders} | {base} <= staged
    assert {f"{base}/{name}" for name in service.ENGINE_FILES} <= staged
    for number, event in enumerate(events):
        if event.startswith("rename"):
            assert events[number + 1] == event.replace("rename", "sync")


def test_a_half_written_copy_is_deleted_by_the_next_run(bench: Bench) -> None:
    left = bench.root / replacer._NEXT / "scripts"
    left.mkdir(parents=True)
    (left / "retrieval_search.py").write_text("half")
    bench.replace()
    assert bench.shows(bench.engine, NEW)
    assert bench.tidy()
