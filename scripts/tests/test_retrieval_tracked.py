"""Exercise the tracked lifecycle (ADR-0053) with synthetic Docker and /proc boundaries."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import local_retrieval as runtime
import pytest
import retrieval_tracked as tracked
from retrieval_config import Refusal
from retrieval_tracked import (
    LOG_CONFIG,
    PROWLARR_ENVIRONMENT,
    PROWLARR_MEMORY,
    PROWLARR_TMPFS,
    InstallPlan,
    ProwlarrCreator,
    TrackedIds,
)
from retrieval_view import gateway_namespace_command

IDENTITY = "0123456789abcdef"
PREFIX = runtime.PROJECT_PREFIX + IDENTITY + "-"
GATEWAY, CLIENT, PROWLARR = "a" * 64, "b" * 64, "c" * 64
IMAGE = "sha256:" + "d" * 64
IDS = TrackedIds(GATEWAY, CLIENT, PROWLARR)
PROWLARR_XML = """<Config>
  <BindAddress>127.0.0.1</BindAddress>
  <Port>9696</Port>
  <AuthenticationMethod>Forms</AuthenticationMethod>
  <AuthenticationRequired>Enabled</AuthenticationRequired>
  <UrlBase></UrlBase>
</Config>"""


def write_prowlarr_settings(root: Path, content: str = PROWLARR_XML) -> Path:
    """Write the settings as Prowlarr leaves them: owned, `0600`, in its private folder."""
    folder = root / tracked.PROWLARR_CONFIG
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / tracked.PROWLARR_SETTINGS_FILE
    path.write_text(content)
    path.chmod(0o600)
    return path


class Docker:
    """A tiny Docker double keyed by container ID; records every mutating call."""

    def __init__(self, proc: Path) -> None:
        self.proc = proc
        self.containers: dict[str, dict[str, object]] = {}
        self.calls: list[list[str]] = []
        self.pids = iter(range(100, 200))
        self.healthy = True
        self.namespaces: dict[str, str] = {}
        self.create_output = PROWLARR + "\n"
        self.created: Callable[[dict[str, object]], None] = lambda item: None

    def add(self, role: str, identifier: str, *, running: bool = False) -> None:
        self.containers[identifier] = {
            "Id": identifier,
            "Name": "/" + PREFIX + role,
            "Image": IMAGE,
            "Config": {
                "Labels": {
                    runtime.OWNER_LABEL: IDENTITY,
                    runtime.PROJECT_LABEL: runtime.PROJECT_PREFIX + IDENTITY,
                    "com.docker.compose.service": role,
                },
                "User": "1000:1000",
                "Env": [f"{k}={v}" for k, v in PROWLARR_ENVIRONMENT.items()],
            },
            "HostConfig": {"NetworkMode": "container:" + GATEWAY},
            "State": {"Running": False, "Pid": 0},
        }
        if role == "gluetun":
            self.containers[identifier]["HostConfig"] = {"NetworkMode": "bridge"}
        if running:
            self.run_container(identifier)

    def run_container(self, identifier: str) -> None:
        pid = next(self.pids)
        role = str(self.containers[identifier]["Name"]).removeprefix("/" + PREFIX)
        namespace = self.namespaces.get(role, "net:[4026531999]")
        (self.proc / str(pid) / "ns").mkdir(parents=True)
        # Linux hides the link of the root gateway from the uid 1000 caller (#583).
        if role != "gluetun":
            (self.proc / str(pid) / "ns/net").symlink_to(namespace)
        state: dict[str, object] = {"Running": True, "Pid": pid}
        if role == "gluetun":
            state["Health"] = {"Status": "healthy" if self.healthy else "starting"}
        self.containers[identifier]["State"] = state

    def __call__(self, args: list[str]) -> str:
        if args[:2] == ["docker", "ps"] and "-a" in args:
            return "".join(
                str(item["Name"]).lstrip("/") + "\n"
                for item in self.containers.values()
            )
        if args[:2] == ["docker", "ps"]:
            name = args[args.index("--filter") + 1].removeprefix("name=^/")[:-1]
            return "".join(
                str(item["Id"]) + "\n"
                for item in self.containers.values()
                if item["Name"] == "/" + name
            )
        if args[:2] == ["docker", "inspect"]:
            by_name = {str(i["Name"]).lstrip("/"): i for i in self.containers.values()}
            return json.dumps(
                [self.containers.get(key) or by_name[key] for key in args[2:]]
            )
        if args[:2] == ["docker", "exec"]:
            assert args == gateway_namespace_command(GATEWAY)
            return self.namespaces.get("gluetun", "net:[4026531999]") + "\n"
        self.calls.append(args)
        if args[:2] == ["docker", "start"]:
            self.run_container(args[2])
            return args[2] + "\n"
        if args[:2] == ["docker", "create"]:
            self.add("prowlarr", PROWLARR)
            item = self.containers[PROWLARR]
            item["HostConfig"] = {
                "NetworkMode": args[args.index("--network") + 1],
                "ReadonlyRootfs": True,
                "Privileged": False,
                "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges:true"],
                "PublishAllPorts": False,
                "RestartPolicy": {"Name": "no", "MaximumRetryCount": 0},
                "Memory": PROWLARR_MEMORY,
                "PidsLimit": 128,
                "Tmpfs": dict(PROWLARR_TMPFS),
                "LogConfig": LOG_CONFIG,
            }
            mount = args[args.index("--mount") + 1]
            source = mount.split("source=")[1].split(",")[0]
            item["Mounts"] = [
                {"Type": "bind", "Source": source, "Destination": "/config", "RW": True}
            ]
            self.created(item)
            return self.create_output
        raise AssertionError(args)


@dataclass
class Fixture:
    root: Path
    docker: Docker
    stops: list[str]


@pytest.fixture
def fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fixture:
    root = tmp_path / "retrieval"
    root.mkdir()
    write_prowlarr_settings(root)
    proc = tmp_path / "proc"
    proc.mkdir()
    docker = Docker(proc)
    stops: list[str] = []
    monkeypatch.setattr(
        runtime,
        "installation_manifest",
        lambda _root: {"identity": IDENTITY, "storage_uuid": "1" * 8},
    )
    monkeypatch.setattr(runtime, "stop", lambda _root, identity: stops.append(identity))
    return Fixture(root, docker, stops)


def install_record(root: Path) -> None:
    tracked.write_record(root, IDS)


def run_start(f: Fixture, **kwargs: object) -> None:
    ticks = iter(range(0, 1000, 10))
    tracked.start(
        f.root,
        IDENTITY,
        run=f.docker,
        proc=f.docker.proc,
        clock=lambda: float(next(ticks)),
        sleep=lambda _seconds: None,
    )


# --- record -----------------------------------------------------------------


def test_record_round_trip_and_single_creation(fixture: Fixture) -> None:
    install_record(fixture.root)
    assert tracked.read_record(fixture.root) == IDS
    assert os.stat(fixture.root / tracked.RECORD).st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        install_record(fixture.root)


def test_record_missing_unsafe_or_invalid_is_refused(fixture: Fixture) -> None:
    with pytest.raises(Refusal, match="tracked_installation_missing"):
        tracked.read_record(fixture.root)
    install_record(fixture.root)
    path = fixture.root / tracked.RECORD
    path.chmod(0o644)
    with pytest.raises(Refusal, match="tracked_record_unsafe"):
        tracked.read_record(fixture.root)
    value: object
    for value in (
        {"kind": "other", "gateway": GATEWAY, "client": CLIENT, "prowlarr": PROWLARR},
        {"kind": tracked.RECORD_KIND, "gateway": GATEWAY, "client": CLIENT},
        {
            "kind": tracked.RECORD_KIND,
            "gateway": GATEWAY,
            "client": GATEWAY,
            "prowlarr": PROWLARR,
        },
        {
            "kind": tracked.RECORD_KIND,
            "gateway": "A" * 64,
            "client": CLIENT,
            "prowlarr": PROWLARR,
        },
        [],
    ):
        path.chmod(0o600)
        path.write_text(json.dumps(value))
        with pytest.raises(Refusal, match="tracked_record_invalid"):
            tracked.read_record(fixture.root)


def test_record_symlink_is_not_followed(fixture: Fixture) -> None:
    install_record(fixture.root)
    (fixture.root / tracked.RECORD).rename(fixture.root / "elsewhere")
    (fixture.root / tracked.RECORD).symlink_to(fixture.root / "elsewhere")
    with pytest.raises(OSError):
        tracked.read_record(fixture.root)


# --- Prowlarr creator -------------------------------------------------------


def test_prowlarr_arguments_join_the_gateway_without_ports_or_privilege(
    fixture: Fixture,
) -> None:
    args = ProwlarrCreator(fixture.root, IDENTITY).arguments(GATEWAY, IMAGE)
    assert args[:2] == ["docker", "create"]
    assert args[args.index("--network") + 1] == "container:" + GATEWAY
    assert args[args.index("--restart") + 1] == "no"
    assert args[-1] == IMAGE
    assert "--read-only" in args
    assert "--publish" not in args
    assert "-p" not in args
    assert "com.docker.compose.service=prowlarr" in args


def test_prowlarr_created_stopped_with_the_exact_profile(fixture: Fixture) -> None:
    fixture.docker.add("gluetun", GATEWAY, running=True)
    creator = ProwlarrCreator(fixture.root, IDENTITY, run=fixture.docker)
    assert creator.create(GATEWAY, IMAGE) == PROWLARR
    assert [call[1] for call in fixture.docker.calls] == ["create"]


def test_prowlarr_plan_and_config_directory_are_checked(fixture: Fixture) -> None:
    creator = ProwlarrCreator(fixture.root, IDENTITY, run=fixture.docker)
    for gateway, image in (("x", IMAGE), (GATEWAY, "popcorntv-retrieval-prowlarr:3")):
        with pytest.raises(Refusal, match="prowlarr_plan_invalid"):
            creator.create(gateway, image)
    (fixture.root / tracked.PROWLARR_CONFIG).chmod(0o750)
    with pytest.raises(Refusal, match="prowlarr_config_unsafe"):
        creator.create(GATEWAY, IMAGE)
    assert fixture.docker.calls == []


def test_prowlarr_never_adopts_an_existing_name(fixture: Fixture) -> None:
    fixture.docker.add("prowlarr", PROWLARR)
    creator = ProwlarrCreator(fixture.root, IDENTITY, run=fixture.docker)
    with pytest.raises(Refusal, match="prowlarr_name_occupied"):
        creator.create(GATEWAY, IMAGE)
    assert fixture.docker.calls == []


def test_prowlarr_unconfirmed_creation_is_refused(fixture: Fixture) -> None:
    fixture.docker.create_output = "Error: something\n"
    creator = ProwlarrCreator(fixture.root, IDENTITY, run=fixture.docker)
    with pytest.raises(Refusal, match="prowlarr_creation_unconfirmed"):
        creator.create(GATEWAY, IMAGE)


@pytest.mark.parametrize(
    "change",
    [
        lambda item: item["HostConfig"].update(NetworkMode="host"),
        lambda item: item["HostConfig"].update(PortBindings={"9696/tcp": [{}]}),
        lambda item: item["HostConfig"].update(ReadonlyRootfs=False),
        lambda item: item["HostConfig"].update(CapAdd=["NET_ADMIN"]),
        lambda item: item["HostConfig"].update(RestartPolicy={"Name": "always"}),
        lambda item: item["HostConfig"].update(Tmpfs={}),
        lambda item: item["Config"].update(User="0:0"),
        lambda item: item["Config"]["Env"].append("PROWLARR__AUTH__METHOD=None"),
        lambda item: item["Config"]["Env"].append("Prowlarr__Server__BindAddress=*"),
        lambda item: item["Config"]["Env"].append("Prowlarr:Auth:Method=None"),
        lambda item: item.update(Image="sha256:" + "e" * 64),
        lambda item: item.update(State={"Running": True, "Pid": 5}),
        lambda item: item["Mounts"].append({"Type": "bind", "Source": "/"}),
        lambda item: item["Mounts"][0].update(Source="/etc"),
    ],
)
def test_prowlarr_readback_drift_is_refused(
    fixture: Fixture, change: Callable[[dict[str, object]], None]
) -> None:
    fixture.docker.created = change
    creator = ProwlarrCreator(fixture.root, IDENTITY, run=fixture.docker)
    with pytest.raises(Refusal, match="prowlarr_profile_changed"):
        creator.create(GATEWAY, IMAGE)


# --- Prowlarr settings (#514) ------------------------------------------------


@pytest.mark.parametrize(
    "content",
    [
        PROWLARR_XML,
        PROWLARR_XML.replace("Forms", "forms").replace("Enabled", " enabled "),
        '<?xml version="1.0" encoding="utf-8"?>\n' + PROWLARR_XML,
    ],
)
def test_prowlarr_settings_with_a_login_on_loopback_pass(
    fixture: Fixture, content: str
) -> None:
    write_prowlarr_settings(fixture.root, content)
    tracked.verify_prowlarr_settings(fixture.root)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (">Forms<", ">None<"),
        (">Forms<", ">Basic<"),
        (">Forms<", ">External<"),
        (">Forms<", "><"),
        (">Enabled<", ">DisabledForLocalAddresses<"),
        (">127.0.0.1<", ">*<"),
        (">127.0.0.1<", ">0.0.0.0<"),
        (">127.0.0.1<", ">127.0.0.1,0.0.0.0<"),
        (">127.0.0.1<", ">172.30.200.2<"),
        ("  <BindAddress>127.0.0.1</BindAddress>\n", ""),
        ("  <AuthenticationMethod>Forms</AuthenticationMethod>\n", ""),
        ("  <AuthenticationRequired>Enabled</AuthenticationRequired>\n", ""),
        ("</Config>", "<BindAddress>127.0.0.1</BindAddress></Config>"),
        ("</Config>", "<AuthenticationMethod>None</AuthenticationMethod></Config>"),
    ],
)
def test_relaxed_missing_or_repeated_prowlarr_settings_are_refused(
    fixture: Fixture, old: str, new: str
) -> None:
    assert old in PROWLARR_XML
    write_prowlarr_settings(fixture.root, PROWLARR_XML.replace(old, new))
    with pytest.raises(Refusal, match="^prowlarr_settings_unsafe$"):
        tracked.verify_prowlarr_settings(fixture.root)


@pytest.mark.parametrize(
    "content",
    [
        "",
        "not xml",
        PROWLARR_XML.removesuffix("</Config>"),
        PROWLARR_XML.replace("Config>", "Other>"),
        PROWLARR_XML.replace("Forms", "Forms<b>x</b>"),
        PROWLARR_XML.replace("<BindAddress>", '<BindAddress xmlns="urn:x">'),
        PROWLARR_XML.replace("<Config>", '<Config Name="x">'),
        '<!DOCTYPE Config [<!ENTITY a "Forms">]>'
        + PROWLARR_XML.replace("Forms", "&a;"),
        PROWLARR_XML.replace("Forms", "&a;"),
    ],
)
def test_malformed_prowlarr_settings_are_refused(
    fixture: Fixture, content: str
) -> None:
    write_prowlarr_settings(fixture.root, content)
    with pytest.raises(Refusal, match="^prowlarr_settings_invalid$"):
        tracked.verify_prowlarr_settings(fixture.root)


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("missing", "prowlarr_settings_missing"),
        ("wider", "prowlarr_settings_unreadable"),
        ("denied", "prowlarr_settings_unreadable"),
        ("link", "prowlarr_settings_unreadable"),
        ("folder", "prowlarr_settings_unreadable"),
        ("large", "prowlarr_settings_unreadable"),
        ("bytes", "prowlarr_settings_unreadable"),
    ],
)
def test_missing_or_unreadable_prowlarr_settings_are_refused(
    fixture: Fixture, case: str, reason: str
) -> None:
    path = fixture.root / tracked.PROWLARR_CONFIG / tracked.PROWLARR_SETTINGS_FILE
    if case == "wider":
        path.chmod(0o640)
    elif case == "denied":
        path.chmod(0o000)
    elif case == "large":
        write_prowlarr_settings(fixture.root, PROWLARR_XML + " " * 16384)
    elif case == "bytes":
        path.write_bytes(b"\xff" + PROWLARR_XML.encode())
    else:
        path.rename(path.with_name("elsewhere.xml"))
        if case == "link":
            path.symlink_to("elsewhere.xml")
        elif case == "folder":
            path.mkdir(mode=0o600)
    with pytest.raises(Refusal, match=f"^{reason}$"):
        tracked.verify_prowlarr_settings(fixture.root)


# --- start ------------------------------------------------------------------


def stopped_installation(f: Fixture) -> None:
    install_record(f.root)
    f.docker.add("gluetun", GATEWAY)
    f.docker.add("client", CLIENT)
    f.docker.add("prowlarr", PROWLARR)


def test_start_reuses_the_recorded_ids_in_order(fixture: Fixture) -> None:
    stopped_installation(fixture)
    run_start(fixture)
    assert fixture.docker.calls == [
        ["docker", "start", GATEWAY],
        ["docker", "start", PROWLARR],
    ]
    assert fixture.stops == []
    assert fixture.docker.containers[CLIENT]["State"]["Running"] is False  # type: ignore[index]


def test_start_leaves_running_matching_services_alone(fixture: Fixture) -> None:
    install_record(fixture.root)
    fixture.docker.add("gluetun", GATEWAY, running=True)
    fixture.docker.add("client", CLIENT, running=True)
    fixture.docker.add("prowlarr", PROWLARR, running=True)
    run_start(fixture)
    assert fixture.docker.calls == []


@pytest.mark.parametrize("running", [False, True])
def test_start_stops_everything_when_prowlarr_has_no_login(
    fixture: Fixture, running: bool
) -> None:
    install_record(fixture.root)
    for role, identifier in IDS.by_role().items():
        fixture.docker.add(role, identifier, running=running)
    write_prowlarr_settings(fixture.root, PROWLARR_XML.replace("Forms", "None"))
    with pytest.raises(Refusal, match="^prowlarr_settings_unsafe$"):
        run_start(fixture)
    assert fixture.docker.calls == []
    assert fixture.stops == [IDENTITY]


def test_start_refuses_a_replaced_gateway(fixture: Fixture) -> None:
    install_record(fixture.root)
    fixture.docker.add("gluetun", "e" * 64)
    fixture.docker.add("client", CLIENT)
    fixture.docker.add("prowlarr", PROWLARR)
    with pytest.raises(Refusal, match="gateway_replaced_rebuild_required"):
        run_start(fixture)
    assert fixture.docker.calls == []


def test_start_refuses_changed_or_missing_dependents(fixture: Fixture) -> None:
    install_record(fixture.root)
    fixture.docker.add("gluetun", GATEWAY)
    fixture.docker.add("client", CLIENT)
    with pytest.raises(Refusal, match="tracked_containers_changed"):
        run_start(fixture)
    fixture.docker.add("prowlarr", "e" * 64)
    with pytest.raises(Refusal, match="tracked_containers_changed"):
        run_start(fixture)
    assert fixture.docker.calls == []


def test_start_never_restarts_a_gateway_under_running_dependents(
    fixture: Fixture,
) -> None:
    stopped_installation(fixture)
    fixture.docker.run_container(PROWLARR)
    with pytest.raises(Refusal, match="dependent_running_without_gateway"):
        run_start(fixture)
    assert fixture.docker.calls == []


@pytest.mark.parametrize("role", ["prowlarr", "client"])
def test_start_refuses_a_dependent_in_another_namespace(
    fixture: Fixture, role: str
) -> None:
    install_record(fixture.root)
    fixture.docker.namespaces[role] = "net:[4026532000]"
    fixture.docker.add("gluetun", GATEWAY, running=True)
    fixture.docker.add("client", CLIENT, running=role == "client")
    fixture.docker.add("prowlarr", PROWLARR)
    with pytest.raises(Refusal, match="gateway_replaced_rebuild_required"):
        run_start(fixture)
    assert fixture.stops == [IDENTITY]


def test_start_refuses_a_dependent_bound_to_another_gateway(fixture: Fixture) -> None:
    stopped_installation(fixture)
    fixture.docker.containers[PROWLARR]["HostConfig"] = {"NetworkMode": "bridge"}
    with pytest.raises(Refusal, match="gateway_replaced_rebuild_required"):
        run_start(fixture)
    assert fixture.stops == [IDENTITY]


def test_start_withdraws_an_unhealthy_gateway(fixture: Fixture) -> None:
    stopped_installation(fixture)
    fixture.docker.healthy = False
    with pytest.raises(Refusal, match="gateway_unhealthy"):
        run_start(fixture)
    assert fixture.docker.calls == [["docker", "start", GATEWAY]]
    assert fixture.stops == [IDENTITY]


def test_start_refuses_an_unmeasurable_namespace(fixture: Fixture) -> None:
    stopped_installation(fixture)
    fixture.docker.namespaces["gluetun"] = "mnt:[1]"
    with pytest.raises(Refusal, match="namespace_unavailable"):
        run_start(fixture)
    assert fixture.stops == [IDENTITY]


def test_start_reports_a_failed_cleanup(
    fixture: Fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    stopped_installation(fixture)
    fixture.docker.healthy = False

    def failing(_root: Path, _identity: str) -> None:
        raise Refusal("stop_unconfirmed")

    monkeypatch.setattr(runtime, "stop", failing)
    with pytest.raises(Refusal, match="lifecycle_and_cleanup_failed"):
        run_start(fixture)


def test_start_refuses_another_installation(
    fixture: Fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        runtime, "installation_manifest", lambda _root: {"identity": "f" * 16}
    )
    with pytest.raises(Refusal, match="container_ownership"):
        run_start(fixture)


# --- install ----------------------------------------------------------------


@dataclass
class Receipt:
    client_id: str


class FakeClientCreator:
    def __init__(self, docker: Docker, failure: str = "") -> None:
        self.docker, self.failure = docker, failure
        self.plans: list[object] = []

    def factory(
        self, _root: Path, permit: Callable[[object], bool]
    ) -> FakeClientCreator:
        self.permit = permit
        return self

    def create(self, plan: object) -> Receipt:
        self.plans.append(plan)
        if self.failure:
            raise Refusal(self.failure)
        self.docker.add("client", CLIENT)
        return Receipt(CLIENT)


CLIENT_IMAGE = "sha256:" + "9" * 64
PLAN = InstallPlan(CLIENT_IMAGE, "2" * 64, IMAGE, "/pctv.slice", "/pctv.slice/client")


@pytest.fixture
def installer(fixture: Fixture, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    steps: list[str] = []

    @contextmanager
    def locked(_root: Path) -> Iterator[None]:
        steps.append("lock")
        yield

    def compose(_root: Path, _identity: str, args: list[str]) -> str:
        steps.append("compose " + args[-1])
        fixture.docker.add("gluetun", GATEWAY, running=True)
        return ""

    monkeypatch.setattr(runtime, "locked", locked)
    monkeypatch.setattr(runtime, "compose", compose)
    for name in (
        "verify_runtime_files",
        "empty_persisted_queue",
        "verify_network_plan",
    ):
        monkeypatch.setattr(runtime, name, lambda *_a, n=name: steps.append(n))
    monkeypatch.setattr(
        runtime,
        "qualify_session_images",
        lambda _root, _identity, *images: steps.append("scan " + " ".join(images)),
    )
    return steps


def run_install(f: Fixture, creator: FakeClientCreator) -> TrackedIds:
    return tracked.install(
        f.root,
        IDENTITY,
        PLAN,
        lambda plan: True,
        run=f.docker,
        client_creator=creator.factory,  # type: ignore[arg-type]
    )


def test_install_creates_gateway_client_and_prowlarr_then_records(
    fixture: Fixture, installer: list[str]
) -> None:
    creator = FakeClientCreator(fixture.docker)
    assert run_install(fixture, creator) == IDS
    assert tracked.read_record(fixture.root) == IDS
    assert installer[-1] == "lock"
    scan = f"scan {CLIENT_IMAGE} {IMAGE}"
    assert installer.index(scan) < installer.index("compose gluetun")
    plan = creator.plans[0]
    assert plan.gateway_id == GATEWAY  # type: ignore[attr-defined]
    assert plan.installation_id == IDENTITY  # type: ignore[attr-defined]
    assert [call[1] for call in fixture.docker.calls] == ["create"]
    assert fixture.stops == []


def test_install_reads_the_private_files_before_the_gateway_starts(
    fixture: Fixture, installer: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(_root: Path, manifest: dict[str, object]) -> None:
        assert manifest["identity"] == IDENTITY
        raise Refusal("gateway_roles_changed")

    monkeypatch.setattr(runtime, "verify_runtime_files", refused)
    creator = FakeClientCreator(fixture.docker)
    with pytest.raises(Refusal, match="gateway_roles_changed"):
        run_install(fixture, creator)
    assert installer == ["lock"]
    assert creator.plans == []
    assert fixture.docker.calls == []


def test_install_refuses_a_second_installation(
    fixture: Fixture, installer: list[str]
) -> None:
    install_record(fixture.root)
    creator = FakeClientCreator(fixture.docker)
    with pytest.raises(Refusal, match="tracked_installation_exists"):
        run_install(fixture, creator)
    assert installer == []


def test_install_refuses_existing_containers(
    fixture: Fixture, installer: list[str]
) -> None:
    fixture.docker.add("client", CLIENT)
    creator = FakeClientCreator(fixture.docker)
    with pytest.raises(Refusal, match="installation_not_empty"):
        run_install(fixture, creator)
    assert installer == []


def test_install_withdraws_after_a_failed_client_creation(
    fixture: Fixture, installer: list[str]
) -> None:
    creator = FakeClientCreator(fixture.docker, "creation_history_not_empty")
    with pytest.raises(Refusal, match="creation_history_not_empty"):
        run_install(fixture, creator)
    assert fixture.stops == [IDENTITY]
    assert not (fixture.root / tracked.RECORD).exists()


def test_install_withdraws_after_a_failed_prowlarr_creation(
    fixture: Fixture, installer: list[str]
) -> None:
    fixture.docker.create_output = ""
    creator = FakeClientCreator(fixture.docker)
    with pytest.raises(Refusal, match="prowlarr_creation_unconfirmed"):
        run_install(fixture, creator)
    assert fixture.stops == [IDENTITY]
    assert not (fixture.root / tracked.RECORD).exists()


# --- main and runtime order -------------------------------------------------


def test_main_only_stops_and_reports_refusals(
    fixture: Fixture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[str] = []

    @contextmanager
    def locked(_root: Path) -> Iterator[None]:
        yield

    monkeypatch.setattr(runtime, "locked", locked)
    monkeypatch.setattr(tracked, "stop", lambda *_a: calls.append("stop"))
    storage = ["--storage", str(tmp_path)]
    assert tracked.main(["stop", *storage]) == 0
    assert calls == ["stop"]
    for operation in ("install", "start"):
        with pytest.raises(SystemExit):
            tracked.main([operation, *storage])

    def refuse(*_args: object) -> None:
        raise Refusal("container_ownership")

    def fail(*_args: object) -> None:
        raise OSError("private diagnostic")

    for failure in (refuse, fail):
        monkeypatch.setattr(tracked, "stop", failure)
        assert tracked.main(["stop", *storage]) == 1


def test_runtime_stops_dependents_before_the_gateway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert runtime.STOP_ORDER == ("prowlarr", "client", "gluetun")
    proc = tmp_path / "proc"
    proc.mkdir()
    docker = Docker(proc)
    docker.add("gluetun", GATEWAY, running=True)
    docker.add("client", CLIENT, running=True)
    docker.add("prowlarr", PROWLARR, running=True)
    stopped: list[str] = []

    def command(args: list[str], _data: str | None = None) -> str:
        if args[:2] == ["docker", "stop"]:
            stopped.append(args[-1])
            docker.containers[args[-1]]["State"] = {"Running": False}
            return ""
        return docker(args)

    monkeypatch.setattr(runtime, "command", command)
    monkeypatch.setattr(
        runtime, "installation_manifest", lambda _r: {"identity": IDENTITY}
    )
    runtime.stop(tmp_path, IDENTITY)
    assert stopped == [PROWLARR, CLIENT, GATEWAY]
