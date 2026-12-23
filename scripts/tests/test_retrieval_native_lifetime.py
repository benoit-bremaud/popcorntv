"""Measure synthetic kernel and manager state without invoking host services."""

import os
import shutil
from pathlib import Path
from uuid import uuid4

import pytest
import retrieval_native_lifetime as observer
from retrieval_config import Refusal
from retrieval_service import build_lifetime_service_package
from retrieval_writer import WriterAnchor, WriterIncarnation
from test_retrieval_lifetime import AdmissionFixture


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "sibling",
        "nested",
        "extra",
        "direct",
        "reuse",
        "wrong-scope",
        "late-extra",
        "late-replace",
        "pid",
        "reload",
        "override",
        "dependency",
        "ordering",
        "duplicate",
        "missing",
        "marker",
        "replaced",
        "empty",
        "frozen",
        "foreign",
        "boot",
        "tampered",
        "mode",
        "permit",
        "owner",
        "moved",
        "late",
        "late-mode",
        "namespace",
        "unrecorded",
    ],
)
def test_observe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    f = AdmissionFixture(tmp_path, monkeypatch)
    f.consume()
    # Real Linux hides process 1 from the engine, so the measurement must not need it.
    shutil.rmtree(tmp_path / "proc/1")
    monkeypatch.setattr(observer, "_ROOT", tmp_path)
    package = build_lifetime_service_package(f.token)
    native = package["native_unit"]
    unit = package["writer_parent"]
    own = tmp_path / "proc/self/cgroup"
    own.write_text(f"0::/system.slice/{native}\n")
    for artifact in package["files"]:
        path = tmp_path / artifact["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        for directory in path.parents:
            if directory == tmp_path:
                break
            directory.chmod(0o755)
        path.write_text(artifact["content"])
        path.chmod(0o444)
    b = f.binding
    anchor = WriterAnchor(
        b.installation_id,
        b.client_id,
        b.storage_id,
        unit,
        f.path,
        b.boot_id,
        "test-daemon",
        "sha256:" + "c" * 64,
        int(b.device),
        int(b.inode),
        1,
        2,
    )
    client = WriterIncarnation(anchor, 101, 456)
    leaf = f.parent / ("docker-" + b.client_id + ".scope")
    leaf.mkdir()
    leaf.chmod(0o755)
    for folder, count, pids in ((f.parent, 1, ""), (leaf, 0, "101\n")):
        for name, value in (
            ("cgroup.stat", f"nr_descendants {count}\nnr_dying_descendants 0\n"),
            ("cgroup.procs", pids),
            ("cgroup.type", "domain\n"),
        ):
            (folder / name).write_text(value)
            (folder / name).chmod(0o644)
    proc = tmp_path / "proc/101"
    proc.mkdir()
    (proc / "cgroup").write_text(f"0::{f.path}/{leaf.name}\n")
    (proc / "stat").write_text("101 (client) S " + "0 " * 18 + "456 0\n")
    if case == "extra":
        (leaf / "cgroup.procs").write_text("101\n102\n")
    elif case == "sibling":
        (f.parent / "cgroup.stat").write_text("nr_descendants 2\n")
    elif case == "nested":
        (leaf / "cgroup.stat").write_text("nr_descendants 1\n")
    elif case == "direct":
        (f.parent / "cgroup.procs").write_text("102\n")
    elif case == "reuse":
        (proc / "stat").write_text("101 (client) S " + "0 " * 18 + "457 0\n")
    elif case == "wrong-scope":
        (proc / "cgroup").write_text("0::/other\n")
    marker = f.latch / "spent.json"
    helper = tmp_path / package["files"][0]["path"]
    if case == "marker":
        marker.chmod(0o600)
    elif case == "empty":
        f.events(False)
    elif case == "frozen":
        (f.parent / "cgroup.events").write_text("populated 1\nfrozen 1\n")
    elif case == "boot":
        (tmp_path / "proc/sys/kernel/random/boot_id").write_text(str(uuid4()))
    elif case == "tampered":
        helper.chmod(0o644)
        helper.write_text("changed")
        helper.chmod(0o444)
    elif case == "mode":
        helper.chmod(0o644)
    elif case == "permit":
        marker.write_text("{}")
    elif case == "namespace":
        (tmp_path / "proc/self/ns/mnt").unlink()
        (tmp_path / "proc/self/ns/mnt").symlink_to("mnt:[99]")
    elif case == "unrecorded":
        (f.latch / "host-namespaces").unlink()
    elif case == "owner":
        f.record.write_text("{}")
    elif case == "moved":
        own.write_text("0::/system.slice/other.service\n")
    calls = []

    def execute(args: list[str], data: bytes, limit: int) -> bytes:
        assert args[:7] == [
            "/usr/bin/env",
            "-i",
            "LC_ALL=C",
            "/usr/bin/systemctl",
            "--system",
            "--no-pager",
            "show",
        ]
        assert not data
        assert limit == 16384
        name = args[-1]
        calls.append(name)
        values = {
            "Id": name,
            "LoadState": "loaded",
            "ActiveState": "active",
            "NeedDaemonReload": "yes" if case == "reload" else "no",
            "FragmentPath": "/etc/systemd/system/" + name,
        }
        if name == native:
            values.update(
                MainPID="0" if case == "pid" else str(os.getpid()),
                ControlGroup="/system.slice/" + native,
                SubState="running",
                User="1000",
                Group="1000",
                KillMode="control-group",
                Restart="no",
                DropInPaths="/etc/systemd/system/" + native + ".d/10-lifetime.conf",
            )
        else:
            values.update(
                ControlGroup=f.path,
                BindsTo="other.service" if case == "dependency" else native,
                After="basic.target"
                if case == "ordering"
                else "basic.target " + native,
                DropInPaths="/extra" if case == "override" else "",
            )
            if case == "replaced":
                marker.rename(f.latch / "previous")
                marker.mkdir(mode=0o700)
            if case == "late-extra":
                (leaf / "cgroup.procs").write_text("101\n102\n")
            if case == "late-replace":
                from shutil import copytree

                copytree(leaf.rename(tmp_path / "old"), leaf)
            if case == "late-mode":
                helper.chmod(0o644)
            if case == "late":
                f.events(False)
        assert set(args[-2].removeprefix("--property=").split(",")) == set(values)
        if case == "missing":
            del values["LoadState"]
        raw = "".join(f"{key}={value}\n" for key, value in values.items())
        return (raw + ("Id=" + name + "\n" if case == "duplicate" else "")).encode()

    if case == "valid":
        assert (
            observer.observe_native_lifetime(f.token, client, execute=execute)
            == package["package_digest"]
        )
        assert calls == [native, unit]
    else:
        with pytest.raises(Refusal, match="native_lifetime_unavailable"):
            observer.observe_native_lifetime(
                uuid4().hex if case == "foreign" else f.token, client, execute=execute
            )
    assert (f.parent / "cgroup.kill").read_bytes() == b""
