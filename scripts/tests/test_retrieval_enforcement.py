"""Exercise the production enforcement reader: every fact True only from its own measurement."""

from __future__ import annotations

import errno
import json
import os
import shutil
import stat
from collections.abc import Callable
from dataclasses import fields, replace
from pathlib import Path
from typing import Never

import local_retrieval as runtime
import native_service_fixture
import pytest
import retrieval_enforcement as enforcement
import retrieval_lifetime as lifetime
import retrieval_native_config as loader
from cache_quota_inspection import (
    ProjectQuotaReading,
    QuotaRefusal,
)
from native_service_fixture import composed, configuration
from retrieval_authority import NativeEnforcementObservation
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding
from retrieval_native_service import (
    EnforcementParts,
    NativeRuntimeConfiguration,
    compose_native_service,
)
from retrieval_network import RegistrationNetworkObservation, WritableNetworkObservation
from retrieval_view import WritableViewObservation, _read
from test_retrieval_authority import AuthorityFixture

DEVICE = os.makedev(0, 38)
FACTS = (
    "physical_quota_qualified",
    "all_writers_guarded",
    "lifetime_qualified",
    "source_policy_enforced",
    "rate_policy_enforced",
)


def _stat(mode: int, *, uid: int = 0, device: int = DEVICE) -> os.stat_result:
    return os.stat_result((mode, 4242, device, 1, uid, 0, 0, 0, 0, 0))


class Rig:
    """Real fixture writer, view and network readers; fake kernel quota, stat and client."""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.h = h = AuthorityFixture(base, monkeypatch)
        self.config: NativeRuntimeConfiguration = replace(
            configuration(h, Path("/run/test/control.sock")), maximum_rate=1024 * 100
        )
        # The reader's host /proc is a copy: changing it never disturbs the view readers.
        # The guarded fixture already reports Seccomp 2 with two filters for pid 101.
        self.proc = base / "host-proc"
        shutil.copytree(h.view.proc, self.proc, symlinks=True)
        # The view fixture records the real device of tmp_path; the stat fake reports DEVICE.
        synthetic = f"{os.major(DEVICE)}:{os.minor(DEVICE)}"
        for mountinfo in self.proc.glob("*/mountinfo"):
            lines = [line.split(" ") for line in mountinfo.read_text().splitlines()]
            for parts in lines:
                if len(parts) > 2 and parts[2] == h.view.device_text:
                    parts[2] = synthetic
            mountinfo.write_text("".join(" ".join(parts) + "\n" for parts in lines))
        self.guard = _stat(stat.S_IFREG | 0o755)
        self.root = _stat(stat.S_IFDIR | 0o700, uid=1000)
        self.preferences: dict[str, object] = {
            "dl_limit": 51200,
            "alt_dl_limit": 102400,
        }
        self.reading = ProjectQuotaReading(DEVICE, 101, 4096, 4096, 0, 100, 100, 0)
        self.record: dict[str, object] = {
            "device": DEVICE,
            "filesystemUuid": h.binding.storage_id,
            "generation": self.config.generation,
            "hardBytes": 4096,
            "hardInodes": 100,
            "kernelRelease": "6.1.0-synthetic",
            "kind": enforcement.QUALIFICATION_KIND,
            "projectId": 101,
        }
        self.qualification: Callable[[], bytes] = self.encoded
        self.digest = "a" * 64
        self.lifetime: Callable[[object], str] = lambda _writer: self.digest
        self.password = "synthetic-password"
        self.network: Callable[[DispatchBinding], RegistrationNetworkObservation] = (
            h.network.observe_locked
        )
        self.writable: Callable[[DispatchBinding], WritableNetworkObservation] = (
            self.unavailable
        )
        self.calls: list[str] = []

    def encoded(self) -> bytes:
        return (
            json.dumps(self.record, sort_keys=True, separators=(",", ":")) + "\n"
        ).encode()

    @staticmethod
    def unavailable(*_args: object) -> Never:
        raise Refusal("synthetic_unavailable")

    def stat_path(self, path: Path) -> os.stat_result:
        if path == self.config.installation_root / "transfer/downloads":
            return self.root
        if path == self.proc / "101/root/usr/local/bin/client-prowlarr-guard":
            return self.guard
        raise FileNotFoundError(path)

    def quota(
        self,
        binding: DispatchBinding,
        network: enforcement.NetworkObservation,
        root: os.stat_result,
        deadline: float,
    ) -> ProjectQuotaReading:
        assert binding == self.h.binding
        assert deadline == self.h.elapsed + 5
        assert root == self.root
        return self.reading

    def http(self, args: list[str], data: bytes, _limit: int) -> bytes:
        assert args[-1] == "/usr/local/bin/client-http-guard"
        config = data.decode()
        if "/auth/login" in config:
            self.calls.append("login")
            return b"HTTP/1.1 200 OK\r\nSet-Cookie: SID=synthetic; HttpOnly\r\n\r\nOk."
        assert "/api/v2/app/preferences" in config
        self.calls.append("preferences")
        return b"HTTP/1.1 200 OK\r\n\r\n" + json.dumps(self.preferences).encode()

    def reader(self) -> enforcement.ProductionEnforcementReader:
        h = self.h
        return enforcement.ProductionEnforcementReader(
            self.config,
            writer=h.service.running_incarnation_locked,
            readonly_network=lambda binding: self.network(binding),
            writable_network=lambda binding: self.writable(binding),
            lifetime=lambda writer: self.lifetime(writer),
            password=lambda: self.password,
            execute=self.http,
            proc=self.proc,
            stat_path=self.stat_path,
            quota=self.quota,
            qualification=lambda: self.qualification(),
            kernel_release=lambda: "6.1.0-synthetic",
            now=lambda: h.now,
            monotonic=lambda: h.elapsed,
        )

    def observe(self, destination: object = None) -> NativeEnforcementObservation:
        with runtime.locked(self.h.root):
            return self.reader()(self.h.binding, destination, self.h.elapsed)  # type: ignore[arg-type]


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(tmp_path, monkeypatch)


def _facts(observed: NativeEnforcementObservation) -> dict[str, bool]:
    return {fact: getattr(observed, fact) for fact in FACTS}


def _only_false(observed: NativeEnforcementObservation, *names: str) -> None:
    assert _facts(observed) == {fact: fact not in names for fact in FACTS}


def test_every_fact_is_measured_true(rig: Rig) -> None:
    observed = rig.observe()
    assert _facts(observed) == dict.fromkeys(FACTS, True)
    writer = observed.writer
    assert (writer.pid, writer.start_ticks) == (101, 42)
    assert observed.profile == rig.config.guard
    assert (observed.root_device, observed.root_inode) == (DEVICE, 4242)
    assert observed.project_id == 101
    assert observed.observed_at_ms == rig.h.now
    assert rig.calls == ["login", "preferences"]


def test_search_bracket_observes_and_permits(rig: Rig) -> None:
    reader = rig.reader()
    with runtime.locked(rig.h.root):
        observed = reader.observe_network()
        assert isinstance(observed, RegistrationNetworkObservation)
        assert observed.binding == rig.config.inspection_binding
        assert reader.permit(observed) is True
        rig.digest = "b" * 64
        assert reader.permit(observed) is False
        rig.digest = "a" * 64
        rig.guard = _stat(stat.S_IFREG | 0o775)
        assert reader.permit(observed) is False
        assert reader.permit(None) is False  # type: ignore[arg-type]
        stranger = replace(observed.binding, client_id="c" * 64)
        assert reader.permit(replace(observed, binding=stranger)) is False


@pytest.mark.parametrize(
    "case",
    [
        "missing",
        "kind",
        "generation",
        "project",
        "kernel",
        "uuid",
        "device",
        "hard-bytes",
        "hard-inodes",
        "extra",
        "string-device",
        "not-canonical",
        "not-object",
        "reading-project",
        "reading-bytes",
        "quota-refused",
        "quota-device",
    ],
)
def test_physical_quota_needs_the_record_and_the_live_reading(
    rig: Rig, case: str
) -> None:
    changes: dict[str, tuple[str, object]] = {
        "kind": ("kind", "popcorntv-native-qualification-v0"),
        "generation": ("generation", "0" * 32),
        "project": ("projectId", 102),
        "kernel": ("kernelRelease", "6.1.0-other"),
        "uuid": ("filesystemUuid", "00000000-0000-4000-8000-000000000000"),
        "device": ("device", DEVICE + 1),
        "hard-bytes": ("hardBytes", 8192),
        "hard-inodes": ("hardInodes", 101),
        "extra": ("other", 1),
        "string-device": ("device", str(DEVICE)),
    }
    if case in changes:
        key, value = changes[case]
        rig.record[key] = value
    elif case == "missing":
        rig.qualification = lambda: rig.unavailable()
    elif case == "not-canonical":
        rig.qualification = lambda: json.dumps(rig.record).encode()
    elif case == "not-object":
        rig.qualification = lambda: b"[]\n"
    elif case == "reading-project":
        rig.reading = replace(rig.reading, project_id=0)
    elif case == "reading-bytes":
        rig.reading = replace(rig.reading, hard_bytes=8192)
    elif case == "quota-refused":

        def refused(*_args: object) -> Never:
            raise QuotaRefusal("synthetic")

        rig.quota = refused  # type: ignore[method-assign, assignment]
    elif case == "quota-device":
        rig.reading = replace(rig.reading, device=DEVICE + 1)
    observed = rig.observe()
    _only_false(observed, "physical_quota_qualified")
    expected_project = (
        0 if case in ("quota-refused", "quota-device", "reading-project") else 101
    )
    assert observed.project_id == expected_project


@pytest.mark.parametrize("project", [True, 102])
def test_unexpected_project_cannot_supply_identity(rig: Rig, project: int) -> None:
    rig.reading = replace(rig.reading, project_id=project)
    observed = rig.observe()
    _only_false(observed, "physical_quota_qualified")
    assert observed.project_id == 0


@pytest.mark.parametrize("case", ["mode", "absent", "oversize"])
def test_qualification_record_is_an_operator_file(
    rig: Rig,
    case: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    host = tmp_path / "host"
    directory = host / "etc/popcorntv/retrieval-native"
    directory.mkdir(parents=True)
    for folder in (host, host / "etc", directory.parent, directory):
        folder.chmod(0o755)
    monkeypatch.setattr(loader, "_ROOT", host)
    monkeypatch.setattr(lifetime, "_ROOT_UID", os.getuid())
    monkeypatch.setattr(loader, "_GROUP", os.getgid())
    path = directory / (rig.config.generation + ".qualification.json")
    path.write_bytes(rig.encoded())
    path.chmod(0o440)
    rig.qualification = lambda: loader.read_operator_file(
        path.name, enforcement.QUALIFICATION_LIMIT
    )
    assert rig.observe().physical_quota_qualified is True
    if case == "mode":
        path.chmod(0o444)
    elif case == "absent":
        path.unlink()
    else:
        path.chmod(0o640)
        path.write_bytes(b" " * (enforcement.QUALIFICATION_LIMIT + 1))
        path.chmod(0o440)
    _only_false(rig.observe(), "physical_quota_qualified")


def _unavailable_stat(path: Path) -> os.stat_result:
    raise FileNotFoundError(path)


def _mount(rig: Rig, pid: str) -> None:
    mountinfo = rig.proc / pid / "mountinfo"
    mountinfo.write_text(
        mountinfo.read_text() + "9 1 0:38 /retrieval /mnt rw - ext4 /dev/synthetic rw\n"
    )


@pytest.mark.parametrize(
    "case",
    [
        "extra-writer",
        "unreadable",
        "no-seccomp-filters",
        "one-filter",
        "duplicate-status",
        "wrong-cgroup",
        "writer-unmounted",
        "too-many",
    ],
)
def test_all_writers_refuses_every_unguarded_mount(
    rig: Rig, case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    proc = rig.proc
    status = proc / "101/status"
    if case == "extra-writer":
        _mount(rig, "201")
    elif case == "unreadable":
        entry = proc / "301"
        entry.mkdir()
        (entry / "mountinfo").write_text("")
        (entry / "mountinfo").chmod(0)
    elif case == "no-seccomp-filters":
        status.write_text(status.read_text().replace("Seccomp_filters:\t2\n", ""))
    elif case == "one-filter":
        status.write_text(status.read_text().replace("filters:\t2", "filters:\t1"))
    elif case == "duplicate-status":
        status.write_text(status.read_text() + "Seccomp:\t2\n")
    elif case == "wrong-cgroup":
        cgroup = proc / "101/cgroup"
        writer = cgroup.read_text().split("/")[1]
        cgroup.write_text(cgroup.read_text().replace(writer + "/", writer + "-x/"))
    elif case == "writer-unmounted":
        mountinfo = proc / "101/mountinfo"
        mountinfo.write_text(mountinfo.read_text().replace(" 0:38 ", " 0:37 "))
    else:
        monkeypatch.setattr(enforcement, "_MAX_PROCESSES", 1)
    _only_false(rig.observe(), "all_writers_guarded")


def _append(rig: Rig, pid: str, *lines: str) -> None:
    mountinfo = rig.proc / pid / "mountinfo"
    mountinfo.write_text(mountinfo.read_text() + "".join(line + "\n" for line in lines))


def _alias(identifier: int, root: str, options: str) -> str:
    return f"{identifier} 1 0:38 {root} /alias{identifier} {options} - ext4 /dev/synthetic rw"


def test_a_foreign_read_only_downloads_mount_is_not_a_writer(rig: Rig) -> None:
    _append(rig, "201", _alias(9, "/retrieval/transfer/downloads", "ro,nosuid,nodev"))
    assert rig.observe().all_writers_guarded is True


def test_a_foreign_writable_cache_on_a_disjoint_tree_is_not_a_writer(rig: Rig) -> None:
    _append(rig, "201", _alias(9, "/retrieval/application", "rw,nosuid,nodev"))
    assert rig.observe().all_writers_guarded is True


@pytest.mark.parametrize(
    "root",
    [
        "/",
        "/retrieval",
        "/retrieval/transfer",
        "/retrieval/transfer/downloads",
        "/retrieval/transfer/downloads/season",
    ],
)
def test_a_foreign_writable_parent_root_or_descendant_is_refused(
    rig: Rig, root: str
) -> None:
    _append(rig, "201", _alias(9, root, "rw,nosuid,nodev"))
    _only_false(rig.observe(), "all_writers_guarded")


@pytest.mark.parametrize("writable_first", [True, False])
def test_mixed_aliases_in_one_process_are_refused_in_both_orders(
    rig: Rig, writable_first: bool
) -> None:
    readonly = _alias(9, "/retrieval/transfer/downloads", "ro,nosuid,nodev")
    writable = _alias(10, "/retrieval/transfer/downloads/x", "rw,nosuid,nodev")
    _append(
        rig, "201", *((writable, readonly) if writable_first else (readonly, writable))
    )
    _only_false(rig.observe(), "all_writers_guarded")


@pytest.mark.parametrize(
    "line",
    [
        "garbage",
        "9 1 0:38 /retrieval/transfer/downloads /x rw,rw - ext4 /dev/synthetic rw",
        "9 1 0:38 /retrieval/transfer/downloads /x - ext4 /dev/synthetic rw",
        "1 1 0:38 /retrieval/transfer/downloads /x ro - ext4 /dev/synthetic rw",
        "9 1 0:38 /retrieval/../x /x ro - ext4 /dev/synthetic rw",
    ],
)
def test_a_malformed_mount_snapshot_is_never_a_guarded_writer(
    rig: Rig, line: str
) -> None:
    _append(rig, "201", line)
    _only_false(rig.observe(), "all_writers_guarded")


def test_the_guarded_writer_is_required_even_in_the_read_only_phase(rig: Rig) -> None:
    # The fixture client mounts downloads read-only: the writer is found by that alias.
    assert "ro" in (rig.proc / "101/mountinfo").read_text()
    status = rig.proc / "101/status"
    status.write_text(status.read_text().replace("Seccomp_filters:\t2\n", ""))
    _only_false(rig.observe(), "all_writers_guarded")


@pytest.mark.parametrize(
    ("status", "safe"),
    [
        ("Name:\tchild\nState:\tZ (zombie)\nThreads:\t1\n", True),
        ("State:\tZ (zombie)\n", False),
        ("State:\tZ (zombie)\nThreads:\t2\n", False),
        ("State:\tZ (zombie)\nThreads:\t1\nThreads:\t1\n", False),
        ("State:\tZ (zombie)\nThreads:\t1x\n", False),
        ("State:\tS (sleeping)\nThreads:\t1\n", False),
        ("State:\tZ (zombie)\nState:\tR (running)\nThreads:\t1\n", False),
        ("State:\tZombie\nThreads:\t1\n", False),
        ("", False),
        (None, False),
    ],
)
def test_failed_mount_read_requires_proof_of_exit(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, status: str | None, safe: bool
) -> None:
    entry = rig.proc / "401"
    entry.mkdir()
    if status is not None:
        (entry / "status").write_text(status)

    def read_proc(path: Path) -> str:
        if path == entry / "mountinfo":
            raise OSError(errno.EINVAL, "unavailable mount namespace")
        return _read(path)

    monkeypatch.setattr(enforcement, "_read", read_proc)
    assert rig.observe().all_writers_guarded is safe


def test_process_vanishes_during_mount_read(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = rig.proc / "401"
    entry.mkdir()

    def read_proc(path: Path) -> str:
        if path == entry / "mountinfo":
            entry.rmdir()
        return _read(path)

    monkeypatch.setattr(enforcement, "_read", read_proc)
    assert rig.observe().all_writers_guarded is True
    assert not entry.exists()


@pytest.mark.parametrize("pid", ["401", "101"])
def test_invalid_mount_bytes_cannot_hide_a_live_process_or_replace_the_writer(
    rig: Rig, pid: str
) -> None:
    entry = rig.proc / pid
    entry.mkdir(exist_ok=True)
    (entry / "mountinfo").write_bytes(b"\xff")
    (entry / "status").write_text(
        "State:\tZ (zombie)\nThreads:\t1\n"
        if pid == "101"
        else "State:\tR (running)\nThreads:\t1\n"
    )
    assert rig.observe().all_writers_guarded is False


def test_all_writers_skips_unrelated_processes(rig: Rig) -> None:
    entry = rig.proc / "401"
    entry.mkdir()
    (entry / "mountinfo").write_text("1 1 0:39 / / rw - ext4 /dev/other rw\n")
    assert rig.observe().all_writers_guarded is True


@pytest.mark.parametrize("case", ["mismatch", "unmeasured"])
def test_lifetime_needs_the_configured_package_digest(rig: Rig, case: str) -> None:
    if case == "mismatch":
        rig.digest = "b" * 64
    else:
        rig.lifetime = rig.unavailable
    _only_false(rig.observe(), "lifetime_qualified")


@pytest.mark.parametrize(
    "case",
    [
        "unset",
        "one-unset",
        "zero",
        "unlimited",
        "above",
        "boolean",
        "text",
        "login",
        "password",
        "authority",
    ],
)
def test_rate_needs_both_limits_within_the_maximum(rig: Rig, case: str) -> None:
    limits: dict[str, dict[str, object]] = {
        "unset": {},
        "one-unset": {"dl_limit": 51200},
        "zero": {"dl_limit": 0, "alt_dl_limit": 51200},
        "unlimited": {"dl_limit": -1, "alt_dl_limit": 51200},
        "above": {"dl_limit": 51200, "alt_dl_limit": 102401},
        "boolean": {"dl_limit": True, "alt_dl_limit": 51200},
        "text": {"dl_limit": "50", "alt_dl_limit": 51200},
    }
    if case in limits:
        rig.preferences = limits[case]
    elif case == "login":
        rig.http = rig.unavailable  # type: ignore[method-assign, assignment]
    elif case == "password":
        rig.password = ""
    else:
        original = rig.http

        def late(args: list[str], data: bytes, limit: int) -> bytes:
            rig.h.elapsed += 5
            return original(args, data, limit)

        rig.http = late  # type: ignore[method-assign, assignment]
    if case == "authority":
        _only_false(rig.observe(), "rate_policy_enforced", "physical_quota_qualified")
    else:
        _only_false(rig.observe(), "rate_policy_enforced")


def test_rate_boundary_is_the_maximum_in_bytes_per_second(rig: Rig) -> None:
    rig.preferences = {"dl_limit": 102400, "alt_dl_limit": 1}
    assert rig.observe().rate_policy_enforced is True


def _view_fields(view: object) -> dict[str, object]:
    return {field.name: getattr(view, field.name) for field in fields(view)}  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "case",
    [
        "guard-missing",
        "guard-directory",
        "guard-owner",
        "guard-writable",
        "guard-not-executable",
        "fingerprint",
        "stale-network",
        "stale-view",
        "future-network",
        "stale-handshake",
        "pid",
        "start-ticks",
        "view-binding",
        "network-unavailable",
    ],
)
def test_source_needs_the_guard_in_the_configured_fresh_namespace(
    rig: Rig, case: str
) -> None:
    real = rig.h.network.observe_locked
    now = rig.h.now
    guards = {
        "guard-directory": _stat(stat.S_IFDIR | 0o755),
        "guard-owner": _stat(stat.S_IFREG | 0o755, uid=1000),
        "guard-writable": _stat(stat.S_IFREG | 0o757),
        "guard-not-executable": _stat(stat.S_IFREG | 0o644),
    }
    if case in guards:
        rig.guard = guards[case]
    elif case == "guard-missing":
        rig.guard = None  # type: ignore[assignment]
        original = rig.stat_path

        def missing(path: Path) -> os.stat_result:
            if path.name == "client-prowlarr-guard":
                raise FileNotFoundError(path)
            return original(path)

        rig.stat_path = missing  # type: ignore[method-assign]
    elif case == "network-unavailable":
        rig.network = rig.unavailable
    else:

        def changed(binding: DispatchBinding) -> RegistrationNetworkObservation:
            observed = real(binding)
            view = observed.view
            other = replace(binding, namespace_id="net:[999]")
            return {
                "fingerprint": lambda: replace(observed, profile_fingerprint="0" * 64),
                "stale-network": lambda: replace(observed, observed_at_ms=now - 5001),
                "future-network": lambda: replace(observed, observed_at_ms=now + 1),
                "stale-view": lambda: replace(
                    observed, view=replace(view, observed_at_ms=now - 5001)
                ),
                "stale-handshake": lambda: replace(
                    observed,
                    handshake_at_ms=now - observed.maximum_handshake_age_ms - 1,
                ),
                "pid": lambda: replace(observed, view=replace(view, client_pid=201)),
                "start-ticks": lambda: replace(
                    observed, view=replace(view, client_start_ticks=43)
                ),
                "view-binding": lambda: replace(
                    observed, view=replace(view, binding=other)
                ),
            }[case]()

        rig.network = changed
    if case == "network-unavailable":
        _only_false(rig.observe(), "source_policy_enforced", "physical_quota_qualified")
    else:
        _only_false(rig.observe(), "source_policy_enforced")


def test_promotion_falls_back_to_the_writable_network(rig: Rig) -> None:
    real = rig.h.network.observe_locked

    def writable(binding: DispatchBinding) -> WritableNetworkObservation:
        observed = real(binding)
        view = WritableViewObservation(
            **_view_fields(observed.view),  # type: ignore[arg-type]
            guard_profile_fingerprint=rig.config.guard.fingerprint(),
        )
        return WritableNetworkObservation(
            observed.binding,
            observed.observed_at_ms,
            observed.profile_fingerprint,
            observed.handshake_at_ms,
            observed.maximum_handshake_age_ms,
            view,
        )

    rig.network = rig.unavailable
    rig.writable = writable
    assert rig.observe().source_policy_enforced is False
    assert rig.observe(rig.h.destination).source_policy_enforced is True


@pytest.mark.parametrize(
    ("case", "code"),
    [
        ("scope", "native_enforcement_scope"),
        ("image", "native_enforcement_profile_unmeasured"),
        ("root-missing", "native_enforcement_root_unmeasured"),
        ("root-file", "native_enforcement_root_unmeasured"),
    ],
)
def test_refuses_without_scope_profile_or_root(rig: Rig, case: str, code: str) -> None:
    binding = rig.h.binding
    if case == "scope":
        binding = replace(binding, namespace_id="net:[999]")
    elif case == "image":
        rig.config = replace(
            rig.config, guard=replace(rig.config.guard, image_id="sha256:" + "2" * 64)
        )
    elif case == "root-missing":
        rig.stat_path = _unavailable_stat  # type: ignore[method-assign]
    else:
        rig.root = _stat(stat.S_IFREG | 0o600)
    with runtime.locked(rig.h.root):
        reader = rig.reader()
        with pytest.raises(Refusal, match=f"^{code}$"):
            reader(binding, None, rig.h.elapsed)


def test_no_fact_is_true_without_its_measurement(rig: Rig) -> None:
    rig.qualification = lambda: rig.unavailable()
    rig.reading = None  # type: ignore[assignment]
    rig.digest = ""
    rig.network = rig.unavailable
    rig.preferences = {}
    for entry in rig.proc.iterdir():
        if entry.name.isdigit():
            (entry / "mountinfo").write_text("")
    observed = rig.observe()
    assert _facts(observed) == dict.fromkeys(FACTS, False)
    assert observed.project_id == 0


def _composed_reader(
    h: AuthorityFixture, monkeypatch: pytest.MonkeyPatch, helpers: list[str]
) -> enforcement.ProductionEnforcementReader:
    config = configuration(h, Path("/run/test/control.sock"))
    monkeypatch.setattr(loader, "_ROOT", h.root / "absent-host")
    monkeypatch.setattr(
        "retrieval_native_service.observe_native_lifetime",
        lambda *args, **kwargs: "a" * 64,
    )
    monkeypatch.setattr(
        enforcement, "observe_native_lifetime", lambda *args, **kwargs: "a" * 64
    )
    readers: list[enforcement.ProductionEnforcementReader] = []
    real = compose_native_service

    def capture(parts: EnforcementParts) -> enforcement.ProductionEnforcementReader:
        assert parts.configuration is config

        def execute(args: list[str], data: bytes, limit: int) -> bytes:
            if args[-1].startswith("/usr/local/bin/client-quota-"):
                helpers.append(args[-1])
            return parts.execute(args, data, limit)

        reader = enforcement.production_enforcement(replace(parts, execute=execute))
        readers.append(reader)
        return reader

    def compose(
        config: NativeRuntimeConfiguration, _factory: object, **kw: object
    ) -> object:
        view_stat = kw["view_stat"]

        def stat_path(path: Path) -> os.stat_result:
            # The fixture's view stat only knows the client's data mount.
            if path == h.view.proc / "101/root/data":
                return view_stat(path)  # type: ignore[operator, no-any-return]
            return path.lstat()

        return real(config, capture, **{**kw, "view_stat": stat_path})  # type: ignore[arg-type]

    monkeypatch.setattr(native_service_fixture, "compose_native_service", compose)
    composed(h, config)
    [reader] = readers
    return reader


@pytest.mark.parametrize("writable", [False, True])
@pytest.mark.parametrize(
    "case", ["ok", "refused", "project", "limits", "inodes", "expired"]
)
def test_enforcement_reads_live_limits_from_the_active_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, writable: bool, case: str
) -> None:
    rig = Rig(tmp_path, monkeypatch)
    h = rig.h
    helpers: list[str] = []
    reader = _composed_reader(h, monkeypatch, helpers)
    rig.record.update(device=h.view.device, kernelRelease=os.uname().release)
    monkeypatch.setattr(enforcement, "read_operator_file", lambda *_args: rig.encoded())
    if writable:
        mount = h.view.proc / "101/mountinfo"
        mount.write_text(h.view.root_mount + h.view.data_mount.replace(" ro,", " rw,"))
    if case == "project":
        h.kernel.project += 1
    elif case == "limits":
        h.kernel.hard += 1
    elif case == "inodes":
        original = h.kernel.exchange

        def changed(args: list[str], data: bytes, limit: int) -> bytes:
            return original(args, data, limit).replace(
                b'"hardInodes":"100"', b'"hardInodes":"101"'
            )

        monkeypatch.setattr(h.kernel, "exchange", changed)
    elif case == "refused":
        h.kernel.after_read = rig.unavailable
    elif case == "expired":

        def expire(_count: int) -> None:
            h.elapsed += 5

        h.kernel.after_read = expire

    with runtime.locked(h.root):
        observed = reader(h.binding, h.destination if writable else None, h.elapsed)
    assert helpers == [
        "/usr/local/bin/client-quota-read"
        if writable
        else "/usr/local/bin/client-quota-readonly"
    ]
    assert observed.physical_quota_qualified is (case == "ok")
    assert observed.project_id == (101 if case in ("ok", "limits", "inodes") else 0)


def test_promotion_uses_readonly_quota_until_the_mount_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    helpers: list[str] = []
    reader = _composed_reader(h, monkeypatch, helpers)
    with runtime.locked(h.root):
        observed = reader(h.binding, h.destination, h.elapsed)
    assert helpers == ["/usr/local/bin/client-quota-readonly"]
    assert observed.project_id == 101


def test_authority_time_already_spent_is_not_renewed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    helpers: list[str] = []
    reader = _composed_reader(h, monkeypatch, helpers)
    with runtime.locked(h.root):
        observed = reader(h.binding, None, h.elapsed - 5)
    assert helpers == []
    assert observed.project_id == 0
    assert not observed.physical_quota_qualified


def test_quota_helper_only_gets_the_time_left_of_the_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    reader = _composed_reader(h, monkeypatch, [])
    lifetimes: list[int] = []
    original = h.kernel.exchange

    def exchange(args: list[str], data: bytes, limit: int) -> bytes:
        request = json.loads(data)
        lifetimes.append(request["validUntilMs"] - request["issuedAtMs"])
        return original(args, data, limit)

    monkeypatch.setattr(h.kernel, "exchange", exchange)
    with runtime.locked(h.root):
        observed = reader(h.binding, None, h.elapsed - 3)
    assert lifetimes == [2000]
    assert observed.project_id == 101


@pytest.mark.parametrize("case", ["same", "root", "binding", "view"])
def test_quota_is_read_only_for_the_view_that_was_observed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    helpers: list[str] = []
    reader = _composed_reader(h, monkeypatch, helpers)
    original = reader._quota

    def changed(
        binding: DispatchBinding,
        network: enforcement.NetworkObservation,
        root: os.stat_result,
        deadline: float,
    ) -> ProjectQuotaReading:
        view = network.view
        if case == "root":
            root = os.stat_result((root.st_mode, root.st_ino + 1, *root[2:]))
        elif case == "binding":
            other = replace(binding, reference="f" * 40)
            network = replace(network, binding=other)  # type: ignore[type-var]
        elif case == "view":
            # The live view was mounted again after the network observation.
            stale = replace(view, payload_mount_id=view.payload_mount_id + 1)
            network = replace(network, view=stale)  # type: ignore[arg-type]
        return original(binding, network, root, deadline)

    monkeypatch.setattr(reader, "_quota", changed)
    with runtime.locked(h.root):
        observed = reader(h.binding, None, h.elapsed)
    same = case == "same"
    assert helpers == (["/usr/local/bin/client-quota-readonly"] if same else [])
    assert observed.project_id == (101 if same else 0)
    assert observed.physical_quota_qualified is False


def test_production_wiring_reads_false_without_operator_qualification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real composition: no qualification file, no guard binary, no client limits."""
    h = AuthorityFixture(tmp_path, monkeypatch)
    reader = _composed_reader(h, monkeypatch, [])
    with runtime.locked(h.root):
        observed = reader(h.binding, None, h.elapsed)
        network = reader.observe_network()
    assert isinstance(network, RegistrationNetworkObservation)
    assert observed.writer.pid == 101
    assert observed.lifetime_qualified is True
    assert observed.physical_quota_qualified is False
    # all_writers depends on the host device of tmp_path; it is covered by the rig tests.
    assert observed.source_policy_enforced is False
    assert observed.rate_policy_enforced is False


def test_canonical_json_is_exact() -> None:
    assert enforcement.canonical_json(b'{"a":1,"b":[2]}\n') == {"a": 1, "b": [2]}
    for raw in (
        b'{"b":1,"a":2}\n',
        b'{"a": 1}\n',
        b'{"a":1}',
        b"[1]\n",
        b'{"a":"\xc3\xa9"}\n',
    ):
        with pytest.raises((ValueError, TypeError, UnicodeError)):
            enforcement.canonical_json(raw)
