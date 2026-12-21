"""Exercise the actual descriptor walk and config decoder with synthetic ownership."""

import os
import time
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
import retrieval_lifetime as lifetime
import retrieval_native_config as loader
from native_service_fixture import configuration
from retrieval_config import Refusal
from retrieval_native_service import NativeRuntimeConfiguration
from test_retrieval_authority import AuthorityFixture


@pytest.fixture
def provisioned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, NativeRuntimeConfiguration]:
    h = AuthorityFixture(tmp_path, monkeypatch)
    config = configuration(h, Path("/run/test/control.sock"))
    config = replace(
        config,
        credential=replace(
            config.credential, expires_at_ms=time.time_ns() // 1_000_000 + 60000
        ),
        search_credential=replace(
            config.search_credential,
            expires_at_ms=time.time_ns() // 1_000_000 + 60000,
        ),
    )
    root = tmp_path / "host"
    monkeypatch.setattr(loader, "_ROOT", root)
    monkeypatch.setattr(lifetime, "_ROOT_UID", os.getuid())
    monkeypatch.setattr(loader, "_GROUP", os.getgid())
    token = config.generation
    b = config.inspection_binding
    owner = lifetime.LifetimeBinding(
        token, b.installation_id, b.storage_id, b.client_id, str(uuid4()), "1", "2"
    )
    record = root / lifetime._RECORD_DIRECTORY / (token + ".json")
    record.parent.mkdir(parents=True)
    record.write_text(owner.encode())
    path = root / "etc/popcorntv/retrieval-native" / record.name
    path.parent.mkdir()
    for directory in (
        root,
        root / "etc",
        path.parent.parent,
        path.parent,
        record.parent,
    ):
        directory.chmod(0o755)
    record.chmod(0o444)
    path.write_bytes(loader._encode(config))
    path.chmod(0o440)
    return path, config


def test_load(provisioned: tuple[Path, NativeRuntimeConfiguration]) -> None:
    path, config = provisioned
    assert loader.load_native_configuration(path.stem) == config


@pytest.mark.parametrize(
    "case",
    [
        "token",
        "scope",
        "generation",
        "extra",
        "duplicate",
        "expired",
        "path",
        "key",
        "network",
        "mode",
        "parent",
        "group",
        "owner",
        "symlink",
        "hardlink",
        "oversize",
        "missing",
        "invalid",
        "truncated",
        "search-key",
        "search-name",
        "search-absent",
        "port",
        "kind",
    ],
)
def test_refuse(
    provisioned: tuple[Path, NativeRuntimeConfiguration],
    case: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path, config = provisioned
    token = path.stem
    raw = path.read_bytes()
    if case == "token":
        token = "../" + token
    elif case == "mode":
        path.chmod(0o444)
    elif case == "parent":
        path.parent.chmod(0o777)
    elif case == "group":
        monkeypatch.setattr(loader, "_GROUP", os.getgid() + 1)
    elif case == "owner":
        monkeypatch.setattr(lifetime, "_ROOT_UID", os.getuid() + 1)
    elif case == "symlink":
        path.symlink_to(path.rename(path.with_suffix(".other")))
    elif case == "hardlink":
        path.with_suffix(".other").hardlink_to(path)
    elif case == "missing":
        path.rename(path.with_suffix(".other"))
    else:
        changes = {
            "scope": raw.replace(
                config.inspection_binding.client_id.encode(), b"9" * 64
            ),
            "generation": raw.replace(token.encode(), uuid4().hex.encode()),
            "extra": b'{"runtime_authorized":true,' + raw[1:],
            "duplicate": b'{"project_id":101,' + raw[1:],
            "expired": loader._encode(
                replace(config, credential=replace(config.credential, expires_at_ms=1)),
            ),
            "path": raw.replace(b"/run/test", b"/run/../test"),
            "key": raw.replace(config.credential.key.hex().encode(), b"00"),
            "network": raw.replace(b'"rules_v6":', b'"rules_v6":null,"unused":'),
            "oversize": b"x" * (loader._LIMIT + 1),
            "invalid": b"[]",
            "truncated": raw[:-2],
            "search-key": raw.replace(
                config.search_credential.key.hex().encode(),
                config.credential.key.hex().encode(),
            ),
            "search-name": raw.replace(
                b'"composed-search-test"', b'"composed-lifecycle-test"'
            ),
            "search-absent": raw.replace(b'"search_credential":', b'"unused":'),
            "port": raw.replace(b'"prowlarr_port":9696', b'"prowlarr_port":0'),
            "kind": raw.replace(b"native-config-v4", b"native-config-v3"),
        }
        path.chmod(0o600)
        path.write_bytes(changes[case])
        path.chmod(0o440)
    with pytest.raises(Refusal, match="^native_configuration_unavailable$"):
        loader.load_native_configuration(token)
