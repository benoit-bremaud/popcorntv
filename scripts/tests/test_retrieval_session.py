"""Close whole sessions with real files, locks and step processes, and a synthetic daemon."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import local_retrieval as runtime
import pytest
import retrieval_lifetime as lifetime
import retrieval_session as command
import retrieval_session_containers as containers
import retrieval_session_files as files
import retrieval_session_steps as steps
import retrieval_session_store as store
from retrieval_config import Refusal, write_private
from retrieval_dispatch import operator_database
from retrieval_relocation import RelocationDestination
from retrieval_session_config import staged_name
from retrieval_tracked import RECORD
from test_retrieval_session_containers import IDENTITY, IDS, Daemon
from test_retrieval_session_files import RATE, Installation


class Host:
    """One storage, one root tree and one daemon; systemd and mounts are doubles."""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.storage = base / "storage"
        self.storage.mkdir()
        self.item = Installation(self.storage)
        self.token = self.item.token
        self.tree = base / "host"
        self.ledger = self.tree / store._DIRECTORY
        self.operator = self.tree / "etc/popcorntv/retrieval-native"
        self.server = self.tree / "etc/popcorntv/retrieval-server.json"
        for path in (self.ledger, self.operator):
            path.mkdir(parents=True)
        for path in self.tree.rglob("*"):
            path.chmod(0o755)
        self.tree.chmod(0o755)
        self.ledger.chmod(0o700)
        (self.ledger / "session.lock").touch(mode=0o600)
        self.daemon = Daemon()
        self.staging = ""
        self.events: list[str] = []
        self.withdrawn = True
        self.fail = ""
        monkeypatch.setattr(lifetime, "_ROOT_UID", os.geteuid())
        monkeypatch.setattr(store, "_ROOT", self.tree)
        monkeypatch.setattr(command, "_ROOT", self.tree)
        monkeypatch.setattr(containers, "_docker", self.docker)
        monkeypatch.setattr(command, "withdraw_engine", self.withdraw)
        monkeypatch.setattr(command, "apply_installation_layout", self.layout)
        monkeypatch.setattr(command, "_step", self.step)

    def reach(self, event: str) -> None:
        self.events.append(event)
        if event == self.fail:
            self.fail = ""
            raise Refusal("synthetic_interruption")

    def docker(self, args: list[str]) -> str:
        if args[1:3] == ["ps", "--quiet"]:
            assert args[-1] == "label=com.docker.compose.project=popcorntv-pi-staging"
            return self.staging
        answer = self.daemon.run(args)
        if args[1] in ("stop", "rm"):
            self.reach(args[1])
        return answer

    def withdraw(self, generation: str) -> bool:
        assert generation == self.token
        self.reach("withdraw")
        return self.withdrawn

    def layout(self, storage: Path) -> None:
        assert storage == self.storage
        self.reach("layout")

    def step(
        self, name: str, request: dict[str, object], *, seconds: int = 60
    ) -> dict[str, object]:
        """The real step process, without the change of user."""
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(command.STEPS), name],
            input=json.dumps(request).encode(),
            stdout=subprocess.PIPE,
            timeout=min(30, seconds),
            check=False,
        )
        answer = command._step_answer(result.returncode, result.stdout)
        self.reach(name)
        return answer

    def issue(self, reached: str) -> None:
        with store.session_lock(self.token, closing=False) as session:
            session.issue(IDENTITY)
            files.prepare(self.item.root, RATE, lambda: True)
            if reached == "issued":
                return
            session.installing()
            if reached == "installing":
                return
            raw = self.item.record()
            if reached == "installed":
                session.installed(raw)

    def configure_server(self, value: object) -> None:
        self.server.unlink(missing_ok=True)
        text = value if isinstance(value, str) else json.dumps(value)
        self.server.write_text(text)
        self.server.chmod(0o440)

    def close(self, *confirmed: str, film: str | None = None) -> dict[str, object]:
        values = list(confirmed) if confirmed else None
        try:
            return command.close_session(
                self.token, self.storage, command._confirmed(values), film
            )
        except Refusal as error:
            return {"refused": str(error)}

    def film(self) -> str:
        """One film, recorded as the engine does."""
        generation = str(uuid4())
        folder = self.item.root / "transfer/downloads" / generation
        folder.mkdir(mode=0o700)
        write_private(folder / "payload", "video")
        destination = RelocationDestination(
            generation,
            folder.stat().st_dev,
            (folder / "payload").stat().st_ino,
            folder.stat().st_ino,
        )
        with operator_database(self.item.root) as db:
            db.execute(
                "INSERT INTO films VALUES ('attempt','binding',?,?)",
                (generation, destination.encode()),
            )
        return generation

    def closed(self) -> bool:
        return (self.ledger / f"{self.token}.closed").exists()

    def confirmation(self) -> list[str]:
        return [f"{role}={value}" for role, value in IDS.by_role().items()]


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Host:
    return Host(tmp_path, monkeypatch)


def test_a_complete_session_is_closed_and_the_next_one_may_start(host: Host) -> None:
    host.issue("installed")
    host.configure_server({"client": {"clientId": IDS.client}})
    raw = (host.item.root / RECORD).read_bytes()
    assert host.close() == {"generation": host.token, "closed": True}
    assert host.daemon.names == {}
    assert (host.item.folder / RECORD).read_bytes() == raw
    assert (host.item.folder / "dispatch").is_dir()
    assert not host.server.exists()
    assert (host.operator / f"{host.token}.server-closed.json").is_file()
    # Containers are only touched once the engine is withdrawn.
    assert host.events.index("withdraw") < host.events.index("stop")
    files.prepare(host.item.root, RATE, lambda: True)


def test_a_film_is_named_by_the_owner_before_anything_changes(host: Host) -> None:
    host.issue("installed")
    film = host.film()
    listed = {
        "refused": "session_film_confirmation_required",
        "film": {"generation": film, "bytes": 5},
    }
    assert host.close() == listed
    assert host.close(film=str(uuid4())) == listed
    assert set(host.events) == {"closable"}
    assert len(host.daemon.names) == 3
    closed = host.close(film=film)
    assert closed.pop("availableBytes") != 0
    assert closed == {"generation": host.token, "closed": True}
    # The storage is still read-only until the installation layout is back.
    order = [host.events.index(name) for name in ("rm", "layout", "remove_film")]
    assert order == sorted(order)
    assert not list((host.item.root / "transfer/downloads").iterdir())
    files.prepare(host.item.root, RATE, lambda: True)


@pytest.mark.parametrize(
    "event", ["withdraw", "stop", "rm", "layout", "remove_film", "archive"]
)
def test_an_interrupted_film_removal_is_finished_by_the_same_command(
    host: Host, event: str
) -> None:
    host.issue("installed")
    film = host.film()
    host.fail = event
    assert host.close(film=film) == {"refused": "synthetic_interruption"}
    assert not host.closed()
    assert host.close(film=film)["closed"] is True
    assert (host.item.folder / "film.json").is_file()


def test_the_next_session_names_the_closed_containers(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.issue("installed")
    host.close()
    # An earlier installation counts. A session without a container adds nothing.
    for installation, removed in (("b" * 16, "9" * 64), (IDENTITY, "")):
        token = uuid4().hex
        kinds = ["issued-" + installation, "closed"]
        if removed:
            kinds += ["installing", "removed-" + removed]
        for kind in kinds:
            write_private(host.ledger / f"{token}.{kind}", "")
    with store.session_lock(uuid4().hex, closing=False) as session:
        named = {*IDS.by_role().values(), "9" * 64}
        assert set(session.closed_containers()) == named
        monkeypatch.setattr(store, "CLOSED_LIMIT", 2)
        assert len(session.closed_containers()) == 2
    with pytest.raises(Refusal, match="^session_transition_invalid$"):
        session.closed_containers()


def test_the_latest_closed_session_is_named_first(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    for age, identifier in ((300, "7"), (100, "8"), (200, "9")):
        token = uuid4().hex
        for kind in (
            "issued-" + IDENTITY,
            "installing",
            "removed-" + identifier * 64,
            "closed",
        ):
            write_private(host.ledger / f"{token}.{kind}", "")
        closed_at = time.time() - age
        os.utime(host.ledger / f"{token}.closed", (closed_at, closed_at))
    monkeypatch.setattr(store, "CLOSED_LIMIT", 2)
    with store.session_lock(uuid4().hex, closing=False) as session:
        assert session.closed_containers() == ["8" * 64, "9" * 64]


INTERRUPTIONS = ("closable", "withdraw", "stop", "rm", "layout", "archive")


@pytest.mark.parametrize("event", INTERRUPTIONS)
def test_an_interrupted_close_is_finished_by_the_same_command(
    host: Host, event: str
) -> None:
    host.issue("installed")
    host.configure_server({"client": {"clientId": IDS.client}})
    host.fail = event
    assert host.close() == {"refused": "synthetic_interruption"}
    assert not host.closed()
    assert host.close() == {"generation": host.token, "closed": True}
    assert host.daemon.names == {}
    assert not host.server.exists()


@pytest.mark.parametrize("event", ["", "withdraw", "layout", "archive"])
@pytest.mark.parametrize("reached", ["issued", "installing"])
def test_a_session_without_container_closes_as_empty(
    host: Host, reached: str, event: str
) -> None:
    host.issue(reached)
    host.daemon.names.clear()
    host.fail = event
    if event:
        assert host.close() == {"refused": "synthetic_interruption"}
    assert host.close() == {"generation": host.token, "closed": True}
    assert (host.item.folder / "dispatch").is_dir()


def test_leftover_containers_are_listed_then_confirmed_exactly(host: Host) -> None:
    host.issue("installing")
    listed = host.close()
    assert listed == {
        "refused": "session_confirmation_required",
        "containers": IDS.by_role(),
    }
    assert host.close() == listed
    wrong = host.close(*host.confirmation()[:2])
    assert wrong["refused"] == "session_confirmation_mismatch"
    assert len(host.daemon.names) == 3


@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("event", ["withdraw", "stop", "rm", "layout", "archive"])
def test_a_confirmed_close_is_finished_by_the_plain_command(
    host: Host, event: str, again: bool
) -> None:
    host.issue("installing")
    host.fail = event
    assert host.close(*host.confirmation()) == {"refused": "synthetic_interruption"}
    assert host.close(*(host.confirmation() if again else ()))["closed"] is True
    assert (host.item.folder / files.PARTIAL).is_file()
    assert host.daemon.names == {}


@pytest.mark.parametrize("missing", [("prowlarr",), ("gluetun", "client", "prowlarr")])
def test_pruned_containers_are_listed_then_confirmed(
    host: Host, missing: tuple[str, ...]
) -> None:
    host.issue("installed")
    host.daemon.active.clear()
    for role in missing:
        del host.daemon.names[runtime.PROJECT_PREFIX + IDENTITY + "-" + role]
    listed = {"refused": "session_container_missing", "containers": IDS.by_role()}
    for _attempt in range(2):
        assert host.close() == listed
    assert not (host.item.root / files.ARCHIVE).exists()
    assert host.close(*host.confirmation())["closed"] is True
    with store.session_lock(uuid4().hex, closing=False):
        pass


def test_a_record_without_its_marker_is_listed_then_confirmed(host: Host) -> None:
    host.issue("recorded")
    assert host.close() == {
        "refused": "session_confirmation_mismatch",
        "containers": IDS.by_role(),
    }
    assert host.close(*host.confirmation())["closed"] is True


@pytest.mark.parametrize("folder", ["transfer/downloads", "downloads"])
def test_a_session_with_a_film_is_refused_before_any_change(
    host: Host, folder: str
) -> None:
    host.issue("installed")
    (host.item.root / folder / "film").touch()
    assert host.close() == {"refused": "session_holds_files"}
    assert host.events == []
    assert len(host.daemon.names) == 3


@pytest.mark.parametrize("reached", ["issued", "installed"])
def test_a_running_server_refuses_the_close(host: Host, reached: str) -> None:
    host.issue(reached)
    host.staging = "abc"
    assert host.close() == {"refused": "session_server_running"}
    assert "withdraw" not in host.events


@pytest.mark.parametrize("reached", ["issued", "installed"])
def test_an_unconfirmed_engine_keeps_every_container_and_file(
    host: Host, reached: str
) -> None:
    host.issue(reached)
    if reached == "issued":
        host.daemon.names.clear()
    host.withdrawn = False
    assert host.close() == {"refused": "session_engine_unconfirmed"}
    assert "stop" not in host.events
    assert not (host.item.root / files.ARCHIVE).exists()


def test_a_lost_record_moves_nothing(host: Host) -> None:
    host.issue("installed")
    host.daemon.names.clear()
    (host.item.root / RECORD).unlink()
    assert host.close() == {"refused": "session_empty_unconfirmed"}
    assert "withdraw" not in host.events
    assert (host.item.root / "dispatch").is_dir()


def test_a_record_that_appears_during_the_close_needs_a_confirmation(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.issue("installing")
    genuine = host.step

    def late(name: str, request: dict[str, object]) -> dict[str, object]:
        answer = genuine(name, request)
        if not (host.item.root / RECORD).exists():
            host.item.record()
        return answer

    monkeypatch.setattr(command, "_step", late)
    # It is read under the lock, so the owner must confirm its ids.
    assert host.close()["refused"] == "session_confirmation_mismatch"
    assert "withdraw" not in host.events


def test_another_installation_is_refused(host: Host) -> None:
    host.issue("installed")
    manifest = host.item.root / runtime.MANIFEST_FILE
    manifest.write_text(manifest.read_text().replace("a" * 16, "c" * 16))
    assert host.close() == {"refused": "session_installation_mismatch"}


@pytest.mark.parametrize(
    "content", ['{"client": {"clientId": "other"}}', '{"client": 1}', "[]"]
)
def test_another_server_file_is_left_in_place(host: Host, content: str) -> None:
    host.issue("installed")
    host.configure_server(content)
    assert host.close()["closed"] is True
    assert host.server.read_text() == content


@pytest.mark.parametrize("size", [8193, 64 * 1024])
def test_every_server_file_that_start_accepts_can_be_closed(
    host: Host, size: int
) -> None:
    host.issue("installed")
    value = {"client": {"clientId": IDS.client}, "trackers": ["é"]}
    text = json.dumps(value, ensure_ascii=False)
    host.configure_server(text + " " * (size - len(text.encode())))
    assert host.server.stat().st_size == size
    assert host.close()["closed"] is True
    assert not host.server.exists()


def test_the_draft_of_an_interrupted_publication_is_moved_too(host: Host) -> None:
    host.issue("installed")
    host.configure_server({"client": {"clientId": IDS.client}})
    draft = host.server.with_name(staged_name(host.server.name, host.token))
    host.server.rename(draft)
    assert host.close()["closed"] is True
    assert not draft.exists()
    assert (host.operator / f"{host.token}.server-draft.json").is_file()


def test_an_oversized_server_file_blocks_the_end(host: Host) -> None:
    host.issue("installed")
    text = json.dumps({"client": {"clientId": IDS.client}})
    host.configure_server(text + " " * (64 * 1024))
    assert host.close() == {"refused": "session_server_file_unconfirmed"}
    assert host.server.exists()


def test_an_unclear_server_file_blocks_the_end(host: Host) -> None:
    host.issue("installed")
    host.configure_server("{")
    assert host.close() == {"refused": "session_server_file_unconfirmed"}
    host.configure_server({"client": {"clientId": IDS.client}})
    conflict = host.operator / f"{host.token}.server-closed.json"
    conflict.touch()
    assert host.close() == {"refused": "session_server_file_conflict"}
    assert host.server.exists()
    assert not host.closed()
    conflict.unlink()
    assert host.close()["closed"] is True


@pytest.mark.parametrize(
    ("code", "raw", "reason"),
    [
        (1, b'{"refused": "session_holds_files"}', "session_holds_files"),
        (1, b'{"refused": "Bad text /path"}', "session_step_unconfirmed"),
        (0, b'{"refused": "session_holds_files"}', "session_holds_files"),
        (1, b'{"record": null}', "session_step_unconfirmed"),
        (0, b"", "session_step_unconfirmed"),
        (0, b"[]", "session_step_unconfirmed"),
        (0, b" " * (64 * 1024 + 1), "session_step_unconfirmed"),
    ],
)
def test_only_a_clean_step_answer_is_accepted(
    code: int, raw: bytes, reason: str
) -> None:
    with pytest.raises(Refusal, match=f"^{reason}$"):
        command._step_answer(code, raw)


@pytest.mark.parametrize("answer", [{}, {"record": 1}, {"record": "é"}])
def test_an_answer_without_a_record_is_never_an_absence(
    answer: dict[str, object],
) -> None:
    with pytest.raises(Refusal, match="^session_step_unconfirmed$"):
        command._record(answer)


def test_an_answer_without_identity_is_refused(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(command, "_step", lambda *_: {"record": None})
    assert host.close() == {"refused": "session_step_unconfirmed"}


def test_steps_run_as_the_operator_with_a_fixed_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[list[str], dict[str, object]]] = []
    genuine = subprocess.Popen

    def start(args: list[str], **options: object) -> subprocess.Popen[bytes]:
        calls.append((args, options))
        program = "import sys; sys.stdin.read(); print('{\"record\": null}')"
        return genuine(
            [sys.executable, "-c", program],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )

    monkeypatch.setattr(command, "docker_group", lambda: 123)
    monkeypatch.setattr(subprocess, "Popen", start)
    assert command._step("closable", {"a": "b"}) == {"record": None}
    args, options = calls[0]
    assert args == ["/usr/bin/python3", "-I", "-B", str(command.STEPS), "closable"]
    assert (options["user"], options["group"]) == (1000, 1000)
    assert options["extra_groups"] == [123]
    assert options["start_new_session"] is True
    env = options["env"]
    assert isinstance(env, dict)
    assert env["DOCKER_HOST"] == "unix:///var/run/docker.sock"

    def missing(*_args: object, **_options: object) -> None:
        raise OSError("private diagnostic")

    monkeypatch.setattr(subprocess, "Popen", missing)
    with pytest.raises(Refusal, match="^session_step_unconfirmed$"):
        command._step("closable", {})


def test_a_late_step_may_stop_its_containers_before_it_ends(tmp_path: Path) -> None:
    ready, ending, sent, stopped = marks = [
        tmp_path / name for name in ("ready", "ending", "sent", "stopped")
    ]
    program = """
import sys, time
from pathlib import Path
ready, ending, sent, stopped = map(Path, sys.argv[1:])
try:
    ready.touch()
    time.sleep(60)
finally:
    ending.touch()
    end = time.monotonic() + 10
    while not sent.exists() and time.monotonic() < end:
        time.sleep(0.01)
    stopped.touch()
"""

    def interrupted(_number: int, _frame: object) -> None:
        raise AssertionError("the cleanup was cut short")

    def interrupt() -> None:
        while not ending.exists():
            time.sleep(0.01)
        os.kill(os.getpid(), signal.SIGTERM)
        sent.touch()

    signal.signal(signal.SIGTERM, interrupted)
    owner = threading.Thread(target=interrupt, daemon=True)
    owner.start()
    with subprocess.Popen(
        [sys.executable, "-c", program, *map(str, marks)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as process:
        while not ready.exists():
            time.sleep(0.01)
        with pytest.raises(subprocess.TimeoutExpired):
            command._exchange(process, b"", 0)
    owner.join(5)
    assert not owner.is_alive()
    assert stopped.exists()
    assert signal.getsignal(signal.SIGTERM) is interrupted


STEP = """
import sys, time
from pathlib import Path
base = Path(sys.argv[0]).parent
sys.stdin.read()
try:
    (base / "ready").touch()
    time.sleep(1.5)
finally:
    (base / "ending").touch()
    time.sleep(0.3)
    (base / "ended").touch()
"""
HOLDER = """
import os, signal, subprocess, sys
from pathlib import Path
import retrieval_lifetime as lifetime
import retrieval_session as command
import retrieval_session_store as store
base = Path(sys.argv[1])
lifetime._ROOT_UID = os.getuid()
store._ROOT = base
command.STEPS = base / "step.py"
command.docker_group = lambda: 0
genuine = subprocess.Popen
def start(args, **options):
    for name in ("user", "group", "extra_groups"):
        del options[name]
    return genuine(args, **options)
subprocess.Popen = start
def hold(*_arguments):
    with store.session_lock(sys.argv[2], closing=False):
        return command._step("install", {}, seconds=30)
command.start_session = hold
arguments = ["start", "--generation", sys.argv[2], "--storage", "/x"]
sys.exit(command.main([*arguments, "--media-root", "none"]))
"""


@pytest.fixture(autouse=True)
def handlers() -> Iterator[None]:
    """`main` replaces the handlers of its own process, here the test runner."""
    previous = {number: signal.getsignal(number) for number in command._ENDINGS}
    yield
    for number, handler in previous.items():
        signal.signal(number, handler)


def test_nohup_still_protects_a_command(capsys: Capture) -> None:
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    assert _main(["close"], capsys)[0] == 1
    assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
    assert signal.getsignal(signal.SIGTERM) is command._hang_up


@pytest.mark.parametrize(
    "number", [signal.SIGINT, signal.SIGHUP, signal.SIGTERM, signal.SIGKILL]
)
def test_no_other_command_runs_before_the_step_of_a_lost_one_ends(
    host: Host, number: signal.Signals
) -> None:
    base = store._ROOT
    (base / "step.py").write_text(STEP)
    argv = [sys.executable, "-c", HOLDER, str(base), uuid4().hex]
    env = {**os.environ, "PYTHONPATH": str(command.STEPS.parent)}
    with subprocess.Popen(
        argv, env=env, stdout=subprocess.PIPE, start_new_session=True
    ) as holder:
        while not (base / "ready").exists():
            assert holder.poll() is None
            time.sleep(0.01)
        os.killpg(holder.pid, number)
        # A second signal during the cleanup: another Ctrl-C, or a hangup passed twice.
        while number is not signal.SIGKILL and not (base / "ending").exists():
            time.sleep(0.01)
        os.killpg(holder.pid, number)
        while True:
            try:
                with store.session_lock(uuid4().hex, closing=False):
                    assert (base / "ended").exists()
                break
            except Refusal as error:
                assert str(error) == "session_busy"
                time.sleep(0.01)
        answer = holder.communicate(timeout=10)[0]
    expected = b"" if number is signal.SIGKILL else b"session_interrupted"
    assert expected in answer
    assert bool(answer) is bool(expected)


@pytest.mark.parametrize(
    ("error", "reason"),
    [(OSError, "session_command_failed"), (KeyboardInterrupt, "session_interrupted")],
)
def test_a_broken_close_still_prints_one_line(
    host: Host,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Capture,
    error: type[BaseException],
    reason: str,
) -> None:
    def fail(*_args: object) -> None:
        raise error

    monkeypatch.setattr(command, "_step", fail)
    argv = ["close", "--generation", host.token, "--storage", str(host.storage)]
    assert _main(argv, capsys) == (1, {"refused": reason})


Capture = pytest.CaptureFixture[str]


def _main(argv: list[str], capsys: Capture) -> tuple[int, dict[str, object]]:
    code = command.main(argv)
    answer = json.loads(capsys.readouterr().out)
    assert isinstance(answer, dict)
    return code, answer


def test_the_command_line_deletes_the_named_film(host: Host, capsys: Capture) -> None:
    host.issue("installed")
    film = host.film()
    argv = ["close", "--generation", host.token, "--storage", str(host.storage)]
    code, answer = _main(argv, capsys)
    assert (code, answer["film"]) == (1, {"generation": film, "bytes": 5})
    code, answer = _main([*argv, "--delete-film", film], capsys)
    assert (code, answer["closed"]) == (0, True)
    assert not list((host.item.root / "transfer/downloads").iterdir())


def test_a_film_that_the_owner_moved_away_no_longer_blocks_the_close(
    host: Host,
) -> None:
    host.issue("installed")
    film = host.film()
    with operator_database(host.item.root) as db:
        db.execute("DELETE FROM films")
    for _attempt in range(2):
        assert host.close(film=film) == {"refused": "session_film_unknown"}
    folder = host.item.root / "transfer/downloads" / film
    folder.rename(host.tree / "elsewhere")
    assert host.close(film=film)["closed"] is True


def test_the_command_line_closes_a_session(host: Host, capsys: Capture) -> None:
    host.issue("installing")
    argv = ["close", "--generation", host.token, "--storage", str(host.storage)]
    code, answer = _main(argv, capsys)
    assert (code, answer["containers"]) == (1, IDS.by_role())
    for value in host.confirmation():
        argv += ["--confirm-container", value]
    assert _main(argv, capsys) == (0, {"generation": host.token, "closed": True})


@pytest.mark.parametrize(
    "extra", [["--confirm-container", "client"], ["--confirm-container", "a=1"] * 2]
)
def test_unclear_arguments_are_refused(
    host: Host, capsys: Capture, extra: list[str]
) -> None:
    base = ["close", "--storage", str(host.storage), "--generation"]
    refused = {"refused": "session_arguments_invalid"}
    assert _main([*base, host.token, *extra], capsys) == (1, refused)
    assert _main([*base, "../x"], capsys) == (1, refused)
    start = ["start", *base[1:], host.token, "--media-root", "/m", "--delete-film", "x"]
    assert _main(start, capsys) == (1, refused)
    assert host.events == []


Send = Callable[[str, object], tuple[int, dict[str, object]]]


@pytest.fixture
def send(monkeypatch: pytest.MonkeyPatch, capsys: Capture) -> Send:
    def _send(name: str, request: object) -> tuple[int, dict[str, object]]:
        raw = request if isinstance(request, bytes) else json.dumps(request).encode()
        stream = SimpleNamespace(buffer=SimpleNamespace(read=lambda limit: raw[:limit]))
        monkeypatch.setattr(sys, "stdin", stream)
        code = steps.main([name])
        answer = json.loads(capsys.readouterr().out)
        assert isinstance(answer, dict)
        return code, answer

    return _send


def test_the_steps_read_and_archive_one_storage(tmp_path: Path, send: Send) -> None:
    item = Installation(tmp_path)
    files.prepare(item.root, RATE, lambda: True)
    base = {"storage": str(tmp_path), "generation": item.token}
    assert send("closable", base) == (
        0,
        {"identity": IDENTITY, "record": None, "film": None},
    )
    raw = item.record().decode()
    assert send("closable", base) == (
        0,
        {"identity": IDENTITY, "record": raw, "film": None},
    )
    request = {**base, "record": raw, "partial": False}
    assert send("archive", request) == (0, {"record": raw})
    assert send("archive", request) == (0, {"record": raw})


def test_the_steps_archive_an_empty_session(tmp_path: Path, send: Send) -> None:
    item = Installation(tmp_path)
    request = {
        "storage": str(tmp_path),
        "generation": item.token,
        "record": None,
        "partial": False,
    }
    assert send("archive", request) == (0, {"record": None})


@pytest.mark.parametrize(
    ("name", "request_body", "reason"),
    [
        ("unknown", {}, "session_step_invalid"),
        ("closable", [], "session_step_invalid"),
        ("closable", b" " * (64 * 1024 + 1), "session_step_invalid"),
        ("closable", b"{", "session_step_failed"),
        ("closable", {}, "session_step_failed"),
        ("closable", {"storage": 1, "generation": "a"}, "session_step_failed"),
        ("closable", {"storage": "/nonexistent"}, "session_step_failed"),
        ("archive", {"record": 1, "partial": False}, "session_step_failed"),
        ("archive", {"record": None, "partial": None}, "session_step_failed"),
    ],
)
def test_an_unclear_step_request_is_refused(
    send: Send, name: str, request_body: object, reason: str
) -> None:
    assert send(name, request_body) == (1, {"refused": reason})


def test_an_invalid_generation_never_becomes_a_path(tmp_path: Path, send: Send) -> None:
    Installation(tmp_path)
    code, answer = send("closable", {"storage": str(tmp_path), "generation": "../x"})
    assert code == 1
    assert answer == {"refused": "lifetime_generation_invalid"}


def test_a_running_project_is_asked_by_its_exact_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = iter(["", "abc"])
    monkeypatch.setattr(containers, "_docker", lambda _args: next(answers))
    assert containers.project_running("popcorntv-pi-staging") is False
    assert containers.project_running("popcorntv-pi-staging") is True
