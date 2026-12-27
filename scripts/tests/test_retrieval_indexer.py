"""Set up the acquisition Prowlarr (#636) against a synthetic Docker, systemd and Prowlarr."""

from __future__ import annotations

import getpass
import json
import os
import sys
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote, quote_plus

import local_retrieval as runtime
import pytest
import retrieval_indexer as indexer
import retrieval_session_engine as engine
import retrieval_tracked as tracked
from retrieval_config import Refusal
from test_retrieval_tracked import (
    CLIENT,
    GATEWAY,
    IDS,
    PROWLARR,
    write_prowlarr_settings,
)

GENERATION, KEY = "12345678123442348234123456789abc", "f" * 32
PASSWORD = "é a&b%+ \"\\'longer"
NAMESPACE = "net:[4026531840]"
Rows = list[dict[str, object]]


def shows_a_secret(text: str) -> bool:
    """Look for the key and the password, raw or as JSON, curl or a form would write it."""
    escaped = json.dumps(PASSWORD)[1:-1]
    forms = [KEY, PASSWORD, escaped, json.dumps(escaped)[1:-1]]
    forms += [json.dumps(PASSWORD, ensure_ascii=False)[1:-1]]
    forms += [quote(PASSWORD), quote(PASSWORD, safe=""), quote_plus(PASSWORD)]
    return any(form in text for form in forms)


def definition() -> dict[str, object]:
    """The type of source as Prowlarr 3.3.0.5894 describes it. Other definitions number choices otherwise."""

    def options(*names: str) -> Rows:
        return [{"value": n, "name": name} for n, name in enumerate(names)]

    return {
        "definitionName": "internetarchive",
        "name": "Internet Archive",
        "protocol": "torrent",
        "privacy": "public",
        "enable": True,
        "redirect": False,
        "indexerUrls": ["https://archive.org/"],
        "fields": [
            {"name": "baseUrl"},
            {"name": "titleOnly", "value": True},
            {"name": "noMagnet", "value": False},
            {
                "name": "sort",
                "value": 2,
                "selectOptions": options("size", "downloads", "created"),
            },
            {"name": "type", "value": 0, "selectOptions": options("asc", "desc")},
        ],
    }


class World:
    """One session: containers, engine, files and a Prowlarr that keeps its own state."""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.storage, self.root = base, base / "retrieval"
        for name in ("transfer", "transfer/downloads", "downloads"):
            (self.root / name).mkdir(parents=True, mode=0o700)
        write_prowlarr_settings(self.root)
        tracked.write_record(self.root, IDS)
        for pid in ("41", "42"):
            (base / "proc" / pid / "ns").mkdir(parents=True)
            (base / "proc" / pid / "ns/net").symlink_to(NAMESPACE)
        self.containers: dict[str, dict[str, object]] = {
            GATEWAY: {
                "Id": GATEWAY,
                "State": {"Running": True, "Pid": 41},
                "HostConfig": {"PortBindings": {}, "PublishAllPorts": False},
                "NetworkSettings": {"Ports": {"8000/tcp": None}},
            },
            PROWLARR: {
                "Id": PROWLARR,
                "State": {"Running": True, "Pid": 42},
                "HostConfig": {"NetworkMode": "container:" + GATEWAY},
            },
        }
        self.config = SimpleNamespace(
            installation_root=self.root,
            inspection_binding=SimpleNamespace(
                client_id=CLIENT, namespace_id=NAMESPACE
            ),
            network=SimpleNamespace(gateway_id=GATEWAY),
            prowlarr_port=9696,
        )
        self.engine, self.server, self.processes = (
            "active",
            "",
            "PID COMMAND\n7 curl --fail\n",
        )
        self.host: dict[str, object] = {"username": "", "apiKey": KEY}
        self.password = ""
        self.sources: Rows = []
        self.schema: Rows = [{"definitionName": "other"}, definition()]
        self.others: dict[str, Rows] = {}
        self.test_status = 200
        self.lost: dict[str, bool] = {}
        self.on: dict[str, Callable[[], object]] = {}
        self.answers: dict[str, str] = {}
        self.commands: list[list[str]] = []
        self.requests: list[str] = []
        self.typed: list[str] = []
        self.elapsed, self.seconds, self.sent = 0.0, 0, ""
        monkeypatch.setattr(runtime, "command", self.command)
        monkeypatch.setattr(indexer, "_PROC", base / "proc")
        monkeypatch.setattr(
            indexer, "load_native_configuration", lambda _generation: self.config
        )
        monkeypatch.setattr(
            indexer,
            "load_prowlarr_key",
            lambda _generation, _now: SimpleNamespace(value=lambda _now: KEY),
        )
        monkeypatch.setattr(engine, "_systemctl", self.systemctl)
        monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
        monkeypatch.setattr(getpass, "getpass", self.type)

    def type(self, _prompt: str) -> str:
        if "prompt" in self.on:
            self.on["prompt"]()
        return self.typed.pop(0)

    def systemctl(self, arguments: list[str]) -> str:
        return (
            f"Id={arguments[-1]}\nLoadState=loaded\nActiveState={self.engine}\n"
            "Job=\nMainPID=9\n"
        )

    def command(self, arguments: list[str], data: str | None = None) -> str:
        self.commands.append(arguments)
        if arguments[:2] == ["docker", "inspect"]:
            return json.dumps([self.containers[arguments[2]]])
        if arguments[:2] == ["docker", "ps"]:
            assert "popcorntv-pi-staging" in arguments[-1]
            return self.server
        if arguments[:2] == ["docker", "top"]:
            return self.processes
        assert arguments[:4] == ["docker", "exec", "-i", PROWLARR]
        assert data is not None
        self.sent += data
        self.seconds = int(arguments[arguments.index("--max-time") + 1])
        if arguments[-1].endswith("/login"):
            if self.lost.get("login"):
                raise Refusal("external_command_failed")
            good = data == self.password
            tail = "" if good else "login?loginFailed=true"
            return self.answers.get("login", "302 http://127.0.0.1:9696/" + tail)
        return self.http(data)

    def http(self, data: str) -> str:
        """Decode the curl configuration as curl does, then answer like Prowlarr."""
        values = dict(line.split(" = ", 1) for line in data.splitlines())
        path = json.loads(values["url"]).removeprefix("http://127.0.0.1:9696")
        name = json.loads(values["request"]) + " " + path
        assert f"X-Api-Key: {KEY}" in data
        self.requests.append(name)
        body = json.loads(json.loads(values.get("data-raw", '"null"')))
        if name in self.on:
            self.on[name]()
        if name in self.answers:
            return self.answers[name]
        answer = self.handle(name, body)
        if self.lost.get(name):
            self.elapsed += self.seconds
            raise Refusal("external_command_failed")
        return answer

    def handle(self, name: str, body: dict[str, object]) -> str:
        if name == "PUT /api/v1/config/host":
            self.password = str(body["password"])
            assert body["passwordConfirmation"] == self.password
            self.host = {**body, "password": "hash"}
            return "{}\n202"
        if name == "POST /api/v1/indexer":
            if self.test_status == 200:
                self.sources.append({**deepcopy(body), "id": 1 + len(self.sources)})
            return "{}\n" + (
                "201" if self.test_status == 200 else str(self.test_status)
            )
        if name == "POST /api/v1/indexer/test":
            return "{}\n" + str(self.test_status)
        path = name.removeprefix("GET ")
        known: dict[str, object] = {
            "/ping": {"status": "OK"},
            "/api/v1/config/host": self.host,
            "/api/v1/indexer": self.sources,
            "/api/v1/indexer/schema": self.schema,
        }
        value = known.get(path, self.others.get(path.rpartition("/")[2], []))
        return json.dumps(value, indent=2) + "\n200"

    def sleep(self, seconds: float) -> None:
        self.elapsed += seconds
        if "sleep" in self.on:
            self.on["sleep"]()

    def run(self, *typed: str) -> int:
        self.typed = list(typed)
        clock = indexer.Clock(now=lambda: self.elapsed, sleep=self.sleep)
        return indexer.set_up(GENERATION, self.storage, clock)

    def refused(self, reason: str, *typed: str) -> None:
        with pytest.raises(Refusal, match=f"^{reason}$"):
            self.run(*typed)

    def changes(self) -> list[str]:
        return [name for name in self.requests if not name.startswith("GET ")]


@pytest.fixture(autouse=True)
def docker_host(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give back the variable that the command sets."""
    monkeypatch.setenv("DOCKER_HOST", "")


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return World(tmp_path, monkeypatch)


@pytest.fixture
def ready(world: World) -> World:
    """The same session after a first complete run."""
    world.run(PASSWORD, PASSWORD)
    world.requests.clear()
    return world


def test_first_run_creates_the_account_then_the_recorded_source(world: World) -> None:
    assert world.run(PASSWORD, PASSWORD) == 1
    assert world.changes() == ["PUT /api/v1/config/host", "POST /api/v1/indexer"]
    assert world.host["username"] == "owner"
    source = world.sources[0]
    fields = {row["name"]: row["value"] for row in source["fields"]}  # type: ignore[attr-defined]
    assert fields == {
        "baseUrl": "https://archive.org/",
        "titleOnly": True,
        "noMagnet": True,
        "sort": 1,
        "type": 1,
    }
    assert source["enable"] is True
    assert source["redirect"] is False


def test_second_run_only_tests_and_gives_the_same_number(ready: World) -> None:
    host, sources = deepcopy((ready.host, ready.sources))
    assert ready.run(PASSWORD) == 1
    assert ready.changes() == ["POST /api/v1/indexer/test"]
    assert ready.host == host
    assert ready.sources == sources


def test_an_interrupted_run_continues_with_the_missing_source(world: World) -> None:
    world.test_status = 400
    world.refused("indexer_test_failed", PASSWORD, PASSWORD)
    assert world.host["username"] == "owner"
    assert world.sources == []
    world.test_status = 200
    assert world.run(PASSWORD) == 1


def test_no_secret_is_in_an_argument_or_an_output(
    world: World, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    world.typed = [PASSWORD, PASSWORD]
    arguments = ["--generation", GENERATION, "--storage", str(world.storage)]
    assert indexer.main(arguments) == 0
    seen = capsys.readouterr()
    assert json.loads(seen.out) == {"indexerId": 1}
    arguments = [argument for command in world.commands for argument in command]
    assert not any(map(shows_a_secret, [*arguments, seen.out, seen.err, caplog.text]))
    assert shows_a_secret("password=" + PASSWORD)
    assert shows_a_secret(world.sent)
    assert shows_a_secret(world.sent.replace(KEY, ""))
    assert os.environ["DOCKER_HOST"] == "unix:///var/run/docker.sock"


def _set(target: dict[str, object], key: str, value: object) -> None:
    target[key] = value


PLACES: dict[str, tuple[str, Callable[[World], object]]] = {
    "other client": (
        "indexer_session_mismatch",
        lambda w: setattr(w.config.inspection_binding, "client_id", "9" * 64),
    ),
    "other gateway": (
        "indexer_session_mismatch",
        lambda w: setattr(w.config.network, "gateway_id", "9" * 64),
    ),
    "other storage": (
        "indexer_session_mismatch",
        lambda w: setattr(w.config, "installation_root", Path("/other/retrieval")),
    ),
    "engine": ("indexer_engine_stopped", lambda w: setattr(w, "engine", "inactive")),
    "server": ("session_server_running", lambda w: setattr(w, "server", "abc\n")),
    "film": (
        "indexer_session_has_film",
        lambda w: (
            w.root / "transfer/downloads/12345678-1234-4234-8234-123456789abc"
        ).mkdir(mode=0o700),
    ),
    "unknown file": (
        "session_holds_files",
        lambda w: (w.root / "downloads/other").touch(),
    ),
    "gateway stopped": (
        "indexer_container_stopped",
        lambda w: _set(w.containers[GATEWAY], "State", {"Running": False}),
    ),
    "Prowlarr stopped": (
        "indexer_container_stopped",
        lambda w: _set(w.containers[PROWLARR], "State", {"Running": False}),
    ),
    "port asked": (
        "indexer_port_published",
        lambda w: _set(
            w.containers[GATEWAY],
            "HostConfig",
            {"PortBindings": {"9696/tcp": [{}]}, "PublishAllPorts": False},
        ),
    ),
    "all ports": (
        "indexer_port_published",
        lambda w: _set(w.containers[GATEWAY], "HostConfig", {"PublishAllPorts": True}),
    ),
    "port open": (
        "indexer_port_published",
        lambda w: _set(
            w.containers[GATEWAY],
            "NetworkSettings",
            {"Ports": {"9696/tcp": [{"HostPort": "9696"}]}},
        ),
    ),
    "no gateway settings": (
        "container_inspection_invalid",
        lambda w: _set(w.containers[GATEWAY], "HostConfig", None),
    ),
    "other network": (
        "gateway_replaced_rebuild_required",
        lambda w: _set(w.containers[PROWLARR], "HostConfig", {"NetworkMode": "host"}),
    ),
    "other namespace": (
        "gateway_replaced_rebuild_required",
        lambda w: setattr(w.config.inspection_binding, "namespace_id", "net:[1]"),
    ),
    "login off": (
        "prowlarr_settings_unsafe",
        lambda w: write_prowlarr_settings(w.root, "<Config></Config>"),
    ),
}


@pytest.mark.parametrize("case", PLACES)
def test_an_unsafe_session_is_refused_before_any_request(
    world: World, case: str
) -> None:
    reason, change = PLACES[case]
    change(world)
    world.refused(reason, PASSWORD, PASSWORD)
    assert world.requests == []


@pytest.mark.parametrize("case", ["engine", "server", "port open", "film", "login off"])
def test_the_same_change_during_the_run_is_refused_at_the_end(
    world: World, case: str
) -> None:
    reason, change = PLACES[case]
    world.on["POST /api/v1/indexer"] = lambda: change(world)
    world.refused(reason, PASSWORD, PASSWORD)


def test_a_request_left_by_an_interruption_is_refused_first(world: World) -> None:
    world.processes += (
        "8 curl -q --silent --noproxy * --proto =http --max-time 60 --config -\n"
    )
    world.refused("indexer_request_running", PASSWORD, PASSWORD)
    assert world.requests == []


def test_a_request_left_at_the_end_is_refused(world: World) -> None:
    left = "8 curl -q --silent --noproxy * --proto =http --max-time 60\n"
    world.on["POST /api/v1/indexer"] = lambda: setattr(world, "processes", left)
    world.refused("indexer_request_running", PASSWORD, PASSWORD)


def test_a_prowlarr_that_starts_slowly_is_waited_for(world: World) -> None:
    world.lost["GET /ping"] = True
    world.on["sleep"] = lambda: world.lost.update({"GET /ping": world.elapsed < 20})
    assert world.run(PASSWORD, PASSWORD) == 1


def test_a_prowlarr_that_never_answers_is_refused(world: World) -> None:
    world.answers["GET /ping"] = "\n503"
    world.refused("indexer_prowlarr_not_ready", PASSWORD, PASSWORD)
    assert world.elapsed == 60
    assert world.changes() == []


CONTENTS: dict[str, tuple[str, Callable[[World], object]]] = {
    "account": ("indexer_other_account", lambda w: _set(w.host, "username", "else")),
    "download client": (
        "indexer_other_application",
        lambda w: w.others.update(downloadclient=[{}]),
    ),
    "application": (
        "indexer_other_application",
        lambda w: w.others.update(applications=[{}]),
    ),
    "proxy": (
        "indexer_other_application",
        lambda w: w.others.update(indexerProxy=[{}]),
    ),
    "other source": (
        "indexer_other_source",
        lambda w: w.sources.append({"id": 1, "definitionName": "other"}),
    ),
    "default settings": (
        "indexer_other_source",
        lambda w: w.sources.append({**definition(), "id": 1}),
    ),
    "wrong key": (
        "indexer_key_refused",
        lambda w: w.answers.update({"GET /api/v1/config/host": "\n401"}),
    ),
    "error": (
        "indexer_answer_invalid",
        lambda w: w.answers.update({"GET /api/v1/config/host": "{}\n500"}),
    ),
    "not a status": (
        "indexer_answer_invalid",
        lambda w: w.answers.update({"GET /api/v1/config/host": "{}\n000"}),
    ),
    "not JSON": (
        "indexer_answer_invalid",
        lambda w: w.answers.update({"GET /api/v1/config/host": "<html>\n200"}),
    ),
    "not settings": (
        "indexer_answer_invalid",
        lambda w: w.answers.update({"GET /api/v1/config/host": "[]\n200"}),
    ),
    "not a list": (
        "indexer_answer_invalid",
        lambda w: w.answers.update({"GET /api/v1/indexer": "{}\n200"}),
    ),
}


@pytest.mark.parametrize("case", CONTENTS)
def test_a_foreign_or_unclear_prowlarr_is_left_as_it_is(
    world: World, case: str
) -> None:
    reason, change = CONTENTS[case]
    change(world)
    world.refused(reason, PASSWORD, PASSWORD)
    assert world.changes() == []


@pytest.mark.parametrize(
    "change",
    [
        lambda row: row.update(enable=False),
        lambda row: row.update(redirect=True),
        lambda row: row["fields"][0].update(value="https://example.org/"),
        lambda row: row["fields"][2].update(value=False),
        lambda row: row["fields"][3].update(value=0),
    ],
)
def test_a_changed_source_is_never_repaired(
    ready: World, change: Callable[[dict[str, object]], None]
) -> None:
    change(ready.sources[0])
    ready.refused("indexer_other_source", PASSWORD)
    assert ready.changes() == []


def test_a_second_source_is_refused(ready: World) -> None:
    ready.sources.append({"id": 2, "definitionName": "other"})
    ready.refused("indexer_other_source", PASSWORD)


def test_a_prowlarr_that_hangs_is_refused_within_one_minute(world: World) -> None:
    world.lost["GET /ping"] = True
    world.refused("indexer_prowlarr_not_ready")
    assert world.elapsed >= 55
    assert world.elapsed <= 60


@pytest.mark.parametrize("recovers", [True, False])
def test_a_slow_definition_read_is_tried_again_within_two_minutes(
    world: World, recovers: bool
) -> None:
    name = "GET /api/v1/indexer/schema"
    world.lost[name] = True
    world.on["sleep"] = lambda: world.lost.update({name: not recovers})
    if recovers:
        assert world.run(PASSWORD, PASSWORD) == 1
    else:
        world.refused("indexer_definition_missing")
        assert world.requests.count(name) == 2
        assert world.elapsed <= 120
    assert world.elapsed >= 60


def test_an_answer_that_never_comes_is_named(world: World) -> None:
    world.lost["GET /api/v1/indexer"] = True
    world.refused("indexer_no_answer")


def test_a_late_definition_is_waited_for(world: World) -> None:
    schema, world.schema = world.schema, []
    world.on["sleep"] = lambda: world.schema.extend(
        schema if world.elapsed == 30 else []
    )
    assert world.run(PASSWORD, PASSWORD) == 1
    assert world.requests.count("GET /api/v1/indexer/schema") == 3


def test_a_missing_definition_is_refused_before_the_password(world: World) -> None:
    world.schema = []
    world.refused("indexer_definition_missing")
    assert world.elapsed == 120
    assert world.changes() == []


@pytest.mark.parametrize(
    "change",
    [
        lambda row: row.update(privacy="private"),
        lambda row: row.update(protocol="usenet"),
        lambda row: row.update(indexerUrls=["https://example.org/"]),
        lambda row: row.update(indexerUrls=None),
        lambda row: row["fields"].pop(),
        lambda row: row["fields"][3].update(selectOptions=[]),
    ],
)
def test_a_changed_definition_is_refused_before_the_password(
    world: World, change: Callable[[dict[str, object]], None]
) -> None:
    change(world.schema[1])
    world.refused("indexer_definition_changed")
    assert world.changes() == []


def test_two_definitions_with_this_name_are_refused(world: World) -> None:
    world.schema.append(definition())
    world.refused("indexer_definition_changed")


@pytest.mark.parametrize(
    ("typed", "reason"),
    [
        (["short", "short"], "indexer_password_too_weak"),
        (["twelve chars\n", ""], "indexer_password_too_weak"),
        ([PASSWORD, PASSWORD + "x"], "indexer_passwords_differ"),
    ],
)
def test_a_bad_new_password_changes_nothing(
    world: World, typed: list[str], reason: str
) -> None:
    world.refused(reason, *typed)
    assert world.changes() == []


@pytest.mark.parametrize("case", ["account", "source", "server", "request"])
def test_what_changes_during_the_prompt_is_never_overwritten(
    world: World, case: str
) -> None:
    left = "8 curl -q --silent --noproxy * --proto =http\n"
    changes: dict[str, tuple[str, Callable[[], object]]] = {
        "account": (
            "indexer_setup_changed",
            lambda: world.host.update(username="owner"),
        ),
        "source": (
            "indexer_other_source",
            lambda: world.sources.append({**definition(), "id": 1}),
        ),
        "server": ("session_server_running", lambda: setattr(world, "server", "a")),
        "request": (
            "indexer_request_running",
            lambda: setattr(world, "processes", left),
        ),
    }
    reason, world.on["prompt"] = changes[case]
    world.refused(reason, PASSWORD, PASSWORD)
    assert world.changes() == []


def test_an_account_without_an_answer_continues_on_the_next_run(world: World) -> None:
    world.lost["PUT /api/v1/config/host"] = True
    world.refused("indexer_account_unconfirmed", PASSWORD, PASSWORD)
    assert world.sources == []
    assert world.run(PASSWORD) == 1


def test_a_sign_in_without_an_answer_is_named(world: World) -> None:
    world.lost["login"] = True
    world.refused("indexer_no_answer", PASSWORD, PASSWORD)
    assert world.sources == []


def test_a_source_that_prowlarr_stores_later_is_tested_on_the_next_run(
    world: World,
) -> None:
    kept: Rows = []
    world.lost["POST /api/v1/indexer"] = True
    world.on["GET /api/v1/indexer"] = lambda: (
        kept.extend(world.sources) or world.sources.clear()  # type: ignore[func-returns-value]
        if world.lost and "POST /api/v1/indexer" in world.requests
        else None
    )
    world.refused("indexer_creation_unconfirmed", PASSWORD, PASSWORD)
    world.lost.clear()
    world.sources.extend(kept)
    world.requests.clear()
    assert world.run(PASSWORD) == 1
    assert world.changes() == ["POST /api/v1/indexer/test"]


def test_a_wrong_password_never_resets_the_account(ready: World) -> None:
    ready.refused("indexer_password_refused", "another password")
    assert ready.changes() == []


def test_without_a_terminal_the_password_is_never_asked(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    world.refused("indexer_terminal_required")
    assert world.changes() == []


def test_a_refused_account_or_an_unknown_sign_in_stops_the_run(world: World) -> None:
    world.answers["PUT /api/v1/config/host"] = "{}\n400"
    world.refused("indexer_account_refused", PASSWORD, PASSWORD)
    del world.answers["PUT /api/v1/config/host"]
    world.answers["login"] = "500 "
    world.refused("indexer_answer_invalid", PASSWORD, PASSWORD)
    assert "POST /api/v1/indexer" not in world.requests


@pytest.mark.parametrize("stored", [True, False])
def test_an_answer_lost_after_the_creation_reads_the_source_again(
    world: World, stored: bool
) -> None:
    world.lost["POST /api/v1/indexer"] = True
    world.test_status = 200 if stored else 503
    if stored:
        assert world.run(PASSWORD, PASSWORD) == 1
    else:
        world.refused("indexer_creation_unconfirmed", PASSWORD, PASSWORD)


def test_a_wrong_key_during_the_creation_or_the_test_keeps_its_reason(
    world: World,
) -> None:
    world.answers["POST /api/v1/indexer"] = "\n401"
    world.refused("indexer_key_refused", PASSWORD, PASSWORD)
    del world.answers["POST /api/v1/indexer"]
    world.run(PASSWORD)
    world.answers["POST /api/v1/indexer/test"] = "\n401"
    world.refused("indexer_key_refused", PASSWORD)


@pytest.mark.parametrize(
    ("status", "lost", "reason"),
    [
        (400, False, "indexer_test_failed"),
        (500, False, "indexer_test_unconfirmed"),
        (200, True, "indexer_test_unconfirmed"),
    ],
)
def test_an_existing_source_needs_a_clear_success(
    ready: World, status: int, lost: bool, reason: str
) -> None:
    ready.test_status, ready.lost["POST /api/v1/indexer/test"] = status, lost
    ready.refused(reason, PASSWORD)
    assert len(ready.sources) == 1


@pytest.mark.parametrize("lose", ["source", "account"])
def test_what_disappears_during_the_run_is_refused(ready: World, lose: str) -> None:
    def change() -> None:
        if lose == "source":
            ready.sources.clear()
        else:
            ready.host["username"] = ""

    ready.on["POST /api/v1/indexer/test"] = change
    ready.refused("indexer_setup_changed", PASSWORD)


def test_another_key_or_port_during_the_run_is_refused(ready: World) -> None:
    ready.on["POST /api/v1/indexer/test"] = lambda: setattr(
        ready.config, "prowlarr_port", 9697
    )
    ready.refused("indexer_setup_changed", PASSWORD)


def test_a_source_without_a_number_is_refused(ready: World) -> None:
    ready.sources[0]["id"] = 0
    ready.refused("indexer_answer_invalid", PASSWORD)


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (Refusal("indexer_test_failed"), "indexer_test_failed"),
        (OSError("/private/path"), "indexer_command_failed"),
        (KeyboardInterrupt(), "indexer_interrupted"),
    ],
)
def test_the_command_answers_with_one_line(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error: BaseException,
    reason: str,
) -> None:
    def fail(_generation: str, _storage: Path) -> int:
        raise error

    monkeypatch.setattr(indexer, "set_up", fail)
    assert indexer.main(["--generation", GENERATION, "--storage", "/x"]) == 1
    assert capsys.readouterr().out == json.dumps({"refused": reason}) + "\n"


def test_root_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    assert indexer.main(["--generation", GENERATION, "--storage", "/x"]) == 1
    assert "non_root_operator_required" in capsys.readouterr().out
