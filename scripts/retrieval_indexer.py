"""Create the account of the acquisition Prowlarr and add Internet Archive, without its page (#636).

`python3 -I -B retrieval_indexer.py --generation <hex> --storage <path>`

Run by the owner as uid 1000, in a session with no film and before the server starts. It answers
with one JSON line: the number of the source, or the reason of a refusal. Nothing is opened: each
request is one `docker exec` in the recorded Prowlarr container. The API key and the password go
on standard input only. The installation lock is never taken, because the engine needs it.
An existing account or source is never replaced.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__":
    # `-I` implies `-P`: add only this root-owned package directory, before any sibling import.
    sys.path.insert(0, str(Path(__file__).absolute().parent))

import argparse
import getpass
import json
import logging
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import local_retrieval as runtime
import retrieval_lifetime as lifetime
import retrieval_session_engine as engine
import retrieval_tracked as tracked
from retrieval_config import Refusal
from retrieval_native_config import load_native_configuration
from retrieval_native_main import load_prowlarr_key
from retrieval_session import STAGING_PROJECT
from retrieval_session_film import held_film

LOGGER = logging.getLogger("retrieval.indexer")
_PROC = Path("/proc")
USERNAME = "owner"
PASSWORD_MINIMUM = 12
DEFINITION = "internetarchive"
ADDRESS = "https://archive.org/"
# Settings recorded for the first film (deploy/local-discovery/prowlarr-acquisition-setup.md).
SWITCHES = {"titleOnly": True, "noMagnet": True}
# Prowlarr numbers these choices from the definition, so they are found by name.
CHOICES = {"sort": "downloads", "type": "desc"}
READY_SECONDS = 60.0
DEFINITION_SECONDS = 120.0
DEFINITION_INTERVAL = 15.0
# `-q` first: no curlrc is read. The health check of the image has no `-q`, so it never matches.
# No proxy: the key and the password must never leave the container.
CURL = ("curl", "-q", "--silent", "--noproxy", "*", "--proto", "=http")
REQUEST_SECONDS = 60
READY_REQUEST_SECONDS = 5
_EMPTY = ("downloadclient", "applications", "indexerProxy")

Row = dict[str, object]


@dataclass(frozen=True)
class Place:
    """The Prowlarr of this session, and the key and port that the engine uses."""

    container: str
    port: int
    key: str = field(repr=False)


@dataclass(frozen=True)
class Found:
    """What Prowlarr already holds: its host settings, and our source or none."""

    host: Row
    source: Row | None

    @property
    def account(self) -> bool:
        return self.host.get("username") == USERNAME


@dataclass(frozen=True)
class Clock:
    """Time, replaced by a double in the tests."""

    now: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep


_CLOCK = Clock()


def _rows(value: object) -> list[Row]:
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise Refusal("indexer_answer_invalid")
    return value


def _json(text: str) -> object:
    try:
        return json.loads(text)
    except ValueError:
        raise Refusal("indexer_answer_invalid") from None


def _number(row: Row) -> int:
    value = row.get("id")
    if type(value) is not int or value < 1:
        raise Refusal("indexer_answer_invalid")
    return value


class Prowlarr:
    """One request at a time, inside the recorded container."""

    def __init__(self, place: Place) -> None:
        self._place = place
        self._base = f"http://127.0.0.1:{place.port}"
        self._exec = ["docker", "exec", "-i", place.container, *CURL]

    def _send(self, arguments: list[str], data: str, seconds: int) -> str:
        limit = ["--max-time", str(seconds)]
        return runtime.command([*self._exec, *limit, *arguments], data)

    def call(
        self,
        method: str,
        path: str,
        body: Row | None = None,
        seconds: int = REQUEST_SECONDS,
    ) -> tuple[int, str]:
        """Return the status and the answer. Status 0 means no answer: the result is unknown."""
        lines = [
            f'url = "{self._base}{path}"',
            f'request = "{method}"',
            f'header = "X-Api-Key: {self._place.key}"',
            'header = "Content-Type: application/json"',
        ]
        if body is not None:
            # The outer encoding escapes quotes and backslashes for the curl configuration.
            lines.append("data-raw = " + json.dumps(json.dumps(body)))
        arguments = ["--write-out", "\\n%{http_code}", "--config", "-"]
        try:
            answer = self._send(arguments, "\n".join(lines) + "\n", seconds)
        except Refusal:
            return 0, ""
        text, _, status = answer.rpartition("\n")
        if re.fullmatch(r"[1-5][0-9]{2}", status) is None:
            raise Refusal("indexer_answer_invalid")
        if status == "401":
            raise Refusal("indexer_key_refused")
        return int(status), text

    def read(self, path: str) -> object:
        status, text = self.call("GET", path)
        if status == 0:
            raise Refusal("indexer_no_answer")
        if status != 200:
            raise Refusal("indexer_answer_invalid")
        return _json(text)

    def signs_in(self, password: str) -> bool:
        """Sign in as a browser would. Only the redirection to the first page is a success."""
        arguments = [
            *("--output", "/dev/null", "--write-out", "%{http_code} %{redirect_url}"),
            *("--data-urlencode", "username=" + USERNAME),
            *("--data-urlencode", "password@-", self._base + "/login"),
        ]
        try:
            answer = self._send(arguments, password, REQUEST_SECONDS)
        except Refusal:
            raise Refusal("indexer_no_answer") from None
        if "loginFailed" in answer:
            return False
        if answer != f"302 {self._base}/":
            raise Refusal("indexer_answer_invalid")
        return True

    def busy(self) -> bool:
        """Report a request of this command that an interruption left in the container."""
        processes = runtime.command(
            ["docker", "top", self._place.container, "-o", "pid,args"]
        )
        return any(" ".join(CURL) in line for line in processes.splitlines())


def _require_place(generation: str, storage: Path) -> Place:
    """Prove the session, its containers and its settings. Nothing is changed."""
    root, now = storage / "retrieval", time.time_ns() // 1_000_000
    config = load_native_configuration(generation)
    key = load_prowlarr_key(generation, now).value(now)
    ids = tracked.read_record(root)
    binding = config.inspection_binding
    if (config.installation_root, binding.client_id, config.network.gateway_id) != (
        root,
        ids.client,
        ids.gateway,
    ):
        raise Refusal("indexer_session_mismatch")
    unit = engine._units(generation)[0]
    if engine._state(engine._systemctl, unit)["ActiveState"] != "active":
        raise Refusal("indexer_engine_stopped")
    project = "label=com.docker.compose.project=" + STAGING_PROJECT
    if runtime.command(["docker", "ps", "--quiet", "--filter", project]) != "":
        raise Refusal("session_server_running")
    if held_film(root) is not None:
        raise Refusal("indexer_session_has_film")
    _require_network(ids, binding.namespace_id)
    tracked.verify_prowlarr_settings(root)
    return Place(ids.prowlarr, config.prowlarr_port, key)


def _require_network(ids: tracked.TrackedIds, namespace: str) -> None:
    """Prowlarr must run in the network of the gateway, and the gateway must publish nothing."""
    gateway = tracked._inspect(runtime.command, ids.gateway)
    prowlarr = tracked._inspect(runtime.command, ids.prowlarr)
    if any(tracked._state(item)["Running"] is not True for item in (gateway, prowlarr)):
        raise Refusal("indexer_container_stopped")
    host, network = gateway.get("HostConfig"), gateway.get("NetworkSettings")
    if not isinstance(host, dict) or not isinstance(network, dict):
        raise Refusal("container_inspection_invalid")
    ports = network.get("Ports") or {}
    if (
        host.get("PortBindings")
        or host.get("PublishAllPorts") is not False
        or any(ports.values())
    ):
        raise Refusal("indexer_port_published")
    joined = prowlarr.get("HostConfig")
    if (
        not isinstance(joined, dict)
        or joined.get("NetworkMode") != "container:" + ids.gateway
        or tracked._namespace(_PROC, prowlarr) != namespace
    ):
        raise Refusal("gateway_replaced_rebuild_required")


def _fields(row: Row) -> dict[object, Row]:
    return {field.get("name"): field for field in _rows(row.get("fields"))}


def _choice(field: Row, name: str) -> object:
    values = [
        option.get("value")
        for option in _rows(field.get("selectOptions"))
        if option.get("name") == name
    ]
    if len(values) != 1:
        raise Refusal("indexer_definition_changed")
    return values[0]


def _expected(fields: dict[object, Row]) -> dict[str, object]:
    """The recorded settings, in the numbers of this definition."""
    if not {"baseUrl", *SWITCHES, *CHOICES} <= set(fields):
        raise Refusal("indexer_definition_changed")
    chosen = {name: _choice(fields[name], value) for name, value in CHOICES.items()}
    return {"baseUrl": ADDRESS, **SWITCHES, **chosen}


def _is_archive(row: Row) -> bool:
    return (row.get("definitionName"), row.get("protocol"), row.get("privacy")) == (
        DEFINITION,
        "torrent",
        "public",
    )


def _require_ours(row: Row) -> Row:
    """Accept only Internet Archive with the recorded settings."""
    if _is_archive(row) and (row.get("enable"), row.get("redirect")) == (True, False):
        fields = _fields(row)
        wanted = _expected(fields)
        if all(fields[name].get("value") == value for name, value in wanted.items()):
            return row
    raise Refusal("indexer_other_source")


def _source(prowlarr: Prowlarr) -> Row | None:
    rows = _rows(prowlarr.read("/api/v1/indexer"))
    if len(rows) > 1:
        raise Refusal("indexer_other_source")
    return _require_ours(rows[0]) if rows else None


def _seconds(clock: Clock, limit: float, most: int) -> int:
    """Shorten a request so that it cannot outlast the wait that it belongs to."""
    return max(1, min(most, int(limit - clock.now())))


def _pause(clock: Clock, limit: float, seconds: float) -> None:
    """Pause between two requests, never past the limit."""
    clock.sleep(min(seconds, max(0.0, limit - clock.now())))


def _wait_ready(prowlarr: Prowlarr, clock: Clock) -> None:
    """The session start does not wait for Prowlarr, so this command does."""
    limit = clock.now() + READY_SECONDS
    while limit - clock.now() >= 1:
        seconds = _seconds(clock, limit, READY_REQUEST_SECONDS)
        if prowlarr.call("GET", "/ping", seconds=seconds)[0] == 200:
            return
        _pause(clock, limit, 2)
    raise Refusal("indexer_prowlarr_not_ready")


def _inspect(prowlarr: Prowlarr) -> Found:
    """Refuse whatever this command did not create. Nothing is changed."""
    host = prowlarr.read("/api/v1/config/host")
    if not isinstance(host, dict):
        raise Refusal("indexer_answer_invalid")
    if host.get("username") not in ("", None, USERNAME):
        raise Refusal("indexer_other_account")
    if any(_rows(prowlarr.read("/api/v1/" + name)) for name in _EMPTY):
        raise Refusal("indexer_other_application")
    return Found(host, _source(prowlarr))


def _wait_definition(prowlarr: Prowlarr, clock: Clock) -> Row:
    """Return Internet Archive ready to be created, once Prowlarr has downloaded its definition."""
    limit = clock.now() + DEFINITION_SECONDS
    found: list[Row] = []
    while not found:
        if limit - clock.now() < 1:
            raise Refusal("indexer_definition_missing")
        seconds = _seconds(clock, limit, REQUEST_SECONDS)
        status, text = prowlarr.call("GET", "/api/v1/indexer/schema", seconds=seconds)
        rows = _rows(_json(text)) if status == 200 else []
        found = [row for row in rows if row.get("definitionName") == DEFINITION]
        if not found:
            _pause(clock, limit, DEFINITION_INTERVAL)
    row = found[0]
    addresses = row.get("indexerUrls")
    if (
        len(found) != 1
        or not _is_archive(row)
        or not isinstance(addresses, list)
        or ADDRESS not in addresses
    ):
        raise Refusal("indexer_definition_changed")
    fields = _fields(row)
    for name, value in _expected(fields).items():
        fields[name]["value"] = value
    # Profile 1 is the standard one, which Prowlarr creates itself.
    row.update(enable=True, redirect=False, appProfileId=1, priority=25)
    return row


def _password(*, new: bool) -> str:
    """Ask without showing it. Without a terminal, getpass would show it, so refuse."""
    if not sys.stdin.isatty():
        raise Refusal("indexer_terminal_required")
    password = getpass.getpass(f"Prowlarr password for {USERNAME}: ")
    if not new:
        return password
    if len(password) < PASSWORD_MINIMUM or not password.isprintable():
        raise Refusal("indexer_password_too_weak")
    if getpass.getpass("Same password again: ") != password:
        raise Refusal("indexer_passwords_differ")
    return password


def _create_account(prowlarr: Prowlarr, host: Row, password: str) -> None:
    body = {
        **host,
        "username": USERNAME,
        "password": password,
        "passwordConfirmation": password,
    }
    status, _ = prowlarr.call("PUT", "/api/v1/config/host", body)
    if status != 202:
        raise Refusal(
            "indexer_account_refused" if status else "indexer_account_unconfirmed"
        )
    LOGGER.info("retrieval.indexer_account_created")


def _test(prowlarr: Prowlarr, source: Row) -> None:
    """Test the existing source. Without a clear success, the owner tries again later."""
    status, _ = prowlarr.call("POST", "/api/v1/indexer/test", source)
    if status == 400:
        raise Refusal("indexer_test_failed")
    if status != 200:
        raise Refusal("indexer_test_unconfirmed")


def _create(prowlarr: Prowlarr, wanted: Row) -> None:
    """Create the source. Prowlarr tests it first, and stores nothing when the test fails."""
    if prowlarr.call("POST", "/api/v1/indexer", wanted)[0] == 400:
        raise Refusal("indexer_test_failed")
    # Whatever else the answer says, only the stored source counts.
    if _source(prowlarr) is None:
        raise Refusal("indexer_creation_unconfirmed")
    LOGGER.info("retrieval.indexer_source_created")


def set_up(
    generation: str,
    storage: Path,
    clock: Clock = _CLOCK,
) -> int:
    """Return the number of the tested source. Run again after any refusal or interruption."""
    place = _require_place(generation, storage)
    prowlarr = Prowlarr(place)

    def look_again() -> Found:
        """Read everything again: the session, the requests, then Prowlarr."""
        if _require_place(generation, storage) != place:
            raise Refusal("indexer_setup_changed")
        if prowlarr.busy():
            raise Refusal("indexer_request_running")
        return _inspect(prowlarr)

    if prowlarr.busy():
        raise Refusal("indexer_request_running")
    _wait_ready(prowlarr, clock)
    found = _inspect(prowlarr)
    wanted = None if found.source else _wait_definition(prowlarr, clock)
    password = _password(new=not found.account)
    # The owner may take any time to answer.
    current = look_again()
    if (current.account, current.source) != (found.account, found.source):
        raise Refusal("indexer_setup_changed")
    if not found.account:
        _create_account(prowlarr, current.host, password)
    if not prowlarr.signs_in(password):
        raise Refusal("indexer_password_refused")
    if wanted is not None:
        _create(prowlarr, wanted)
    elif found.source is not None:
        _test(prowlarr, found.source)
    after = look_again()
    if after.source is None or not after.account:
        raise Refusal("indexer_setup_changed")
    return _number(after.source)


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--generation", required=True)
    parser.add_argument("--storage", required=True, type=Path)
    args = parser.parse_args(argv)
    # The owner's own Docker context must never choose another daemon.
    os.environ["DOCKER_HOST"] = "unix:///var/run/docker.sock"
    result: Row
    try:
        if os.geteuid() == 0:
            raise Refusal("non_root_operator_required")
        result = {"indexerId": set_up(args.generation, args.storage)}
    except (Refusal, lifetime.LifetimeRefusal) as error:
        result = {"refused": str(error)}
    except (
        AttributeError,
        EOFError,
        KeyError,
        OSError,
        RecursionError,
        TypeError,
        ValueError,
    ):
        result = {"refused": "indexer_command_failed"}
    except KeyboardInterrupt:
        result = {"refused": "indexer_interrupted"}
    print(json.dumps(result, sort_keys=True))
    return 1 if "refused" in result else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
