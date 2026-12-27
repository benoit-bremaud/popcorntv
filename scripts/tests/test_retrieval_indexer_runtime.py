"""Set up the real Prowlarr image, offline and disposable (#636).

Real: Prowlarr, its database, its login and every `docker` call. Synthetic: systemd, the engine
configuration, the gateway (a container that sleeps) and the source, which answers from the same
container. No container has a network.
"""

from __future__ import annotations

import getpass
import json
import secrets
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import local_retrieval as runtime
import pytest
import retrieval_indexer as indexer
import retrieval_session_engine as engine
import retrieval_tracked as tracked
from retrieval_config import Refusal
from test_retrieval_indexer import PASSWORD, shows_a_secret
from test_retrieval_tracked import PROWLARR_XML, write_prowlarr_settings

IMAGE = "popcorntv-retrieval-prowlarr:3.3.0.5894-libxml2r5"
GENERATION = "12345678123442348234123456789abc"
ADDRESS = "http://127.0.0.1:8099/"
DEFINITION = f"""\
---
id: internetarchive
name: Internet Archive
description: "Synthetic definition for an offline test"
language: en-US
type: public
encoding: UTF-8
links:
  - {ADDRESS}
caps:
  categorymappings:
    - {{id: movies, cat: Movies, desc: movies}}
  modes:
    search: [q]
    movie-search: [q]
settings:
  - {{name: titleOnly, type: checkbox, label: Title only, default: true}}
  - {{name: noMagnet, type: checkbox, label: No magnets, default: false}}
  - name: sort
    type: select
    label: Sort
    default: publicdate
    options: {{publicdate: created, downloads: downloads, item_size: size}}
  - name: type
    type: select
    label: Order
    default: "-"
    options: {{"-": desc, "_": asc}}
search:
  paths: [{{path: list.json, response: {{type: json}}}}]
  inputs: {{sort: "{{{{ .Config.type }}}}{{{{ .Config.sort }}}}"}}
  rows: {{selector: response.docs}}
  fields:
    category: {{selector: mediatype}}
    title: {{selector: title}}
    details: {{text: "details/{{{{ .Result.title }}}}"}}
    download: {{text: "download/{{{{ .Result.title }}}}.torrent"}}
    size: {{selector: item_size}}
    date: {{selector: publicdate}}
    seeders: {{text: 1}}
    leechers: {{text: 1}}
    downloadvolumefactor: {{text: 0}}
    uploadvolumefactor: {{text: 1}}
"""
FOUND = {
    "title": "Test Movie 1968",
    "mediatype": "movies",
    "item_size": 598512838,
    "publicdate": "2021-10-25T16:44:43Z",
}


def docker(*args: str, check: bool = True) -> str:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, check=check, timeout=45
    ).stdout.strip()


class Session:
    """One started Prowlarr, on the network of a gateway that has none."""

    def __init__(self, base: Path) -> None:
        self.storage, self.root = base, base / "retrieval"
        self.root.mkdir(mode=0o700)
        for name in ("transfer", "transfer/downloads", "downloads"):
            (self.root / name).mkdir(mode=0o700)
        self.key = secrets.token_hex(16)
        settings = PROWLARR_XML.replace(
            "<Config>",
            f"<Config><ApiKey>{self.key}</ApiKey>"
            "<AnalyticsEnabled>False</AnalyticsEnabled>",
        )
        self.config = write_prowlarr_settings(self.root, settings).parent
        custom = self.config / "Definitions/Custom"
        custom.mkdir(parents=True)
        (custom / "internetarchive.yml").write_text(DEFINITION)
        self.typed: list[str] = []
        self.names: list[str] = []

    def start(self) -> None:
        name = "pctv-indexer-" + uuid.uuid4().hex
        self.names.append(name)
        # A killed test leaves nothing behind: this container ends alone.
        gateway = docker(
            *("run", "--detach", "--rm", "--pull", "never", "--name", name),
            *("--network", "none", "--entrypoint", "sleep", IMAGE, "300"),
        )
        creator = tracked.ProwlarrCreator(self.root, uuid.uuid4().hex[:16])
        image = docker("image", "inspect", "--format", "{{.Id}}", IMAGE)
        self.prowlarr = docker(*creator.arguments(gateway, image)[1:])
        self.names.append(self.prowlarr)
        docker("start", self.prowlarr)
        self.gateway = gateway
        client = "b" * 64
        tracked.write_record(
            self.root, tracked.TrackedIds(gateway, client, self.prowlarr)
        )
        pid = docker("inspect", "--format", "{{.State.Pid}}", gateway)
        self.namespace = str(Path(f"/proc/{pid}/ns/net").readlink())

    def serve(self) -> None:
        """Answer every search of the source with one film."""
        body = json.dumps({"response": {"docs": [FOUND]}})
        (self.config / "answer").write_text(
            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n{body}"
        )
        loop = "while true; do nc -N -l 127.0.0.1 8099 < /config/answer; done"
        docker("exec", "--detach", self.prowlarr, "sh", "-c", loop)

    def set_up(self, *typed: str) -> int:
        self.typed = list(typed)
        number: int = indexer.set_up(GENERATION, self.storage)
        return number


@pytest.fixture
def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    item = Session(tmp_path)
    try:
        item.start()
        config = SimpleNamespace(
            installation_root=item.root,
            inspection_binding=SimpleNamespace(
                client_id="b" * 64, namespace_id=item.namespace
            ),
            network=SimpleNamespace(gateway_id=item.gateway),
            prowlarr_port=9696,
        )
        unit = "Id={}\nLoadState=loaded\nActiveState=active\nJob=\nMainPID=9\n"
        monkeypatch.setattr(indexer, "ADDRESS", ADDRESS)
        monkeypatch.setattr(indexer, "load_native_configuration", lambda _name: config)
        monkeypatch.setattr(
            indexer,
            "load_prowlarr_key",
            lambda _name, _now: SimpleNamespace(value=lambda _now: item.key),
        )
        monkeypatch.setattr(engine, "_systemctl", lambda args: unit.format(args[-1]))
        monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
        monkeypatch.setattr(getpass, "getpass", lambda _prompt: item.typed.pop(0))
        yield item
    finally:
        for name in reversed(item.names):
            docker("rm", "--force", name, check=False)


def test_the_real_prowlarr_gets_its_account_and_one_tested_source(
    session: Session,
) -> None:
    # The source does not answer: the account is kept and no source is stored.
    with pytest.raises(Refusal, match=r"^indexer_test_failed$"):
        session.set_up(PASSWORD, PASSWORD)
    session.serve()
    number = session.set_up(PASSWORD)
    assert number >= 1
    assert session.set_up(PASSWORD) == number
    with pytest.raises(Refusal, match=r"^indexer_password_refused$"):
        session.set_up("another password")
    # The next session still accepts the settings that Prowlarr has completed.
    tracked.verify_prowlarr_settings(session.root)
    logs = docker("logs", session.prowlarr) + "".join(
        path.read_text(errors="replace") for path in session.config.glob("logs/*.txt")
    )
    assert logs
    assert session.key not in logs
    assert not shows_a_secret(logs)


def test_a_request_left_by_ctrl_c_is_seen_and_the_health_check_is_not(
    session: Session,
) -> None:
    place = indexer.Place(session.prowlarr, 9696, session.key)
    prowlarr = indexer.Prowlarr(place)
    # Two listeners that never answer: one for a health check, one for a request of the command.
    for port in ("8097", "8098"):
        silent = f"sleep 60 | nc -l 127.0.0.1 {port}"
        docker("exec", "--detach", session.prowlarr, "sh", "-c", silent)
    time.sleep(1)
    health = ("curl", "--fail", "--silent", "--max-time", "30", "127.0.0.1:8097")
    docker("exec", "--detach", session.prowlarr, *health)
    time.sleep(1)
    assert " ".join(health) in docker("top", session.prowlarr, "-o", "pid,args")
    assert not prowlarr.busy()
    left = subprocess.Popen(
        [
            "docker",
            "exec",
            "-i",
            session.prowlarr,
            *indexer.CURL,
            "--max-time",
            "60",
            "127.0.0.1:8098",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
    )
    time.sleep(2)
    left.kill()
    left.communicate()
    assert prowlarr.busy()
    with pytest.raises(Refusal, match=r"^indexer_request_running$"):
        session.set_up(PASSWORD, PASSWORD)


def test_a_wrong_key_is_named_and_changes_nothing(session: Session) -> None:
    session.key = "0" * 32
    with pytest.raises(Refusal, match=r"^indexer_key_refused$"):
        session.set_up(PASSWORD, PASSWORD)
    assert session.typed == [PASSWORD, PASSWORD]
    assert runtime.command(["docker", "ps", "--quiet", "--no-trunc"]).count(
        session.prowlarr
    )
