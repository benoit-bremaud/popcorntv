"""Start the client once from the engine: real writer, observers and signals, synthetic host edges."""

from __future__ import annotations

import os
import signal
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
import retrieval_lifetime as lifetime
import retrieval_native_launch as launch
import retrieval_native_lifetime as observer
from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding
from retrieval_native_service import EnforcementParts
from retrieval_service import build_lifetime_service_package
from retrieval_view import RegistrationViewObservation
from retrieval_writer import WriterIncarnation
from test_retrieval_launch import Fixture as LaunchFixture
from test_retrieval_lifetime import AdmissionFixture

GENERATION = "12345678123442348234123456789abc"
DIGEST = "a" * 64


# --- signals received before the control service ---------------------------------------------


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_an_early_stop_signal_is_kept_and_handlers_are_restored(
    number: signal.Signals,
) -> None:
    before = signal.getsignal(number)
    with launch.StopLatch() as latch:
        assert latch.requested() is False
        os.kill(os.getpid(), number)
        assert latch.requested() is True
    assert signal.getsignal(number) == before


# --- the ownership record --------------------------------------------------------------------


class Waiting(AdmissionFixture):
    """The root record appears, or changes, only through `on_sleep`."""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(base, monkeypatch)
        monkeypatch.setattr(launch, "_ROOT", base)
        self.clock, self.sleeps, self.stopped = 0.0, 0, False
        self.on_sleep: Callable[[int], None] = lambda _count: None

    def pause(self, seconds: float) -> None:
        self.clock += seconds
        self.sleeps += 1
        self.on_sleep(self.sleeps)

    def wait(self) -> None:
        launch.wait_for_ownership(
            self.token,
            lambda: self.stopped,
            monotonic=lambda: self.clock,
            sleep=self.pause,
        )


def test_an_existing_record_is_accepted_without_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Waiting(tmp_path, monkeypatch)
    h.wait()
    assert h.sleeps == 0


def test_an_absent_record_is_waited_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Waiting(tmp_path, monkeypatch)
    staged = h.record.with_suffix(".new")
    h.record.rename(staged)

    def publish(count: int) -> None:
        if count == 3:
            staged.rename(h.record)

    h.on_sleep = publish
    h.wait()
    assert h.sleeps == 3


def test_a_record_that_never_appears_ends_at_the_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Waiting(tmp_path, monkeypatch)
    h.record.unlink()
    with pytest.raises(Refusal, match="^native_ownership_timeout$"):
        h.wait()
    assert launch.OWNERSHIP_WAIT <= h.clock < launch.OWNERSHIP_WAIT + 0.2


@pytest.mark.parametrize("case", ["partial", "mode", "other"])
def test_an_invalid_record_refuses_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    h = Waiting(tmp_path, monkeypatch)
    if case == "partial":
        h.record.write_text(h.record.read_text()[:-5])
    elif case == "mode":
        h.record.chmod(0o666)
    else:
        h.record.write_text(
            h.record.read_text().replace(h.token, "f" * 12 + "4" + "a" * 19)
        )
    with pytest.raises(Refusal, match="^native_ownership_unavailable$"):
        h.wait()
    assert h.sleeps == 0


def test_a_stop_signal_ends_the_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Waiting(tmp_path, monkeypatch)
    h.record.unlink()

    def stop(_count: int) -> None:
        h.stopped = True

    h.on_sleep = stop
    with pytest.raises(Refusal, match="^native_start_stopped$"):
        h.wait()
    assert h.sleeps == 1


# --- the empty boundary ---------------------------------------------------------------------


def boundary(
    base: Path, monkeypatch: pytest.MonkeyPatch, case: str = "valid"
) -> tuple[str, str]:
    """Return the expected and the measured digest of an installed, still empty writer group."""
    f = AdmissionFixture(base, monkeypatch)
    f.consume()
    monkeypatch.setattr(observer, "_ROOT", base)
    package = build_lifetime_service_package(f.token)
    native, unit = package["native_unit"], package["writer_parent"]
    (base / "proc/self/cgroup").write_text(f"0::/system.slice/{native}\n")
    for artifact in package["files"]:
        path = base / artifact["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        for directory in path.parents:
            if directory == base:
                break
            directory.chmod(0o755)
        path.write_text(artifact["content"])
        path.chmod(0o444)
    f.events(case == "populated")
    for name, value in (
        ("cgroup.stat", f"nr_descendants {int(case == 'child')}\n"),
        ("cgroup.procs", "102\n" if case == "process" else ""),
    ):
        (f.parent / name).write_text(value)
        (f.parent / name).chmod(0o644)
    if case == "marker":
        (f.latch / "spent.json").write_text("{}")
    elif case == "tampered":
        path.chmod(0o644)
        path.write_text("changed")
        path.chmod(0o444)
    elif case == "record":
        f.record.unlink()

    def execute(args: list[str], _data: bytes, _limit: int) -> bytes:
        name = args[-1]
        values = {
            "Id": name,
            "LoadState": "loaded",
            "ActiveState": "inactive" if case == "inactive" else "active",
            "NeedDaemonReload": "no",
            "FragmentPath": "/etc/systemd/system/" + name,
        }
        if name == native:
            values.update(
                MainPID=str(os.getpid()),
                ControlGroup="/system.slice/" + native,
                SubState="running",
                User="1000",
                Group="1000",
                KillMode="control-group",
                Restart="no",
                DropInPaths="/etc/systemd/system/" + native + ".d/10-lifetime.conf",
            )
        else:
            assert name == unit
            values.update(
                ControlGroup=f.path, BindsTo=native, After=native, DropInPaths=""
            )
            if case == "late":
                f.events(True)
        return "".join(f"{key}={value}\n" for key, value in values.items()).encode()

    return package["package_digest"], observer.observe_launch_boundary(
        f.token, execute=execute
    )


def test_an_empty_installed_group_returns_the_package_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected, measured = boundary(tmp_path, monkeypatch)
    assert measured == expected


@pytest.mark.parametrize(
    "case",
    [
        "populated",
        "child",
        "process",
        "marker",
        "tampered",
        "record",
        "inactive",
        "late",
    ],
)
def test_any_other_boundary_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    with pytest.raises(Refusal, match="^native_lifetime_unavailable$"):
        boundary(tmp_path, monkeypatch, case)


# --- one launch -----------------------------------------------------------------------------


class Launching(LaunchFixture):
    """The real writer lifecycle on the generation's slice; package digests are given."""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(base, guarded=True, prepare=False)
        self.path = lifetime.generation_path(GENERATION)
        self.parent = self.cgroups / self.path.removeprefix("/")
        self.parent.mkdir(parents=True, mode=0o755)
        (self.parent / "cgroup.type").write_text("domain\n")
        self.events(False)
        self.view.client_host["CgroupParent"] = self.path.rsplit("/", 1)[1]
        self.empty, self.live = DIGEST, DIGEST
        self.stopped = False
        self.not_ready = 0
        self.looks = 0
        self.clients: list[WriterIncarnation] = []

        def live(generation: str, client: WriterIncarnation, *, execute: object) -> str:
            assert generation == GENERATION
            assert execute == self.net.exchange
            self.clients.append(client)
            return self.live

        monkeypatch.setattr(
            launch,
            "observe_launch_boundary",
            lambda generation, *, execute: self.empty,
        )
        monkeypatch.setattr(launch, "observe_native_lifetime", live)

    def look(self, binding: DispatchBinding) -> RegistrationViewObservation:
        self.looks += 1
        if self.looks <= self.not_ready:
            raise Refusal("synthetic_client_not_ready")
        self.view.now, self.view.elapsed = self.now, self.elapsed
        return self.view.inspector.observe_locked(binding)

    def start(self) -> None:
        launch.launch_client(
            cast(
                EnforcementParts,
                SimpleNamespace(
                    configuration=SimpleNamespace(
                        generation=GENERATION,
                        lifetime_package_digest=DIGEST,
                        inspection_binding=self.view.binding,
                        maximum_rate=self.maximum_rate,
                    ),
                    writer=self.service,
                    readonly_view=SimpleNamespace(observe_locked=self.look),
                    network=self.net.expected,
                    execute=self.net.exchange,
                    now=lambda: self.now,
                    monotonic=lambda: self.elapsed,
                ),
            ),
            lambda: self.stopped,
            sleep=self.sleep,
        )


def test_the_client_starts_once_and_is_measured_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Launching(tmp_path, monkeypatch)
    h.start()
    assert h.count("start") == 1
    assert h.record() == ("running", "settled", 101, 42)
    [client] = h.clients
    assert (client.pid, client.start_ticks) == (101, 42)
    assert client.anchor.cgroup_path == h.path


def test_a_client_that_needs_a_moment_is_looked_at_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Launching(tmp_path, monkeypatch)
    h.not_ready = 3
    h.start()
    assert h.count("start") == 1
    assert h.record()[0] == "running"


def test_a_client_that_never_gets_ready_refuses_and_stays_withdrawable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Launching(tmp_path, monkeypatch)
    h.not_ready = 1000
    with pytest.raises(Refusal):
        h.start()
    assert h.count("start") == 1
    assert h.elapsed <= launch.NETWORK_WAIT + 0.25
    assert h.clients == []
    h.fence()
    assert h.record()[0] == "fenced"


@pytest.mark.parametrize("case", ["package", "stopped"])
def test_nothing_is_prepared_when_the_boundary_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    h = Launching(tmp_path, monkeypatch)
    h.empty = "b" * 64 if case == "package" else DIGEST
    h.stopped = case == "stopped"
    reason = (
        "native_lifetime_package_changed"
        if case == "package"
        else "native_start_stopped"
    )
    with pytest.raises(Refusal, match=f"^{reason}$"):
        h.start()
    assert h.state() is None
    assert h.count("start") == 0


def test_a_stop_between_preparation_and_start_sends_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Launching(tmp_path, monkeypatch)

    def stop(count: int) -> None:
        h.stopped = count >= 1

    h.on_inspect = stop
    with pytest.raises(Refusal):
        h.start()
    assert h.record()[0] == "prepared"
    assert h.count("start") == 0


def test_a_package_changed_during_the_launch_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Launching(tmp_path, monkeypatch)
    h.live = "b" * 64
    with pytest.raises(Refusal, match="^native_lifetime_package_changed$"):
        h.start()
    assert h.count("start") == 1
