"""Exercise the tracked close flow with a disposable ledger and a synthetic daemon."""

import grp
import json
import os
import pwd
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import local_retrieval as runtime
import pytest
import retrieval_lifetime as lifetime
import retrieval_session_containers as containers
import retrieval_session_store as store
from retrieval_config import Refusal
from retrieval_tracked import TrackedIds, write_record

IDENTITY = "a" * 16
IDS = TrackedIds("1" * 64, "2" * 64, "3" * 64)
ORDER = [IDS.prowlarr, IDS.client, IDS.gateway]


class Daemon:
    def __init__(self) -> None:
        self.active = set(ORDER)
        self.names = {
            runtime.PROJECT_PREFIX + IDENTITY + "-" + role: value
            for role, value in IDS.by_role().items()
        }
        self.events: list[str] = []
        self.hidden = set[str]()

    def run(self, args: list[str]) -> str:
        identifier = args[-1]
        if args[1] == "ps":
            if "--no-trunc" in args:
                key = args[args.index("--filter") + 1].removeprefix("id=")
                return key if key in self.hidden or key in self.names.values() else ""
            return "\n".join(self.names)
        if args[1] == "inspect":
            return json.dumps([self.item(name) for name in args[2:]])
        if args[1] == "stop":
            assert args == ["docker", "stop", "--time", "20", identifier]
            self.active.remove(identifier)
        else:
            assert args == ["docker", "rm", identifier]
            assert not self.active
            del self.names[
                next(name for name, v in self.names.items() if v == identifier)
            ]
        self.events.append(args[1] + identifier)
        return identifier

    def item(self, name: str) -> dict[str, object]:
        value = self.names[name]
        running = value in self.active
        return {
            "Name": "/" + name,
            "Id": value,
            "Config": {"Labels": {runtime.OWNER_LABEL: IDENTITY}},
            "State": {
                "Running": running,
                "Status": "running" if running else "exited",
                "Pid": 53 if running else 0,
                "Dead": False,
                "Paused": False,
                "Restarting": False,
            },
        }


@pytest.fixture
def daemon(monkeypatch: pytest.MonkeyPatch) -> Daemon:
    fake = Daemon()
    monkeypatch.setattr(containers, "_docker", fake.run)
    return fake


@pytest.fixture
def issued(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> tuple[str, bytes]:
    """An issued session; indirect `False` stops before the installed marker."""
    monkeypatch.setattr(lifetime, "_ROOT_UID", os.geteuid())
    monkeypatch.setattr(store, "_ROOT", tmp_path)
    root = tmp_path / store._DIRECTORY
    root.mkdir(parents=True, mode=0o700)
    for parent in root.parents:
        if parent == tmp_path:
            break
        parent.chmod(0o755)
    (root / "session.lock").touch(mode=0o600)
    token = uuid4().hex
    write_record(tmp_path, IDS)
    raw = (tmp_path / "tracked.json").read_bytes()
    with store.session_lock(token, closing=False) as session:
        session.issue(IDENTITY)
        session.installing()
        if getattr(request, "param", True):
            session.installed(raw)
    return token, raw


def test_close_with_archive_retry(issued: tuple[str, bytes], daemon: Daemon) -> None:
    token, raw = issued
    archive = Mock(side_effect=[Refusal("archive_failed"), raw])

    def close() -> None:
        store.close_generation(
            token,
            IDENTITY,
            stopped_server_record=lambda _: raw,
            withdraw_engine=lambda _: True,
            archive=archive,
        )

    with pytest.raises(Refusal, match="archive_failed"):
        close()
    with (
        pytest.raises(Refusal, match="start_refused"),
        store.session_lock(uuid4().hex, closing=False),
    ):
        pytest.fail("unarchived session released")
    close()
    assert daemon.events == [action + key for action in ("stop", "rm") for key in ORDER]
    with store.session_lock(uuid4().hex, closing=False):
        pass


def test_withdrawal_required(issued: tuple[str, bytes], daemon: Daemon) -> None:
    token, raw = issued
    archive = Mock()
    with pytest.raises(Refusal, match="engine_unconfirmed"):
        store.close_generation(
            token,
            IDENTITY,
            stopped_server_record=lambda _: raw,
            withdraw_engine=lambda _: False,
            archive=archive,
        )
    archive.assert_not_called()
    assert not daemon.events


def test_replacement_blocks_even_the_first_stop(daemon: Daemon) -> None:
    daemon.names[runtime.PROJECT_PREFIX + IDENTITY + "-gluetun"] = "f" * 64
    session = containers.SessionContainers(IDENTITY, IDS.by_role())
    with pytest.raises(Refusal, match="container_replaced"):
        session.stop(IDS.prowlarr)
    assert not daemon.events


def test_hidden_id_is_not_absent(daemon: Daemon) -> None:
    daemon.names.clear()
    daemon.hidden.add(IDS.gateway)
    session = containers.SessionContainers(IDENTITY, IDS.by_role())
    with pytest.raises(Refusal, match="absence_unconfirmed"):
        session.inspect(IDS.gateway)


def test_running_or_untracked_id_cannot_be_removed(daemon: Daemon) -> None:
    client = containers.SessionContainers(IDENTITY, IDS.by_role())
    for identifier in (IDS.gateway, "e" * 64):
        with pytest.raises(Refusal):
            client.remove(identifier)
    assert not daemon.events


@pytest.mark.parametrize(
    "ids",
    [
        {},
        {"other": "1" * 64},
        {"client": "short"},
        {"client": "1" * 64, "gluetun": "1" * 64},
    ],
)
def test_unclear_ids_are_refused(ids: dict[str, str]) -> None:
    with pytest.raises(Refusal, match="container_invalid"):
        containers.SessionContainers(IDENTITY, ids)


def test_an_invalid_installation_name_is_refused() -> None:
    ids = IDS.by_role()
    with pytest.raises(Refusal, match="installation_invalid"):
        containers.SessionContainers("../x", ids)
    with pytest.raises(Refusal, match="installation_invalid"):
        containers.installation_inventory("../x")


def test_a_container_that_does_not_stop_is_refused(
    daemon: Daemon, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        containers, "_docker", lambda a: "" if a[1] == "stop" else daemon.run(a)
    )
    session = containers.SessionContainers(IDENTITY, IDS.by_role())
    with pytest.raises(Refusal, match="stop_unconfirmed"):
        session.stop(IDS.client)


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (subprocess.CompletedProcess([], 1, b""), "docker_unconfirmed"),
        (subprocess.CompletedProcess([], 0, b"\xff"), "docker_unavailable"),
        (subprocess.TimeoutExpired("docker", 30), "docker_unavailable"),
        (OSError(), "docker_unavailable"),
    ],
)
def test_a_docker_error_is_never_an_empty_answer(
    monkeypatch: pytest.MonkeyPatch, answer: object, reason: str
) -> None:
    monkeypatch.setattr(containers, "docker_group", lambda: 123)
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=[answer]))
    with pytest.raises(Refusal, match=reason):
        containers.project_running("popcorntv")


def test_only_docker_runs_and_a_missing_operator_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(Refusal, match="operator_unavailable"):
        containers._docker(["sh", "-c", "true"])
    monkeypatch.setattr(pwd, "getpwuid", Mock(side_effect=KeyError))
    with pytest.raises(Refusal, match="docker_unavailable"):
        containers.docker_group()


def test_fixed_local_operator(monkeypatch: pytest.MonkeyPatch) -> None:
    run = Mock(return_value=subprocess.CompletedProcess([], 0, b"ok"))
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(
        pwd,
        "getpwuid",
        lambda _: SimpleNamespace(pw_gid=1000, pw_name="operator"),
    )
    monkeypatch.setattr(grp, "getgrnam", lambda _: SimpleNamespace(gr_gid=123))
    monkeypatch.setattr(os, "getgrouplist", lambda *_: [1000, 123])
    assert containers._docker(["docker", "ps"]) == "ok"
    assert run.call_args.args[0] == [
        "/usr/bin/docker",
        "--host",
        "unix:///var/run/docker.sock",
        "ps",
    ]
    opts = run.call_args.kwargs
    assert (opts["user"], opts["group"], opts["extra_groups"]) == (1000, 1000, [123])
    monkeypatch.setattr(os, "getgrouplist", lambda *_: [1000])
    with pytest.raises(Refusal, match="operator_unavailable"):
        containers._docker(["docker", "ps"])
    run.assert_called_once()


@pytest.mark.parametrize("issued", [False], indirect=True)
def test_partial_install_requires_exact_owner_confirmation_and_resumes(
    issued: tuple[str, bytes], daemon: Daemon
) -> None:
    token, _ = issued
    del daemon.names[runtime.PROJECT_PREFIX + IDENTITY + "-prowlarr"]
    daemon.active.remove(IDS.prowlarr)
    confirmed = containers.installation_inventory(IDENTITY)
    assert confirmed == {"client": IDS.client, "gluetun": IDS.gateway}

    archive = Mock(side_effect=[Refusal("archive_failed"), None])

    def close(expected: dict[str, str] | None) -> None:
        store.close_generation(
            token,
            IDENTITY,
            stopped_server_record=lambda _: None,
            withdraw_engine=lambda _: True,
            confirmed=expected,
            archive=archive,
        )

    for wrong in (
        None,
        {"gluetun": IDS.gateway},
        dict(confirmed, client="f" * 64),
        {"client": IDS.client},
    ):
        with pytest.raises(Refusal):
            close(wrong)
    assert not daemon.events
    with pytest.raises(Refusal, match="archive_failed"):
        close(confirmed)
    evidence = archive.call_args.args[1]
    archive.side_effect = None
    archive.return_value = evidence
    with pytest.raises(Refusal, match="confirmation_mismatch"):
        close({"gluetun": IDS.gateway})
    # The list is remembered: the same plain command finishes the close.
    close(None)
    assert daemon.events == [
        action + key for action in ("stop", "rm") for key in ORDER[1:]
    ]


def test_restarted_id_after_interrupted_removal_is_not_stopped_again(
    issued: tuple[str, bytes],
    daemon: Daemon,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token, raw = issued
    archive = Mock()

    def close() -> None:
        store.close_generation(
            token,
            IDENTITY,
            stopped_server_record=lambda _: raw,
            withdraw_engine=lambda _: True,
            archive=archive,
        )

    with monkeypatch.context() as patch:
        patch.setattr(
            containers.SessionContainers,
            "remove",
            Mock(side_effect=Refusal("uncertain")),
        )
        with pytest.raises(Refusal, match="uncertain"):
            close()
    daemon.active.add(IDS.prowlarr)
    with pytest.raises(Refusal, match="stop_unconfirmed"):
        close()
    assert daemon.events == ["stop" + key for key in ORDER]
    archive.assert_not_called()


def test_other_installation_refused_before_any_callback(
    issued: tuple[str, bytes], daemon: Daemon
) -> None:
    token, _ = issued
    boundary, ids = Mock(), IDS.by_role()
    with pytest.raises(Refusal, match="installation_mismatch"):
        store.close_generation(
            token,
            "b" * 16,
            stopped_server_record=boundary,
            withdraw_engine=boundary,
            archive=boundary,
            confirmed=ids,
        )
    boundary.assert_not_called()
    assert not daemon.events


@pytest.mark.parametrize(
    ("key", "value"),
    [("Pid", 0), ("Dead", True), ("Paused", True), ("Restarting", True)],
)
def test_inconsistent_running_state_refuses_stop(
    daemon: Daemon, monkeypatch: pytest.MonkeyPatch, key: str, value: object
) -> None:
    original = daemon.item

    def inconsistent(name: str) -> dict[str, object]:
        item = original(name)
        state = item["State"]
        assert isinstance(state, dict)
        state[key] = value
        return item

    monkeypatch.setattr(daemon, "item", inconsistent)
    session = containers.SessionContainers(IDENTITY, IDS.by_role())
    with pytest.raises(Refusal, match="state_unknown"):
        session.stop(IDS.gateway)
    assert not daemon.events
