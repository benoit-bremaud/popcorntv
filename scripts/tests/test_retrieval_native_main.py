"""Exercise the native entrypoint: argv, the Prowlarr key file and the two-socket lifecycle."""

from __future__ import annotations

import hmac
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import uuid
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar, Never

import pytest
import retrieval_lifetime as lifetime
import retrieval_native_config as loader
import retrieval_native_main as entry
from native_service_fixture import composed, configuration
from retrieval_config import Refusal
from retrieval_native_service import (
    EnforcementParts,
    NativeRuntimeConfiguration,
    run_native_service,
)
from retrieval_native_socket import REQUEST_DOMAIN, NativeControlService
from retrieval_network import RegistrationNetworkObservation
from retrieval_search import ProwlarrKey
from test_retrieval_authority import AuthorityFixture

GENERATION = "12345678123442348234123456789abc"
API_KEY = "X" * 32  # Synthetic, never a real Prowlarr key.
NOW = 1_800_000_000_000
DAY = 86_400_000


# --- argv -------------------------------------------------------------------------------


def _forbidden(*_args: object, **_kwargs: object) -> Never:
    raise AssertionError("must not be reached")


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--generation"],
        ["--generation", "XYZ"],
        ["--generation", GENERATION.upper()],
        ["--generation", str(uuid.UUID(GENERATION))],
        ["--generation=" + GENERATION],
        ["--gen", GENERATION],
        ["--generation", GENERATION, "--generation", GENERATION],
        ["--generation", GENERATION, "extra"],
        ["--generation", "--generation"],
        ["-h"],
        ["--help"],
        [GENERATION],
    ],
)
def test_refuses_any_other_invocation(argv: list[str]) -> None:
    assert entry.main(argv, load_configuration=_forbidden) == 2


def test_isolated_mode_is_required() -> None:
    assert entry._entry(["--generation", GENERATION], 0) == 2


@pytest.mark.parametrize(
    ("flags", "argv", "message"),
    [
        (["-I"], ["--generation", "bad"], "retrieval.native_arguments_refused"),
        ([], ["--generation", GENERATION], "retrieval.native_isolation_required"),
    ],
)
def test_script_imports_its_package_under_isolated_mode(
    flags: list[str], argv: list[str], message: str, tmp_path: Path
) -> None:
    """`-I` drops the script directory; the entrypoint must still import its siblings."""
    script = Path(entry.__file__).absolute()
    result = subprocess.run(
        [sys.executable, *flags, str(script), *argv],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 2
    assert result.stderr.strip().splitlines()[-1] == message


def test_clock_is_epoch_milliseconds() -> None:
    assert NOW - 10 * 365 * DAY < entry._now() < NOW + 10 * 365 * DAY


# --- Prowlarr key file ------------------------------------------------------------------


def _key_document(**override: object) -> dict[str, object]:
    value: dict[str, object] = {
        "expiresAtMs": NOW + 30 * DAY,
        "key": API_KEY,
        "name": "prowlarr-acquisition",
    }
    value.update(override)
    return value


def _canonical(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


@pytest.fixture
def key_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    host = tmp_path / "host"
    directory = host / "etc/popcorntv/retrieval-native"
    directory.mkdir(parents=True)
    for folder in (host, host / "etc", directory.parent, directory):
        folder.chmod(0o755)
    monkeypatch.setattr(loader, "_ROOT", host)
    monkeypatch.setattr(lifetime, "_ROOT_UID", os.getuid())
    monkeypatch.setattr(loader, "_GROUP", os.getgid())
    path = directory / (GENERATION + ".prowlarr.json")
    _write(path, _canonical(_key_document()))
    return path


def _write(path: Path, raw: bytes) -> None:
    if path.exists():
        path.chmod(0o600)
    path.write_bytes(raw)
    path.chmod(0o440)


def test_loads_the_canonical_key_file(key_file: Path) -> None:
    key = entry.load_prowlarr_key(GENERATION, NOW)
    assert key.name == "prowlarr-acquisition"
    assert key.value(NOW) == API_KEY
    assert API_KEY not in repr(key)


@pytest.mark.parametrize(
    "case",
    [
        "mode",
        "owner",
        "group",
        "oversize",
        "absent",
        "expired",
        "far-expiry",
        "not-canonical",
        "not-object",
        "missing-field",
        "extra-field",
        "boolean-expiry",
        "short-key",
        "key-type",
        "name",
        "generation",
        "clock",
    ],
)
def test_refuses_an_unqualified_key_file(
    key_file: Path, case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    generation, now = GENERATION, NOW
    documents: dict[str, object] = {
        "expired": _key_document(expiresAtMs=NOW),
        "far-expiry": _key_document(expiresAtMs=NOW + 90 * DAY + 1),
        "missing-field": {"expiresAtMs": NOW + DAY, "key": API_KEY},
        "extra-field": _key_document(rotatedAtMs=NOW),
        "boolean-expiry": _key_document(expiresAtMs=True),
        "short-key": _key_document(key="X" * 15),
        "key-type": _key_document(key=32),
        "name": _key_document(name="Prowlarr"),
        "not-object": [API_KEY],
    }
    if case in documents:
        _write(key_file, _canonical(documents[case]))
    elif case == "mode":
        key_file.chmod(0o444)
    elif case == "owner":
        monkeypatch.setattr(lifetime, "_ROOT_UID", os.getuid() + 1)
    elif case == "group":
        monkeypatch.setattr(loader, "_GROUP", os.getgid() + 1)
    elif case == "oversize":
        _write(key_file, b" " * (entry.KEY_LIMIT + 1))
    elif case == "absent":
        key_file.unlink()
    elif case == "not-canonical":
        _write(key_file, json.dumps(_key_document(), indent=1).encode())
    elif case == "generation":
        generation = "../" + GENERATION
    else:
        now = True  # type: ignore[assignment]
    with pytest.raises(Refusal, match="^native_prowlarr_key_unavailable$"):
        entry.load_prowlarr_key(generation, now)


def test_accepts_the_last_valid_millisecond(key_file: Path) -> None:
    _write(key_file, _canonical(_key_document(expiresAtMs=NOW + 90 * DAY)))
    assert entry.load_prowlarr_key(GENERATION, NOW).value(NOW) == API_KEY
    assert entry.load_prowlarr_key(GENERATION, NOW + 90 * DAY - 1).name


# --- start refusals ---------------------------------------------------------------------


class Bracket:
    """Fake enforcement reader; the gateway double never calls it."""

    def __call__(self, *_args: object) -> Never:
        raise AssertionError

    def observe_network(self) -> RegistrationNetworkObservation:
        raise AssertionError

    def permit(self, observation: RegistrationNetworkObservation) -> bool:
        raise AssertionError


def _key(now: int) -> ProwlarrKey:
    return ProwlarrKey("prowlarr-acquisition", API_KEY, now + DAY)


@pytest.mark.parametrize("case", ["configuration", "key", "no-reader", "socket"])
def test_start_refusal_exits_one_without_serving(
    case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    folder = tmp_path / "run"
    folder.mkdir(mode=0o755 if case == "socket" else 0o700)
    config = configuration(h, folder / "control.sock")

    def refuse(*_args: object) -> Never:
        raise Refusal("synthetic")

    def compose(
        cfg: NativeRuntimeConfiguration,
        factory: Callable[[EnforcementParts], object],
    ) -> object:
        if case != "no-reader":
            factory(None)  # type: ignore[arg-type]
        return SimpleNamespace(withdraw_owned=lambda: withdrawn.append(True))

    withdrawn: list[bool] = []
    result = entry.main(
        ["--generation", GENERATION],
        load_configuration=refuse if case == "configuration" else lambda _g: config,
        load_key=refuse if case == "key" else lambda _g, now: _key(now),
        compose=compose,  # type: ignore[arg-type]
        enforcement=lambda _parts: Bracket(),
        run=_forbidden,
        wait=lambda _g, _stopped: None,
        launch=lambda _parts, _stopped: None,
        now=lambda: h.now,
    )
    assert result == 1
    assert withdrawn == ([True] if case == "socket" else [])
    assert not (folder / "search.sock").exists()


# --- the composed two-socket lifecycle --------------------------------------------------


class Gateway:
    """Doubled guarded Prowlarr gateway: records its wiring, answers after a release."""

    instances: ClassVar[list[Gateway]] = []

    def __init__(
        self,
        root: Path,
        client: str,
        port: int,
        key: ProwlarrKey,
        *,
        observe_network: Callable[[], RegistrationNetworkObservation],
        permit: Callable[[RegistrationNetworkObservation], bool],
        now: Callable[[], int],
    ) -> None:
        self.wiring = (root, client, port, key, observe_network, permit)
        self.entered, self.release = threading.Event(), threading.Event()
        self.paths: list[str] = []
        Gateway.instances.append(self)

    def __call__(self, path: str) -> bytes:
        self.paths.append(path)
        self.entered.set()
        assert self.release.wait(5)
        if path == "/api/v1/indexer":
            return b'[{"id":7,"enable":true,"protocol":"torrent"}]'
        return b'[{"indexerId":7,"disabledTill":null}]'


class Lifecycle:
    """One in-process engine on a short private directory, with the real control actor."""

    def __init__(
        self, base: Path, folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.h = h = AuthorityFixture(base, monkeypatch)
        self.folder = folder
        self.config = configuration(h, folder / "control.sock")
        self.bracket = Bracket()
        monkeypatch.setattr(
            "retrieval_native_service.observe_native_lifetime",
            lambda *args, **kwargs: "a" * 64,
        )
        Gateway.instances = []
        monkeypatch.setattr(entry, "ProwlarrGateway", Gateway)
        self.events: list[tuple[str, object]] = []
        self.response = b""
        self.client: threading.Thread | None = None
        self.on_ready: Callable[[], None] = lambda: None
        self.on_launch: Callable[[Callable[[], bool]], None] = lambda _stopped: None

    def compose(
        self,
        config: NativeRuntimeConfiguration,
        factory: Callable[[EnforcementParts], object],
    ) -> NativeControlService:
        assert factory(None) is self.bracket  # type: ignore[arg-type]
        return composed(self.h, config)

    def wait(self, generation: str, _stopped: Callable[[], bool]) -> None:
        assert generation == GENERATION
        self.events.append(("wait", None))

    def launch(self, _parts: EnforcementParts, stopped: Callable[[], bool]) -> None:
        assert not (self.folder / "search.sock").exists()
        assert not (self.folder / "control.sock").exists()
        self.events.append(("launch", None))
        self.on_launch(stopped)

    def run(
        self,
        service: NativeControlService,
        path: Path,
        *,
        before_withdrawal: Callable[[], None],
        stop_requested: Callable[[], bool],
    ) -> None:
        def hooked() -> None:
            self.events.append(("hook", None))
            before_withdrawal()
            # Read first: the drain itself must have waited for the gateway's answer.
            answered = all(gateway.release.is_set() for gateway in Gateway.instances)
            if self.client is not None:
                # The answer is sent. Let the client thread finish reading it.
                self.client.join(5)
            self.events.append(
                (
                    "drained",
                    (
                        answered,
                        (self.folder / "search.sock").exists(),
                        path.exists(),
                        self.h.state(),
                        self.response,
                    ),
                )
            )

        run_native_service(
            service,
            path,
            on_ready=self.on_ready,
            before_withdrawal=hooked,
            stop_requested=stop_requested,
        )

    def main(self) -> int:
        return entry.main(
            ["--generation", GENERATION],
            load_configuration=lambda _g: self.config,
            load_key=lambda _g, now: _key(now),
            compose=self.compose,
            enforcement=lambda _parts: self.bracket,
            run=self.run,
            wait=self.wait,
            launch=self.launch,
            now=lambda: self.h.now,
        )

    def request(self, operation: str) -> bytes:
        return json.dumps(
            {
                "issuedAtMs": self.h.now,
                "operation": operation,
                "requestId": str(uuid.uuid4()),
                "validUntilMs": self.h.now + 5000,
                "version": 7,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()

    def search(self, raw: bytes) -> None:
        key = self.config.search_credential.key
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(5)
            client.connect(str(self.folder / "search.sock"))
            signature = hmac.digest(key, REQUEST_DOMAIN + raw, "sha256")
            client.sendall(struct.pack("!I", len(raw)) + raw + signature)
            client.shutdown(socket.SHUT_WR)
            parts = bytearray()
            while part := client.recv(65536):
                parts.extend(part)
        self.response = bytes(parts)


@pytest.fixture
def life(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Lifecycle]:
    with tempfile.TemporaryDirectory(prefix="pctv-main-") as directory:
        yield Lifecycle(tmp_path, Path(directory), monkeypatch)


def test_sigterm_drains_the_search_then_closes_it_before_withdrawal(
    life: Lifecycle,
) -> None:
    client = threading.Thread(target=life.search, args=(life.request("list_indexers"),))
    life.client = client

    def ready() -> None:
        assert (life.folder / "search.sock").stat().st_mode & 0o777 == 0o600
        assert (life.folder / "control.sock").exists()
        client.start()
        [gateway] = Gateway.instances
        assert gateway.entered.wait(5)
        os.kill(os.getpid(), signal.SIGTERM)
        # Released only after the signal: shutdown must wait for this answer.
        threading.Timer(0.3, gateway.release.set).start()

    life.on_ready = ready
    assert life.main() == 0
    client.join(5)
    [gateway] = Gateway.instances
    root, client_id, port, key, observe, permit = gateway.wiring
    assert (root, client_id, port) == (
        life.config.installation_root,
        life.config.inspection_binding.client_id,
        9696,
    )
    assert key.value(life.h.now) == API_KEY
    assert observe == life.bracket.observe_network
    assert permit == life.bracket.permit
    assert gateway.paths == ["/api/v1/indexer", "/api/v1/indexerstatus"]
    [wait, launched, hook, drained] = life.events
    assert (wait[0], launched[0]) == ("wait", "launch")
    assert hook == ("hook", None)
    answered, search_exists, control_exists, state, response = drained[1]  # type: ignore[misc]
    assert answered is True
    assert search_exists is False
    assert control_exists is True
    assert state != "fenced"
    assert b'"kind":"indexers"' in response
    assert not (life.folder / "control.sock").exists()
    assert life.h.state() == "fenced"
    assert not any(t.name == "retrieval-search" for t in threading.enumerate())


def test_unconfirmed_withdrawal_exits_non_zero(life: Lifecycle) -> None:
    def ready() -> None:
        life.h.stop_failure = "before"
        os.kill(os.getpid(), signal.SIGTERM)

    life.on_ready = ready
    assert life.main() == 1
    assert [name for name, _ in life.events] == ["wait", "launch", "hook", "drained"]
    assert not (life.folder / "search.sock").exists()
    assert not any(t.name == "retrieval-search" for t in threading.enumerate())


def test_a_runner_refusal_still_closes_the_search_socket(life: Lifecycle) -> None:
    def refuse(*_args: object, **_kwargs: object) -> Never:
        assert (life.folder / "search.sock").exists()
        raise Refusal("native_service_context_invalid")

    life.run = refuse  # type: ignore[method-assign]
    assert life.main() == 1
    assert not (life.folder / "search.sock").exists()
    assert not any(t.name == "retrieval-search" for t in threading.enumerate())


def test_stop_search_is_idempotent(life: Lifecycle) -> None:
    def twice(
        _service: object,
        _path: Path,
        *,
        before_withdrawal: Callable[[], None],
        stop_requested: Callable[[], bool],
    ) -> None:
        assert stop_requested() is False
        before_withdrawal()
        before_withdrawal()

    life.run = twice  # type: ignore[method-assign]
    assert life.main() == 0
    assert not (life.folder / "search.sock").exists()


def test_search_credential_is_not_the_control_credential(life: Lifecycle) -> None:
    life.config = replace(
        life.config,
        search_credential=replace(
            life.config.search_credential, key=life.config.credential.key
        ),
    )
    assert life.main() == 1
    assert not (life.folder / "search.sock").exists()


def test_a_failing_hook_still_withdraws_control(life: Lifecycle) -> None:
    """`before_withdrawal` errors propagate only after the control withdrawal ran."""
    service = life.compose(life.config, lambda _parts: life.bracket)
    path = life.config.socket_path

    def failing() -> None:
        assert path.exists()
        raise Refusal("search_socket_drain_required")

    def ready() -> None:
        os.kill(os.getpid(), signal.SIGTERM)

    with pytest.raises(Refusal, match="^search_socket_drain_required$"):
        run_native_service(service, path, on_ready=ready, before_withdrawal=failing)
    assert not path.exists()
    assert life.h.state() == "fenced"


def test_a_failed_launch_withdraws_the_client_and_opens_no_socket(
    life: Lifecycle,
) -> None:
    def fail(_stopped: Callable[[], bool]) -> None:
        raise Refusal("synthetic_launch_failure")

    life.on_launch = fail
    life.run = _forbidden  # type: ignore[method-assign]
    assert life.main() == 1
    assert life.h.state() == "fenced"
    assert not (life.folder / "search.sock").exists()
    assert not (life.folder / "control.sock").exists()


def test_a_signal_during_the_launch_is_never_lost(life: Lifecycle) -> None:
    def stop(stopped: Callable[[], bool]) -> None:
        os.kill(os.getpid(), signal.SIGTERM)
        assert stopped() is True

    life.on_launch = stop
    assert life.main() == 0
    assert life.h.state() == "fenced"
    assert not (life.folder / "search.sock").exists()
