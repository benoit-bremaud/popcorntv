"""Install the engine into a temporary root; never as root, never on the host tree."""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import tarfile
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import install_retrieval_engine as installer
import pytest
import retrieval_service as service

REPO = Path(service.__file__).resolve().parents[1]


def _archive(
    path: Path,
    *,
    skip: str | None = None,
    extra: Callable[[tarfile.TarFile], None] | None = None,
    replace: dict[str, bytes] | None = None,
) -> str:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:") as archive:
        for relative in service.ENGINE_FILES:
            if relative == skip:
                continue
            content = (replace or {}).get(relative, (REPO / relative).read_bytes())
            info = tarfile.TarInfo(relative)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
        noise = b"ignored"
        info = tarfile.TarInfo("apps/server/package.json")
        info.size = len(noise)
        archive.addfile(info, io.BytesIO(noise))
        if extra:
            extra(archive)
    path.write_bytes(buffer.getvalue())
    return hashlib.sha256(buffer.getvalue()).hexdigest()


class Rig:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = tmp_path / "root"
        for name in ("opt", "etc/systemd/system", "usr/local/libexec"):
            (self.root / name).mkdir(parents=True)
        for directory in [self.root, *self.root.rglob("*")]:
            directory.chmod(0o755)
        self.archive = tmp_path / "engine.tar"
        self.digest = _archive(self.archive)
        self.owned: list[str | int] = []
        monkeypatch.setattr(installer, "_ROOT_UID", os.getuid())

    def chown(self, path: str | int, uid: int, gid: int) -> None:
        assert (uid, gid) == (0, 0)
        self.owned.append(path)

    def install(self, generation: str, **kwargs: object) -> dict[str, object]:
        options: dict[str, object] = {"chown": self.chown, "euid": lambda: 0}
        options.update(kwargs)
        return installer.install(
            self.root,
            self.archive,
            self.digest,
            generation,
            **options,  # type: ignore[arg-type]
        )


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(tmp_path, monkeypatch)


def test_fresh_install_places_the_tree_and_one_generation(rig: Rig) -> None:
    generation = uuid4().hex
    result = rig.install(generation)
    engine = rig.root / "opt/popcorntv"
    for relative in service.ENGINE_FILES:
        installed = engine / relative
        assert installed.read_bytes() == (REPO / relative).read_bytes()
        assert stat.S_IMODE(installed.stat().st_mode) == 0o444
    assert stat.S_IMODE(engine.stat().st_mode) == 0o755
    assert not list((rig.root / "opt").glob(".popcorntv-*"))
    assert not (engine / "apps").exists()
    assert not list(engine.rglob("__pycache__"))
    package = service.build_lifetime_service_package(generation)
    # The installed tree is byte-identical, so the measured digest is the reviewed one.
    assert result == {
        "generation": generation,
        "package_digest": package["package_digest"],
        "engine_installed": True,
        "next": "systemctl daemon-reload",
    }
    for entry in package["files"][:4]:
        unit = rig.root / entry["path"]
        assert unit.read_text() == entry["content"]
        assert stat.S_IMODE(unit.stat().st_mode) == 0o444
    assert len(rig.owned) >= len(service.ENGINE_FILES) + 4


def test_identical_tree_is_kept_for_a_second_generation(rig: Rig) -> None:
    first = rig.install(uuid4().hex)
    before = (rig.root / "opt/popcorntv").stat().st_ino
    second = rig.install(uuid4().hex)
    assert second["engine_installed"] is False
    assert second["package_digest"] != first["package_digest"]
    assert (rig.root / "opt/popcorntv").stat().st_ino == before


@pytest.mark.parametrize("change", ["content", "extra", "mode", "missing", "link"])
def test_a_different_installed_tree_is_refused(rig: Rig, change: str) -> None:
    rig.install(uuid4().hex)
    engine = rig.root / "opt/popcorntv/scripts"
    target = engine / "retrieval_search.py"
    engine.chmod(0o755)
    if change == "content":
        target.chmod(0o644)
        target.write_text("drift\n")
        target.chmod(0o444)
    elif change == "extra":
        (engine / "sitecustomize.py").write_text("")
        (engine / "sitecustomize.py").chmod(0o444)
    elif change == "mode":
        target.chmod(0o644)
    elif change == "missing":
        target.unlink()
    else:
        target.unlink()
        target.symlink_to(REPO / "scripts/retrieval_search.py")
    with pytest.raises(installer.InstallRefusal, match="install_engine_differs"):
        rig.install(uuid4().hex)


def test_same_generation_twice_refuses_without_overwriting(rig: Rig) -> None:
    generation = uuid4().hex
    rig.install(generation)
    unit = rig.root / f"etc/systemd/system/retrieval-native-{generation}.service"
    before = unit.read_bytes()
    with pytest.raises(installer.InstallRefusal, match="install_unit_exists"):
        rig.install(generation)
    assert unit.read_bytes() == before


def test_a_different_helper_is_refused_before_any_unit_is_written(rig: Rig) -> None:
    helper = rig.root / service.HELPER_PATH
    helper.parent.mkdir()
    helper.write_text("other\n")
    helper.chmod(0o444)
    generation = uuid4().hex
    with pytest.raises(installer.InstallRefusal, match="install_unit_exists"):
        rig.install(generation)
    assert not list((rig.root / "etc/systemd/system").glob(f"*{generation}*"))


def test_non_root_is_refused_before_reading(rig: Rig) -> None:
    rig.archive.unlink()
    with pytest.raises(installer.InstallRefusal, match="install_root_required"):
        rig.install(uuid4().hex, euid=lambda: 1000)


def test_digest_mismatch_installs_nothing(rig: Rig) -> None:
    rig.digest = "0" * 64
    with pytest.raises(installer.InstallRefusal, match="digest_mismatch"):
        rig.install(uuid4().hex)
    assert list((rig.root / "opt").iterdir()) == []


def _symlink(archive: tarfile.TarFile) -> None:
    info = tarfile.TarInfo("scripts/retrieval_search.py")
    info.type = tarfile.SYMTYPE
    info.linkname = "/etc/shadow"
    archive.addfile(info)


def _duplicate(archive: tarfile.TarFile) -> None:
    content = b"print('second copy')\n"
    info = tarfile.TarInfo("scripts/retrieval_search.py")
    info.size = len(content)
    archive.addfile(info, io.BytesIO(content))


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"skip": "scripts/retrieval_search.py"}, "install_archive_member_invalid"),
        ({"extra": _duplicate}, "install_archive_member_invalid"),
        (
            {"skip": "scripts/retrieval_search.py", "extra": _symlink},
            "install_archive_member_invalid",
        ),
        (
            {"replace": {"scripts/retrieval_search.py": b""}},
            "install_archive_member_invalid",
        ),
        (
            {
                "replace": {
                    "scripts/retrieval_search.py": b"#"
                    * (service.ENGINE_FILE_LIMIT + 1)
                }
            },
            "install_archive_member_invalid",
        ),
    ],
)
def test_invalid_members_are_refused(
    rig: Rig, kwargs: dict[str, object], reason: str
) -> None:
    rig.digest = _archive(rig.archive, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(installer.InstallRefusal, match=reason):
        rig.install(uuid4().hex)
    assert list((rig.root / "opt").iterdir()) == []


def test_not_a_tar_is_refused(rig: Rig) -> None:
    rig.archive.write_bytes(b"not a tar archive" * 64)
    rig.digest = hashlib.sha256(rig.archive.read_bytes()).hexdigest()
    with pytest.raises(installer.InstallRefusal, match="install_archive_invalid"):
        rig.install(uuid4().hex)


def test_symlinked_archive_is_not_followed(rig: Rig, tmp_path: Path) -> None:
    link = tmp_path / "link.tar"
    link.symlink_to(rig.archive)
    rig.archive = link
    with pytest.raises(OSError):
        rig.install(uuid4().hex)


def test_group_writable_parent_is_refused(rig: Rig) -> None:
    (rig.root / "opt").chmod(0o775)
    with pytest.raises(installer.InstallRefusal, match="install_destination_unsafe"):
        rig.install(uuid4().hex)
    assert list((rig.root / "opt").iterdir()) == []


def test_a_failed_placement_leaves_no_staging(rig: Rig) -> None:
    def failing(path: str | int, uid: int, gid: int) -> None:
        raise PermissionError

    with pytest.raises(PermissionError):
        rig.install(uuid4().hex, chown=failing)
    assert list((rig.root / "opt").iterdir()) == []


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("generation", "install_package_unavailable"),
        ("kind", "install_package_unavailable"),
        ("engine", "install_package_mismatch"),
        ("path", "install_package_unavailable"),
        ("mode", "install_package_unavailable"),
        ("digest", "install_package_unavailable"),
    ],
)
def test_an_unexpected_package_is_refused(rig: Rig, change: str, reason: str) -> None:
    generation = uuid4().hex

    def build(root: Path, value: str) -> dict[str, object]:
        package = json.loads(json.dumps(installer.build_installed(root, value)))
        if change == "generation":
            package["generation"] = uuid4().hex
        elif change == "kind":
            package["kind"] = "popcorntv-lifetime-service-package-v1"
        elif change == "engine":
            package["files"][-1]["content"] += " "
        elif change == "path":
            package["files"][1]["path"] = "etc/../root/.ssh/authorized_keys"
        elif change == "mode":
            package["files"][1]["mode"] = "0644"
        else:
            package["package_digest"] = "true"
        return dict(package)

    with pytest.raises(installer.InstallRefusal, match=reason):
        rig.install(generation, build=build)
    if change != "digest":
        assert not list((rig.root / "etc/systemd/system").glob(f"*{generation}*"))


def test_cli_refusals_and_arguments(
    rig: Rig, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert installer.main(["--archive", str(rig.archive)], root=rig.root) == 2
    bad = ["--archive", str(rig.archive), "--sha256", "x", "--generation", "y"]
    assert installer.main(bad, root=rig.root) == 2
    assert json.loads(capsys.readouterr().out.splitlines()[-1]) == {
        "refused": "install_arguments_invalid"
    }
    args = [
        "--archive",
        str(rig.archive),
        "--sha256",
        "0" * 64,
        "--generation",
        uuid4().hex,
    ]
    monkeypatch.setattr("os.geteuid", lambda: 0)
    assert installer.main(args, root=rig.root) == 1
    output = capsys.readouterr().out
    assert json.loads(output) == {"refused": "install_archive_digest_mismatch"}
    assert str(rig.root) not in output
    args[1] = str(rig.root / "missing.tar")
    assert installer.main(args, root=rig.root) == 1
    assert json.loads(capsys.readouterr().out) == {"refused": "install_unavailable"}


def test_group_writable_installed_directory_is_a_different_tree(rig: Rig) -> None:
    rig.install(uuid4().hex)
    (rig.root / "opt/popcorntv/scripts").chmod(0o775)
    with pytest.raises(installer.InstallRefusal, match="install_engine_differs"):
        rig.install(uuid4().hex)


@pytest.mark.parametrize("case", ["directory", "oversize"])
def test_unreadable_archive_is_refused(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str
) -> None:
    if case == "directory":
        rig.archive = tmp_path / "folder"
        rig.archive.mkdir()
    else:
        monkeypatch.setattr(installer, "ARCHIVE_LIMIT", 1024)
    with pytest.raises(installer.InstallRefusal, match="install_archive_invalid"):
        rig.install(uuid4().hex)


@pytest.mark.parametrize("output", ["fail", "list"])
def test_a_failing_installed_builder_is_refused(rig: Rig, output: str) -> None:
    generation = uuid4().hex
    rig.install(uuid4().hex)
    builder = rig.root / "opt/popcorntv/scripts/retrieval_service.py"
    folder = builder.parent
    folder.chmod(0o755)
    builder.chmod(0o644)
    builder.write_text(
        "import sys\nsys.exit(3)\n" if output == "fail" else "print('[]')\n"
    )
    with pytest.raises(installer.InstallRefusal, match="install_package_unavailable"):
        installer.build_installed(rig.root, generation)


def test_real_chown_accepts_a_descriptor_and_a_path(tmp_path: Path) -> None:
    target = tmp_path / "file"
    target.write_text("")
    fd = os.open(target, os.O_RDONLY)
    try:
        installer._chown(fd, os.getuid(), os.getgid())
    finally:
        os.close(fd)
    installer._chown(str(target), os.getuid(), os.getgid())
    assert target.stat().st_uid == os.getuid()


def test_cli_success_prints_the_digest(
    rig: Rig, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    generation = uuid4().hex
    monkeypatch.setattr("os.geteuid", lambda: 0)
    monkeypatch.setattr(installer, "_chown", lambda *args: None)
    args = ["--archive", str(rig.archive), "--sha256", rig.digest]
    assert installer.main([*args, "--generation", generation], root=rig.root) == 0
    result = json.loads(capsys.readouterr().out)
    package = service.build_lifetime_service_package(generation)
    assert result["package_digest"] == package["package_digest"]
