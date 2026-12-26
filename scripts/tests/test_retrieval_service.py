"""Check fixed lifetime artifacts offline; no service installation, manager call or root execution."""

from __future__ import annotations

import hashlib
import io
import json
import modulefinder
import subprocess
from pathlib import Path, PurePosixPath
from unittest.mock import patch
from uuid import uuid4

import pytest
import retrieval_service as service
from retrieval_lifetime import LifetimeRefusal, generation_path


def test_package_binds_exact_files_and_protects_native_from_writer_kill() -> None:
    token = uuid4().hex
    package = service.build_lifetime_service_package(token)
    assert package == service.build_lifetime_service_package(token)
    assert package["runtime_authorized"] is False
    assert package["writer_path"] == generation_path(token)
    assert package["writer_parent"] == PurePosixPath(package["writer_path"]).name
    assert len(package["native_unit"]) <= 64
    assert len(package["writer_parent"]) <= 64
    count = 4 + len(service.ENGINE_FILES)
    assert len(package["files"]) == count
    assert len({file["path"] for file in package["files"]}) == count
    for file in package["files"]:
        assert not file["path"].startswith("/")
        assert ".." not in PurePosixPath(file["path"]).parts
        assert file["mode"] == "0444"
        assert hashlib.sha256(file["content"].encode()).hexdigest() == file["sha256"]
    helper, drop_in, writer, base = package["files"][:4]
    assert (
        helper["content"]
        == Path(service.__file__).with_name("retrieval_lifetime.py").read_text()
    )
    assert "Slice=system.slice\n" in drop_in["content"]
    assert "User=1000\nGroup=1000\n" in drop_in["content"]
    assert "Restart=no\n" in drop_in["content"]
    assert "KillMode=control-group\n" in drop_in["content"]
    assert (
        f"BindsTo={package['native_unit']}\nAfter={package['native_unit']}\n"
        in writer["content"]
    )
    # This package deliberately cannot invent the native supervisor/bootstrap command.
    assert "ExecStart=" not in drop_in["content"]
    assert "[Install]" not in writer["content"]
    assert "DefaultDependencies=no" not in writer["content"]
    assert "engine installed from a verified archive" in " ".join(package["requires"])
    assert base["path"] == f"etc/systemd/system/{package['native_unit']}"
    assert base["content"] == (
        "[Unit]\nDescription=PopCornTV native retrieval engine\n"
        "Requires=docker.service\nAfter=docker.service\n"
        "[Service]\nType=simple\nUser=1000\nGroup=1000\n"
        f"ExecStart=/usr/bin/python3 -I /opt/popcorntv/scripts/retrieval_native_main.py --generation {token}\n"
        "RuntimeDirectory=popcorntv-retrieval\nRuntimeDirectoryMode=0700\n"
        "KillMode=control-group\nRestart=no\n"
    )
    # Only the generation varies; no [Install] section, so nothing enables it at boot.
    assert "[Install]" not in base["content"]


def test_base_unit_is_bound_by_the_package_digest() -> None:
    token = uuid4().hex
    package = service.build_lifetime_service_package(token)
    changed = json.loads(json.dumps(package))
    changed["package_digest"] = ""
    changed["files"][3]["content"] = changed["files"][3]["content"].replace(
        "Restart=no", "Restart=always"
    )
    assert (
        hashlib.sha256(
            json.dumps(changed, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        != package["package_digest"]
    )
    other = service.build_lifetime_service_package(uuid4().hex)
    assert other["files"][3]["content"] != package["files"][3]["content"]


def test_only_two_fixed_privileged_roles_and_no_ignored_failure() -> None:
    token = uuid4().hex
    package = service.build_lifetime_service_package(token)
    drop_in = package["files"][1]["content"].splitlines()
    assert [line for line in drop_in if line.startswith("Exec")] == [
        "ExecStartPre=",
        f"ExecStartPre=+/usr/bin/python3 -I /{service.HELPER_PATH} --consume-admission {token}",
        "ExecStopPost=",
        f"ExecStopPost=+/usr/bin/python3 -I /{service.HELPER_PATH} --withdraw {token}",
    ]
    assert not any(
        "/bin/sh" in line or " -c " in line or "=-" in line for line in drop_in
    )


def test_digest_binds_generation_paths_modes_and_content() -> None:
    original = service.build_lifetime_service_package(uuid4().hex)
    changed = json.loads(json.dumps(original))
    digest = changed.pop("package_digest")
    changed["package_digest"] = ""
    assert (
        hashlib.sha256(
            json.dumps(changed, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        == digest
    )
    changed["files"][0]["mode"] = "0644"
    assert (
        hashlib.sha256(
            json.dumps(changed, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        != digest
    )
    assert (
        service.build_lifetime_service_package(uuid4().hex)["package_digest"] != digest
    )


@pytest.mark.parametrize(
    "token", ["../bad", str(uuid4()), "a" * 32, "", uuid4().hex.upper()]
)
def test_generation_cannot_inject_commands_or_select_paths(token: str) -> None:
    with pytest.raises(LifetimeRefusal, match="generation_invalid"):
        service.build_lifetime_service_package(token)


def test_default_cli_is_plan_and_writes_no_files(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.argv", ["retrieval_service.py"])
    assert service.main() == 0
    assert json.loads(capsys.readouterr().out) == {
        "operation": "plan",
        "runtime_authorized": False,
    }
    assert not list(tmp_path.iterdir())


def test_package_cli_publishes_only_stdout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    token = uuid4().hex
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.argv", ["retrieval_service.py", "--generation", token])
    assert service.main() == 0
    assert json.loads(
        capsys.readouterr().out
    ) == service.build_lifetime_service_package(token)
    assert not list(tmp_path.iterdir())


def test_cli_refusal_does_not_expose_paths(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        "sys.argv", ["retrieval_service.py", "--generation", "/secret/path"]
    )
    assert service.main() == 1
    assert json.loads(capsys.readouterr().out) == {
        "refused": "lifetime_generation_invalid"
    }


@pytest.mark.parametrize("ordering_cycle", [False, True])
def test_systemd_parser_verifies_offline_graph_and_detects_broken_ordering(
    tmp_path: Path, ordering_cycle: bool
) -> None:
    package = service.build_lifetime_service_package(uuid4().hex)
    for file in package["files"]:
        target = tmp_path / file["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(file["content"])
        target.chmod(int(file["mode"], 8))
    units = tmp_path / "etc/systemd/system"
    for name in ("shutdown.target", "sysinit.target", "basic.target"):
        (units / name).write_text(
            "[Unit]\nDescription=Offline fixture target\nDefaultDependencies=no\n"
        )
    (units / "docker.service").write_text(
        "[Unit]\nDescription=Offline fixture daemon\n"
        "[Service]\nType=simple\nExecStart=/usr/bin/true\n"
    )
    # The parser reads the packaged base unit; neither it nor any command is executed.
    if ordering_cycle:
        unit = units / package["native_unit"]
        unit.chmod(0o644)
        unit.write_text(
            unit.read_text().replace(
                "After=docker.service\n",
                "After=docker.service\nAfter=" + package["writer_parent"] + "\n",
            )
        )
    for name in ("usr/bin/true", "usr/bin/python3"):
        executable = tmp_path / name
        executable.parent.mkdir(parents=True, exist_ok=True)
        executable.write_bytes(b"")
        executable.chmod(0o755)
    result = subprocess.run(
        [
            "/usr/bin/systemd-analyze",
            "--generators=no",
            "--recursive-errors=yes",
            "--root",
            str(tmp_path),
            "verify",
            "/etc/systemd/system/" + package["native_unit"],
            "/etc/systemd/system/" + package["writer_parent"],
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if ordering_cycle:
        assert result.returncode != 0
        assert "cycle" in result.stderr.lower()
    else:
        assert result.returncode == 0, result.stderr
        assert result.stderr == result.stdout == ""


@pytest.mark.parametrize("raw", [b"", b"x" * (64 * 1024 + 1), b"\xff"])
def test_cli_refuses_unavailable_or_invalid_helper_source(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], raw: bytes
) -> None:
    monkeypatch.setattr(
        "sys.argv", ["retrieval_service.py", "--generation", uuid4().hex]
    )
    with patch.object(Path, "open", return_value=io.BytesIO(raw)):
        assert service.main() == 1
    assert json.loads(capsys.readouterr().out) == {
        "refused": "lifetime_helper_unavailable"
    }


def _engine_closure() -> set[str]:
    scripts = Path(service.__file__).resolve().parent
    files: list[object] = []
    # The engine, the root session command, its uid 1000 steps and the source set-up.
    for name in ("native_main", "session", "session_steps", "indexer"):
        finder = modulefinder.ModuleFinder(path=[str(scripts)])
        finder.run_script(str(scripts / f"retrieval_{name}.py"))
        files.append(str(scripts / f"retrieval_{name}.py"))
        files += [getattr(item, "__file__", None) for item in finder.modules.values()]
    return {
        "scripts/" + Path(file).name
        for file in files
        if isinstance(file, str) and Path(file).resolve().parent == scripts
    }


def test_engine_files_are_the_exact_import_closure_and_its_data() -> None:
    modules = {path for path in service.ENGINE_FILES if path.endswith(".py")}
    assert modules == _engine_closure()
    assert set(service.ENGINE_FILES) - modules == {
        ".trivyignore.yaml",
        "Makefile",
        "deploy/local-retrieval/client-seccomp.json",
        "deploy/local-retrieval/compose.json",
        "deploy/local-retrieval/probes.json",
        "scripts/retrieval-network-read.sh",
    }
    assert list(service.ENGINE_FILES) == sorted(set(service.ENGINE_FILES))


def test_engine_files_are_measured_at_the_installed_layout() -> None:
    package = service.build_lifetime_service_package(uuid4().hex)
    root = Path(service.__file__).resolve().parents[1]
    engine = package["files"][4:]
    assert [file["path"] for file in engine] == [
        "opt/popcorntv/" + relative for relative in service.ENGINE_FILES
    ]
    for file, relative in zip(engine, service.ENGINE_FILES, strict=True):
        assert file["mode"] == "0444"
        assert file["content"] == (root / relative).read_text()
    # local_retrieval.ROOT is the parent of scripts/, so the installed tree reads its pins.
    assert service.ENTRYPOINT_PATH == "/opt/popcorntv/scripts/retrieval_native_main.py"
    assert package["kind"] == "popcorntv-lifetime-service-package-v2"


def test_any_engine_drift_changes_the_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = uuid4().hex
    original = service.build_lifetime_service_package(token)["package_digest"]
    root = Path(service.__file__).resolve().parents[1]
    for relative in service.ENGINE_FILES:
        copy = tmp_path / relative
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes((root / relative).read_bytes())
    monkeypatch.setattr(service, "_ENGINE_SOURCE", tmp_path)
    assert service.build_lifetime_service_package(token)["package_digest"] == original
    drifted = tmp_path / "deploy/local-retrieval/compose.json"
    drifted.write_text(drifted.read_text() + " ")
    assert service.build_lifetime_service_package(token)["package_digest"] != original


@pytest.mark.parametrize("case", ["missing", "empty", "oversize", "binary"])
def test_unavailable_engine_file_is_refused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: str,
) -> None:
    root = Path(service.__file__).resolve().parents[1]
    for relative in service.ENGINE_FILES:
        copy = tmp_path / relative
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes((root / relative).read_bytes())
    target = tmp_path / "scripts/retrieval_search.py"
    if case == "missing":
        target.unlink()
    else:
        target.write_bytes(
            {
                "empty": b"",
                "oversize": b"#" * (service.ENGINE_FILE_LIMIT + 1),
                "binary": b"\xff",
            }[case]
        )
    monkeypatch.setattr(service, "_ENGINE_SOURCE", tmp_path)
    monkeypatch.setattr(
        "sys.argv", ["retrieval_service.py", "--generation", uuid4().hex]
    )
    assert service.main() == 1
    refused = json.loads(capsys.readouterr().out)["refused"]
    assert refused == "lifetime_engine_unavailable"
