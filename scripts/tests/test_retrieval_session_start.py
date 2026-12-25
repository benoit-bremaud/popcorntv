"""Start sessions with real records, files, locks and markers; Docker and systemd are doubles."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import local_retrieval as runtime
import pytest
import retrieval_lifetime as lifetime
import retrieval_session as command
import retrieval_session_containers as containers
import retrieval_session_engine as engine
import retrieval_session_steps as steps
import retrieval_session_store as store
import retrieval_tracked as tracked
import test_retrieval_tracked as lifecycle
from retrieval_config import Refusal, write_private
from retrieval_tracked import RECORD, InstallPlan, TrackedIds, write_record
from test_retrieval_session_config import (
    CLIENT,
    GATEWAY,
    IDENTITY,
    IMAGE,
    NAMESPACE,
    STORAGE_ID,
    Records,
)
from test_retrieval_session_files import Installation

IDS = TrackedIds(GATEWAY, CLIENT, "5" * 64)
GENUINE_START = tracked.start
GENUINE_INSPECT = runtime.inspect_owned
BOOT = "0f6a1c1e-7a44-4b1c-8f0e-2f6f0a1b2c3d"


class Pi:
    """The step functions run in this process, on real files."""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.records = Records(base, monkeypatch)
        self.token, self.storage = self.records.token, self.records.storage
        self.storage.mkdir()
        self.item = Installation(self.storage)
        lifecycle.write_prowlarr_settings(self.item.root)
        manifest = self.item.root / runtime.MANIFEST_FILE
        value = json.loads(manifest.read_text()) | {"storage_uuid": STORAGE_ID}
        manifest.write_text(json.dumps(value))
        tree = self.records.tree
        for name in ("var/lib", "proc/sys/kernel/random"):
            (tree / name).mkdir(parents=True)
        (tree / "var").chmod(0o755)
        (tree / "var/lib").chmod(0o755)
        (tree / "proc/sys/kernel/random/boot_id").write_text(BOOT + "\n")
        self.events: list[str] = []
        self.fail = ""
        self.running = False
        self.owned: list[object] = []
        self.cgroup = "systemd 2\n"
        self.permit: lifetime.EnginePermit | None = None
        self.plan: InstallPlan | None = None
        self.media: set[str] = set()
        monkeypatch.setattr(store, "_ROOT", tree)
        monkeypatch.setattr(command, "_ROOT", tree)
        monkeypatch.setattr(command, "project_running", lambda _name: self.running)
        monkeypatch.setattr(command, "_step", self.step)
        for name in ("apply_installation_layout", "apply_runtime_layout"):
            monkeypatch.setattr(command, name, self.reached(name))
        monkeypatch.setattr(command, "require_loaded", self.reached("loaded"))
        monkeypatch.setattr(command, "start_engine", self.start_engine)
        monkeypatch.setattr(runtime, "inspect_owned", lambda _identity: self.owned)
        monkeypatch.setattr(runtime, "command", lambda _args: self.cgroup)
        monkeypatch.setattr(runtime, "verify_network_plan", self.reached("network"))
        monkeypatch.setattr(runtime, "qualify_session_images", self.scan)
        self.scanned: tuple[str, ...] = ()
        monkeypatch.setattr(runtime, "storage", self.mounted)
        monkeypatch.setattr(runtime, "check_layout", self.reached("check"))
        monkeypatch.setattr(tracked, "install", self.install)
        monkeypatch.setattr(tracked, "start", self.start_tracked)
        self.uuid = self.late_uuid = STORAGE_ID
        command.plan()

    def reach(self, event: str) -> None:
        self.events.append(event)
        if event == self.fail:
            raise Refusal("synthetic_failure")

    def reached(self, event: str) -> Callable[..., None]:
        return lambda *_args: self.reach(event)

    def scan(self, _root: Path, _identity: str, *images: str) -> None:
        self.scanned = images
        self.reach("scan")

    def mounted(self, path: Path) -> SimpleNamespace:
        assert path == self.storage
        again = "storage" in self.events
        self.reach("mounted" if again else "storage")
        return SimpleNamespace(uuid=self.late_uuid if again else self.uuid)

    def install(
        self,
        root: Path,
        identity: str,
        plan: InstallPlan,
        permit: Callable[[object], bool],
    ) -> TrackedIds:
        assert permit(SimpleNamespace(installation_id=identity)) is True
        assert permit(SimpleNamespace(installation_id="b" * 16)) is False
        self.plan = plan
        self.reach("install")
        write_record(root, IDS)
        return IDS

    def start_tracked(self, _root: Path, _identity: str) -> str:
        self.reach("start")
        return NAMESPACE

    def start_engine(self, permit: lifetime.EnginePermit) -> None:
        self.permit = permit
        self.reach("engine")

    def step(
        self,
        name: str,
        request: dict[str, object],
        *,
        media_root: str = "",
        seconds: int = 60,
    ) -> dict[str, object]:
        assert seconds >= 60
        self.media.add(media_root)
        answer = steps.STEPS[name](json.loads(json.dumps(request)))
        assert isinstance(json.loads(json.dumps(answer)), dict)
        return answer

    def start(self) -> dict[str, object]:
        return command.start_session(self.token, self.storage, "none")

    def markers(self) -> set[str]:
        folder = self.records.tree / store._DIRECTORY
        names = (path.name.partition(".")[2] for path in folder.iterdir())
        return {name.partition("-")[0] for name in names if name != "lock"}


@pytest.fixture
def pi(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Pi:
    return Pi(tmp_path, monkeypatch)


def test_a_start_runs_every_step_in_order(pi: Pi) -> None:
    assert pi.start() == {"generation": pi.token, "started": True}
    assert pi.events == [
        "storage",
        "network",
        "scan",
        "loaded",
        "apply_installation_layout",
        "mounted",
        "install",
        "start",
        "apply_runtime_layout",
        "check",
        "engine",
    ]
    assert pi.markers() == {"issued", "installing", "installed"}
    assert pi.permit == lifetime.EnginePermit(
        pi.token, IDENTITY, STORAGE_ID, CLIENT, BOOT
    )
    path = lifetime.generation_path(pi.token)
    assert pi.plan is not None
    assert pi.plan.prowlarr_image_id == IMAGE
    assert pi.scanned == (pi.plan.client_image_id, pi.plan.prowlarr_image_id)
    assert (pi.plan.cgroup_path, pi.plan.cgroup_parent) == (path, path.split("/")[-1])
    assert pi.records.server.is_file()
    assert (pi.records.operator / f"{pi.token}.json").is_file()
    assert (pi.item.root / "dispatch").is_dir()
    assert pi.media == {"none"}


def test_a_start_names_the_containers_of_closed_sessions(pi: Pi) -> None:
    token = uuid4().hex
    for kind in ("issued-" + IDENTITY, "installing", "removed-" + "7" * 64, "closed"):
        write_private(pi.records.tree / store._DIRECTORY / f"{token}.{kind}", "")
    assert pi.start() == {"generation": pi.token, "started": True}
    server = json.loads(pi.records.server.read_bytes())
    assert server["closedContainers"] == ["7" * 64]


def test_a_second_start_is_refused_without_any_step(pi: Pi) -> None:
    pi.start()
    pi.events.clear()
    assert pi.start() == {"refused": "session_start_refused", "close_required": False}
    assert pi.events == []


@pytest.mark.parametrize("event", ["storage", "network", "scan", "loaded"])
def test_a_failure_before_the_marker_changes_nothing(pi: Pi, event: str) -> None:
    before = sorted(path.name for path in pi.storage.rglob("*"))
    pi.fail = event
    assert pi.start() == {"refused": "synthetic_failure", "close_required": False}
    assert pi.markers() == set()
    assert sorted(path.name for path in pi.storage.rglob("*")) == before
    pi.fail = ""
    assert pi.start()["started"] is True


LATE = (
    "apply_installation_layout",
    "mounted",
    "install",
    "start",
    "apply_runtime_layout",
    "check",
    "engine",
)


@pytest.mark.parametrize("event", LATE)
def test_a_failure_after_the_marker_spends_the_session(
    pi: Pi, monkeypatch: pytest.MonkeyPatch, event: str
) -> None:
    pi.fail = event
    assert pi.start() == {"refused": "synthetic_failure", "close_required": True}
    assert pi.events[-1] == event
    assert pi.start()["refused"] == "session_start_refused"
    # The close command accepts what every interrupted start leaves behind.
    created = event in LATE[3:]
    monkeypatch.setattr(command, "withdraw_engine", lambda _generation: True)
    monkeypatch.setattr(store, "installation_inventory", lambda _identity: {})
    pi.fail = ""
    if created:
        monkeypatch.setattr(
            store.SessionStore, "stop_and_remove", _removed, raising=True
        )
    closed = command.close_session(pi.token, pi.storage, None)
    assert closed == {"generation": pi.token, "closed": True}
    assert not pi.records.server.exists()
    assert not (pi.item.root / RECORD).exists()


def _removed(
    self: store.SessionStore, _containers: containers.SessionContainers
) -> None:
    self._confirmed = True


def test_another_storage_is_refused_before_the_session_is_spent(pi: Pi) -> None:
    pi.uuid = "00000000-0000-4000-8000-000000000001"
    assert pi.start() == {
        "refused": "installation_filesystem_changed",
        "close_required": False,
    }
    assert pi.markers() == set()


def test_a_qualification_that_changes_creates_no_journal(pi: Pi) -> None:
    pi.late_uuid = "00000000-0000-4000-8000-000000000001"
    assert pi.start() == {
        "refused": "installation_filesystem_changed",
        "close_required": True,
    }
    assert not (pi.item.root / "dispatch").exists()


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("server", "session_server_running"),
        ("record", "native_operator_file_unavailable"),
        ("containers", "installation_not_empty"),
        ("tracked", "session_not_archived"),
        ("film", "session_holds_files"),
        ("downloads", "session_downloads_missing"),
        ("cgroup", "session_cgroup_unsupported"),
        ("identity", "session_record_mismatch"),
        ("roles_missing", "gateway_roles_missing"),
        ("roles_wider", "gateway_roles_changed"),
        ("prowlarr_missing", "prowlarr_settings_missing"),
        ("prowlarr_relaxed", "prowlarr_settings_unsafe"),
        ("storage", "session_step_failed"),
    ],
)
def test_every_unmet_condition_is_refused_first(
    pi: Pi, monkeypatch: pytest.MonkeyPatch, case: str, reason: str
) -> None:
    if case == "server":
        pi.running = True
    elif case == "record":
        (pi.records.operator / f"{pi.token}.session.json").unlink()
    elif case == "containers":
        pi.owned = [{}]
    elif case == "tracked":
        pi.item.record()
    elif case == "film":
        (pi.item.root / "transfer/downloads/film").touch()
    elif case == "downloads":
        (pi.item.root / "transfer/downloads").rmdir()
    elif case == "cgroup":
        pi.cgroup = "cgroupfs 2\n"
    elif case == "identity":
        manifest = pi.item.root / runtime.MANIFEST_FILE
        manifest.write_text(manifest.read_text().replace("a" * 16, "c" * 16))
    elif case == "roles_missing":
        (pi.item.root / runtime.GATEWAY_ROLES_FILE).unlink()
    elif case == "roles_wider":
        roles = pi.item.root / runtime.GATEWAY_ROLES_FILE
        roles.write_text(
            roles.read_text().replace("GET /v1/version", "PUT /v1/vpn/status")
        )
    elif case == "prowlarr_missing":
        (pi.item.root / "prowlarr" / tracked.PROWLARR_SETTINGS_FILE).unlink()
    elif case == "prowlarr_relaxed":
        relaxed = lifecycle.PROWLARR_XML.replace("Enabled", "DisabledForLocalAddresses")
        lifecycle.write_prowlarr_settings(pi.item.root, relaxed)
    else:
        monkeypatch.setattr(command, "_step", _failed_step)
    assert pi.start() == {"refused": reason, "close_required": False}
    assert pi.markers() == set()


def _failed_step(*_args: object, **_options: object) -> dict[str, object]:
    raise Refusal("session_step_failed")


@pytest.mark.parametrize(
    ("name", "answer", "reason"),
    [
        ("preflight", {}, "session_step_unconfirmed"),
        ("install", {"record": None}, "session_tracking_missing"),
        ("start", {}, "session_observation_invalid"),
    ],
)
def test_an_incomplete_step_answer_stops_the_start(
    pi: Pi,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    answer: dict[str, object],
    reason: str,
) -> None:
    genuine = pi.step

    def step(
        asked: str, request: dict[str, object], *, media_root: str, seconds: int
    ) -> dict[str, object]:
        if asked == name:
            return answer
        return genuine(asked, request, media_root=media_root, seconds=seconds)

    monkeypatch.setattr(command, "_step", step)
    assert pi.start() == {"refused": reason, "close_required": name != "preflight"}


@pytest.mark.parametrize("event", ["scan", "install"])
def test_ctrl_c_still_says_whether_the_session_is_spent(
    pi: Pi, monkeypatch: pytest.MonkeyPatch, event: str
) -> None:
    genuine = pi.reach

    def interrupted(reached: str) -> None:
        genuine(reached)
        if reached == event:
            raise KeyboardInterrupt

    monkeypatch.setattr(pi, "reach", interrupted)
    assert pi.start() == {
        "refused": "session_interrupted",
        "close_required": event == "install",
    }


def test_an_unreadable_boot_id_spends_the_session(pi: Pi) -> None:
    (pi.records.tree / "proc/sys/kernel/random/boot_id").unlink()
    assert pi.start() == {"refused": "session_start_failed", "close_required": True}
    assert pi.permit is None


def test_an_installation_that_leaves_no_record_is_refused(
    pi: Pi, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tracked, "install", lambda *_args: IDS)
    assert pi.start() == {"refused": "session_tracking_missing", "close_required": True}


def test_prepare_needs_the_same_installation_and_a_number(pi: Pi) -> None:
    request: dict[str, object] = {
        "storage": str(pi.storage),
        "identity": "b" * 16,
        "storageId": STORAGE_ID,
        "maximumRate": 1024,
    }
    with pytest.raises(Refusal, match="^session_installation_mismatch$"):
        steps.prepare(request)
    with pytest.raises(Refusal, match="^session_installation_mismatch$"):
        steps.prepare(request | {"identity": IDENTITY, "storageId": "other"})
    with pytest.raises(TypeError):
        steps.prepare(request | {"maximumRate": "1024"})
    assert not (pi.item.root / "dispatch").exists()


def test_the_command_line_plans_then_starts(
    pi: Pi, capsys: pytest.CaptureFixture[str]
) -> None:
    assert command.main(["plan"]) == 0
    planned = json.loads(capsys.readouterr().out)["generation"]
    assert planned != pi.token
    assert len(planned) == 32
    base = ["start", "--generation", pi.token, "--media-root", "none"]
    assert command.main(base) == 1
    argv = [*base, "--storage", str(pi.storage)]
    assert command.main([*argv, "--confirm-container", "client=1"]) == 1
    without_media = ["start", "--generation", pi.token, "--storage", str(pi.storage)]
    assert command.main(without_media) == 1
    assert pi.events == []
    capsys.readouterr()
    assert command.main(argv) == 0
    assert json.loads(capsys.readouterr().out)["started"] is True


def test_a_strict_mask_does_not_close_the_new_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lifetime, "_ROOT_UID", os.getuid())
    monkeypatch.setattr(store, "_ROOT", tmp_path)
    for name in ("etc", "var", "var/lib"):
        (tmp_path / name).mkdir()
        (tmp_path / name).chmod(0o755)
    previous = os.umask(0o077)
    try:
        store.create_store()
        assert os.umask(0o077) == 0o077
        (tmp_path / store._DIRECTORY).chmod(0o777)
        with pytest.raises(Refusal, match="^session_store_unavailable$"):
            store.create_store()
        assert os.umask(0o077) == 0o077
        (tmp_path / store._DIRECTORY).chmod(0o700)
    finally:
        os.umask(previous)
    records = tmp_path / lifetime._RECORD_DIRECTORY
    history = tmp_path / store._DIRECTORY
    modes = [f.stat().st_mode & 0o777 for f in (records.parent, records, history)]
    assert modes == [0o755, 0o755, 0o700]
    assert (history / "session.lock").stat().st_mode & 0o777 == 0o600


def test_the_store_is_created_once_and_never_repaired(
    pi: Pi, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = pi.records.tree / store._DIRECTORY
    assert folder.stat().st_mode & 0o777 == 0o700
    assert (folder / "session.lock").stat().st_mode & 0o777 == 0o600
    pi.start()
    store.create_store()
    assert pi.markers() == {"issued", "installing", "installed"}
    (folder / "session.lock").unlink()
    with pytest.raises(Refusal, match="^session_history_uncertain$"):
        store.create_store()
    folder.rename(folder.with_name("moved"))
    folder.symlink_to(folder.with_name("moved"))
    with pytest.raises(Refusal, match="^session_store_unavailable$"):
        store.create_store()
    monkeypatch.setattr(lifetime, "_ROOT_UID", os.getuid() + 1)
    with pytest.raises(Refusal, match="^session_store_untrusted$"):
        store.create_store()


@pytest.mark.parametrize(
    ("load", "reload_needed", "accepted"),
    [("loaded", "no", True), ("not-found", "no", False), ("loaded", "yes", False)],
)
def test_units_must_be_loaded_as_installed(
    pi: Pi,
    monkeypatch: pytest.MonkeyPatch,
    load: str,
    reload_needed: str,
    accepted: bool,
) -> None:
    def systemctl(args: list[str]) -> str:
        assert args[0] == "show"
        return f"Id={args[-1]}\nLoadState={load}\nNeedDaemonReload={reload_needed}\n"

    monkeypatch.setattr(engine, "_ROOT", pi.records.tree)
    if accepted:
        engine.require_loaded(pi.token, systemctl=systemctl)
        records = pi.records.tree / lifetime._RECORD_DIRECTORY
        for folder in (records.parent, records, pi.records.operator):
            folder.chmod(0o700)
            with pytest.raises(Refusal, match="^session_folder_closed$"):
                engine.require_loaded(pi.token, systemctl=systemctl)
            folder.chmod(0o755)
        records.rmdir()
        with pytest.raises(Refusal, match="^session_plan_required$"):
            engine.require_loaded(pi.token, systemctl=systemctl)
        return
    with pytest.raises(Refusal, match="^session_units_not_loaded$"):
        engine.require_loaded(pi.token, systemctl=systemctl)


def real_lifecycle_start(
    pi: Pi, base: Path, monkeypatch: pytest.MonkeyPatch
) -> lifecycle.Docker:
    """Give the genuine `tracked.start` only a Docker and a /proc double."""
    for name, value in (
        ("IDENTITY", IDENTITY),
        ("PREFIX", runtime.PROJECT_PREFIX + IDENTITY + "-"),
        ("GATEWAY", GATEWAY),
    ):
        monkeypatch.setattr(lifecycle, name, value)
    proc = base / "containers-proc"
    proc.mkdir()
    docker = lifecycle.Docker(proc)
    for role, identifier in (
        ("gluetun", IDS.gateway),
        ("client", IDS.client),
        ("prowlarr", IDS.prowlarr),
    ):
        docker.add(role, identifier)
        docker.namespaces[role] = "net:[4026535586]"
        if role != "gluetun":
            host = docker.containers[identifier]["HostConfig"]
            assert isinstance(host, dict)
            host["NetworkMode"] = "container:" + IDS.gateway
    # The preflight still sees no container: they exist only after the installation.
    monkeypatch.setattr(
        runtime,
        "inspect_owned",
        lambda identity, reader=None: (
            GENUINE_INSPECT(identity, reader=reader) if reader else pi.owned
        ),
    )
    start = partial(GENUINE_START, run=docker, proc=proc)
    monkeypatch.setattr(tracked, "start", start)
    monkeypatch.setattr(runtime, "stop", lambda *_args: pi.events.append("stopped"))
    return docker


def test_the_measured_namespace_reaches_both_published_files(
    pi: Pi, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docker = real_lifecycle_start(pi, tmp_path, monkeypatch)
    assert pi.start() == {"generation": pi.token, "started": True}
    assert docker.calls == [
        ["docker", "start", IDS.gateway],
        ["docker", "start", IDS.prowlarr],
    ]
    engine_file = json.loads((pi.records.operator / f"{pi.token}.json").read_bytes())
    server_file = json.loads(pi.records.server.read_bytes())
    measured = docker.namespaces["gluetun"]
    assert engine_file["inspection_binding"]["namespace_id"] == measured
    assert server_file["client"]["namespaceId"] == measured
    assert server_file["closedContainers"] == []
    assert engine_file["network"]["gateway_id"] == IDS.gateway


def test_a_dependent_in_another_namespace_publishes_nothing(
    pi: Pi, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docker = real_lifecycle_start(pi, tmp_path, monkeypatch)
    docker.namespaces["prowlarr"] = "net:[4026535999]"
    assert pi.start() == {
        "refused": "gateway_replaced_rebuild_required",
        "close_required": True,
    }
    assert pi.events[-1] == "stopped"
    assert not pi.records.server.exists()
    assert not (pi.records.operator / f"{pi.token}.json").exists()
