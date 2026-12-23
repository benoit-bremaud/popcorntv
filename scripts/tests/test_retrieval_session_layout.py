"""Change real mounts inside a disposable user namespace; the host is never touched."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
import retrieval_session_layout as layout
from retrieval_config import Refusal

# Runs as root of a private namespace, on its own tmpfs.
REAL = """
import os, subprocess, sys
from pathlib import Path
import retrieval_session_layout as layout
storage = Path(sys.argv[1])
subprocess.run(["mount", "-t", "tmpfs", "-o", layout.FLAGS, "none", str(storage)], check=True)
root = storage / "retrieval"
downloads = root / "transfer/downloads"
for name in ("dispatch", "config", "prowlarr", "transfer/downloads"):
    (root / name).mkdir(parents=True)
(root / "resolv.conf").touch()

def writable(folder):
    try:
        (folder / "probe").write_text("x")
        (folder / "probe").unlink()
        return True
    except OSError:
        return False

for _ in range(2):
    layout.apply_runtime_layout(storage)
    assert [writable(root / n) for n in ("dispatch", "config", "prowlarr")] == [True] * 3
    (root / "resolv.conf").write_text("nameserver 127.0.0.1")
    assert not writable(downloads) and not writable(root) and not writable(storage)
rows = [r.split() for r in Path("/proc/self/mountinfo").read_text().splitlines()]
inside = [r for r in rows if r[4].startswith(str(storage))]
assert len(inside) == 5
assert all({"nosuid", "nodev", "noexec"} <= set(r[5].split(",")) for r in inside)
for _ in range(2):
    layout.apply_installation_layout(storage)
    assert writable(downloads) and writable(root)
layout.apply_runtime_layout(storage)
held = os.open(root / "config", os.O_RDONLY)
try:
    layout.apply_installation_layout(storage)
    raise SystemExit("a busy bind was accepted")
except layout.Refusal as error:
    assert str(error) == "session_layout_unconfirmed"
assert not writable(downloads)
os.close(held)
layout.apply_installation_layout(storage)
assert writable(downloads)
"""


def test_real_mounts_switch_both_ways_and_can_be_repeated(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            "unshare",
            "--user",
            "--map-root-user",
            "--mount",
            sys.executable,
            "-c",
            REAL,
            str(tmp_path),
        ],
        cwd=Path(layout.__file__).parent,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr


class Kernel:
    """Mount list double, able to stop after any command."""

    def __init__(self, storage: Path, cut: int = 1000) -> None:
        self.mounts = [Path("/"), storage]
        self.cut = cut
        self.calls: list[list[str]] = []

    def run(self, args: list[str]) -> None:
        if len(self.calls) == self.cut:
            raise Refusal("synthetic_interruption")
        self.calls.append(args)
        if args[:2] == ["mount", "--bind"]:
            self.mounts.append(Path(args[3]))
        elif args[0] == "umount":
            self.mounts.remove(Path(args[1]))


@pytest.mark.parametrize("cut", range(13))
def test_an_interrupted_change_is_finished_by_a_second_run(
    tmp_path: Path, cut: int
) -> None:
    kernel = Kernel(tmp_path, cut)
    with pytest.raises(Refusal, match="synthetic_interruption"):
        layout.apply_runtime_layout(
            tmp_path, run=kernel.run, mounted=lambda: kernel.mounts
        )
    read_only = [call for call in kernel.calls if call[2].startswith("remount,bind,ro")]
    assert not read_only
    kernel.cut = 1000
    layout.apply_runtime_layout(tmp_path, run=kernel.run, mounted=lambda: kernel.mounts)
    assert len(kernel.mounts) == 6
    assert kernel.calls[-1][2].startswith("remount,bind,ro")


@pytest.mark.parametrize("case", ["foreign", "stacked", "absent", "relative", "comma"])
def test_an_unknown_mount_is_refused_before_any_change(
    tmp_path: Path, case: str
) -> None:
    kernel = Kernel(tmp_path)
    storage = tmp_path
    if case == "foreign":
        kernel.mounts.append(tmp_path / "retrieval/transfer/downloads")
    elif case == "stacked":
        kernel.mounts.extend([tmp_path / "retrieval/config"] * 2)
    elif case == "absent":
        kernel.mounts.remove(tmp_path)
    elif case == "relative":
        storage = Path("relative")
    else:
        storage = tmp_path / "a,b"
        kernel.mounts.append(storage)
    for change in (layout.apply_runtime_layout, layout.apply_installation_layout):
        with pytest.raises(Refusal):
            change(storage, run=kernel.run, mounted=lambda: kernel.mounts)
    assert kernel.calls == []


def test_a_command_that_changes_nothing_is_not_believed(tmp_path: Path) -> None:
    mounts = [Path("/"), tmp_path]
    with pytest.raises(Refusal, match="^session_layout_unconfirmed$"):
        layout.apply_runtime_layout(
            tmp_path, run=lambda _args: None, mounted=lambda: mounts
        )


def test_a_link_is_refused_before_root_mounts_anything(tmp_path: Path) -> None:
    kernel = Kernel(tmp_path)
    (tmp_path / "retrieval").mkdir()
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "retrieval/config").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(Refusal, match="^session_layout_unsafe$"):
        layout.apply_runtime_layout(
            tmp_path, run=kernel.run, mounted=lambda: kernel.mounts
        )
    assert kernel.calls == []


def test_a_bind_that_lands_elsewhere_is_undone(tmp_path: Path) -> None:
    kernel = Kernel(tmp_path)
    before = list(kernel.mounts)

    def swapped(args: list[str]) -> None:
        if args[:2] == ["mount", "--bind"]:
            args = [*args[:3], str(tmp_path / "elsewhere")]
        kernel.run(args)

    with pytest.raises(Refusal, match="^session_layout_unconfirmed$"):
        layout.apply_runtime_layout(
            tmp_path, run=swapped, mounted=lambda: kernel.mounts
        )
    assert kernel.mounts == before


def test_a_bind_stacked_on_another_mount_is_undone(tmp_path: Path) -> None:
    kernel = Kernel(tmp_path)
    before = list(kernel.mounts)

    def swapped(args: list[str]) -> None:
        if args[:2] == ["mount", "--bind"]:
            args = [*args[:3], str(tmp_path)]
        kernel.run(args)

    with pytest.raises(Refusal, match="^session_layout_unconfirmed$"):
        layout.apply_runtime_layout(
            tmp_path, run=swapped, mounted=lambda: kernel.mounts
        )
    assert kernel.mounts == before


@pytest.mark.parametrize(
    "apply", [layout.apply_runtime_layout, layout.apply_installation_layout]
)
def test_a_layout_that_does_not_hold_is_refused(
    tmp_path: Path, apply: Callable[..., None]
) -> None:
    kernel = Kernel(tmp_path)
    layout.apply_runtime_layout(tmp_path, run=kernel.run, mounted=lambda: kernel.mounts)
    late = [tmp_path] if apply is layout.apply_runtime_layout else list(kernel.mounts)
    answers = iter([list(kernel.mounts), late])
    with pytest.raises(Refusal, match="^session_layout_unconfirmed$"):
        apply(tmp_path, run=kernel.calls.append, mounted=lambda: next(answers))


def test_a_failed_command_is_a_refusal(tmp_path: Path) -> None:
    with pytest.raises(Refusal, match="^session_layout_unconfirmed$"):
        layout._run(["umount", str(tmp_path / "missing")])
