"""Exercise exact directory preservation with disposable files and the real rename boundary."""

from __future__ import annotations

from pathlib import Path

import pytest
import retrieval_archive as archive
from retrieval_config import Refusal

CLIENT = "b" * 64


def fixture(base: Path) -> tuple[Path, tuple[int, int], Path]:
    root = base / "retrieval"
    root.mkdir(mode=0o700)
    config = root / "config"
    config.mkdir(mode=0o700)
    (config / "saved-state").write_bytes(b"private saved state")
    return (
        root,
        archive.configuration_identity(root),
        root / ("retired-config-" + CLIENT),
    )


def test_archive_keeps_original_inode_contents_and_has_no_new_config(
    tmp_path: Path,
) -> None:
    root, identity, target = fixture(tmp_path)
    archive.archive_configuration(root, CLIENT, identity)
    assert not (root / "config").exists()
    status = target.stat()
    actual_identity = (status.st_dev, status.st_ino)
    assert actual_identity == identity
    assert (target / "saved-state").read_bytes() == b"private saved state"
    archive.observe_archived_configuration(root, CLIENT, identity)
    archive.archive_configuration(
        root, CLIENT, identity
    )  # Lost response is recoverable.
    assert (target / "saved-state").read_bytes() == b"private saved state"


@pytest.mark.parametrize(
    "kind",
    ["target", "missing", "source-link", "target-link", "permissions", "replacement"],
)
def test_ambiguous_endpoints_never_overwrite_or_create_config(
    tmp_path: Path, kind: str
) -> None:
    root, identity, target = fixture(tmp_path)
    config = root / "config"
    if kind == "target":
        target.mkdir(mode=0o700)
    elif kind == "missing":
        config.rename(root / "untracked")
    elif kind == "source-link":
        config.rename(root / "untracked")
        config.symlink_to(root / "untracked", target_is_directory=True)
    elif kind == "target-link":
        target.symlink_to(config, target_is_directory=True)
    elif kind == "permissions":
        config.chmod(0o755)
    else:
        config.rename(root / "untracked")
        config.mkdir(mode=0o700)
    with pytest.raises(Refusal):
        archive.archive_configuration(root, CLIENT, identity)
    with pytest.raises(Refusal):
        archive.observe_archived_configuration(root, CLIENT, identity)


def test_atomic_boundary_refuses_target_created_after_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, identity, target = fixture(tmp_path)
    original = archive._rename

    def race(fd: int, name: str) -> None:
        target.mkdir(mode=0o700)
        original(fd, name)

    monkeypatch.setattr(archive, "_rename", race)
    with pytest.raises(Refusal, match="archive_unconfirmed"):
        archive.archive_configuration(root, CLIENT, identity)
    assert target.is_dir()
    assert not list(target.iterdir())
    assert (root / "config/saved-state").read_bytes() == b"private saved state"


def test_recreated_source_invalidates_even_a_positive_archive(tmp_path: Path) -> None:
    root, identity, target = fixture(tmp_path)
    archive.archive_configuration(root, CLIENT, identity)
    (root / "config").mkdir(mode=0o700)
    with pytest.raises(Refusal, match="archive_changed"):
        archive.observe_archived_configuration(root, CLIENT, identity)
    assert target.is_dir()
