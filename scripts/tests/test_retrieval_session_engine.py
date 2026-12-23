"""Start and withdraw the engine against a systemd double and a temporary root tree."""

from __future__ import annotations

import contextlib
import json
import os
import socket
import stat
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
import retrieval_lifetime as lifetime
import retrieval_session_engine as engine
from retrieval_config import Refusal
from test_retrieval_lifetime import Fixture


class Systemd:
    """Answers `show` like systemd 257: a slice has no MainPID line."""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tree = Fixture(base, monkeypatch)
        self.tree.record.unlink()
        self.token = self.tree.token
        (base / "run").mkdir(mode=0o755)
        self.sockets = base / "run/popcorntv-retrieval"
        self.sockets.mkdir()
        self.record = self.tree.record
        self.table = base / "proc/net/unix"
        self.table.parent.mkdir(parents=True, exist_ok=True)
        self.latch = base / "run" / lifetime._latch(self.token).removeprefix("run/")
        self.native, self.writer = engine._units(self.token)
        self.active = {self.native: "inactive", self.writer: "inactive"}
        self.pid = "0"
        self.job = ""
        self.calls: list[list[str]] = []
        self.elapsed = 0.0
        self.on: dict[str, Callable[[], None]] = {}
        self.held: list[socket.socket] = []
        monkeypatch.setattr(engine, "_ROOT", base)
        monkeypatch.setattr(engine, "_ENGINE_UID", self.sockets.stat().st_uid)

    def __call__(self, args: list[str]) -> str:
        unit = args[-1]
        if args[0] == "show":
            rows = {
                "Id": unit,
                "LoadState": "loaded",
                "ActiveState": self.active[unit],
                "Job": self.job if unit == self.native else "",
                "MainPID": self.pid,
            }
            wanted = args[1].removeprefix("--property=").split(",")
            return "".join(f"{key}={rows[key]}\n" for key in wanted)
        self.calls.append(args)
        if args[0] == "cancel":
            if "cancel" in self.on:
                self.on["cancel"]()
            return ""
        name = args[0] + " " + ("writer" if unit == self.writer else "native")
        if args[0] == "start":
            self.active[unit] = "active"
            if unit == self.native:
                self.pid = "42"
        if name in self.on:
            self.on[name]()
        return ""

    def open_sockets(self, mode: int = 0o600, *, listening: bool = True) -> None:
        flags = "00010000" if listening else "00000000"
        rows = ["Num RefCount Protocol Flags Type St Inode Path"]
        for name in ("control.sock", "search.sock"):
            path = self.sockets / name
            rows.append(f"0: 02 0 {flags} 0001 01 9 /run/popcorntv-retrieval/{name}")
            self.table.write_text("\n".join(rows) + "\n0: 03 0 00000000 0001 03 8\n")
            if path.exists():
                path.chmod(mode)
                continue
            # The real path can exceed the 108-byte socket limit, so bind a relative one.
            before = Path.cwd()
            os.chdir(self.sockets)
            try:
                item = socket.socket(socket.AF_UNIX)
                item.bind(name)
            finally:
                os.chdir(before)
            path.chmod(mode)
            self.held.append(item)

    def sleep(self, interval: float) -> None:
        self.elapsed += interval
        if "sleep" in self.on:
            self.on["sleep"]()

    def ended(self) -> None:
        self.active = {self.native: "inactive", self.writer: "inactive"}
        self.pid, self.job = "0", ""

    def start(self) -> None:
        engine.start_engine(
            self.tree.binding.permit(),
            systemctl=self,
            monotonic=lambda: self.elapsed,
            sleep=self.sleep,
        )

    def withdraw(self) -> bool:
        return engine.withdraw_engine(
            self.token,
            systemctl=self,
            monotonic=lambda: self.elapsed,
            sleep=self.sleep,
        )


@pytest.fixture
def systemd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Systemd:
    return Systemd(tmp_path, monkeypatch)


def test_start_gives_permit_then_group_then_record(systemd: Systemd) -> None:
    seen: list[str] = []

    def native() -> None:
        assert (systemd.latch / lifetime._ADMIT).exists()
        assert not systemd.record.exists()
        seen.append("native")

    def writer() -> None:
        assert not systemd.record.exists()
        seen.append("writer")

    def ready() -> None:
        assert systemd.record.read_text() == systemd.tree.binding.encode()
        systemd.open_sockets()

    systemd.on = {"start native": native, "start writer": writer, "sleep": ready}
    systemd.start()
    assert seen == ["native", "writer"]
    assert stat.S_IMODE(systemd.record.stat().st_mode) == 0o644
    assert [path.name for path in systemd.record.parent.iterdir()] == [
        systemd.record.name
    ]


@pytest.mark.parametrize("busy", ["native", "writer", "job"])
def test_start_refuses_an_active_or_queued_unit_without_a_permit(
    systemd: Systemd, busy: str
) -> None:
    if busy == "job":
        systemd.job = "31"
    else:
        systemd.active[getattr(systemd, busy)] = "activating"
    with pytest.raises(Refusal, match="^session_engine_active$"):
        systemd.start()
    assert systemd.calls == []
    assert not systemd.latch.exists()


def test_a_second_start_of_one_generation_is_refused(systemd: Systemd) -> None:
    systemd.on["sleep"] = lambda: systemd.open_sockets()
    systemd.start()
    systemd.ended()
    systemd.calls.clear()
    with pytest.raises(Refusal, match="^session_engine_unconfirmed$"):
        systemd.start()
    assert systemd.calls == []


def test_an_existing_record_is_never_replaced(systemd: Systemd) -> None:
    systemd.record.write_text("other")
    with pytest.raises(Refusal, match="^session_record_exists$"):
        systemd.start()
    assert systemd.record.read_text() == "other"


def test_a_short_record_write_is_never_published(
    systemd: Systemd, monkeypatch: pytest.MonkeyPatch
) -> None:
    write = os.write

    def short(fd: int, data: bytes) -> int:
        return write(fd, data[:4] if b"inode" in data else data)

    monkeypatch.setattr(os, "write", short)
    with pytest.raises(Refusal, match="^session_engine_unconfirmed$"):
        systemd.start()
    assert not systemd.record.exists()


def test_a_missing_writer_group_publishes_nothing(systemd: Systemd) -> None:
    def removed() -> None:
        systemd.tree.parent.rename(systemd.tree.parent.with_name("elsewhere"))

    systemd.on["start writer"] = removed
    with pytest.raises(Refusal, match="^session_engine_unconfirmed$"):
        systemd.start()
    assert not systemd.record.exists()


def test_a_dead_engine_is_not_ready_even_with_its_sockets(systemd: Systemd) -> None:
    def died() -> None:
        systemd.open_sockets()
        systemd.active[systemd.native] = "failed"

    systemd.on["start writer"] = died
    with pytest.raises(Refusal, match="^session_engine_failed$"):
        systemd.start()


def test_sockets_that_never_come_end_in_a_bounded_refusal(systemd: Systemd) -> None:
    with pytest.raises(Refusal, match="^session_engine_timeout$"):
        systemd.start()
    assert systemd.elapsed == engine.READY_SECONDS


@pytest.mark.parametrize("case", ["mode", "bound"])
def test_an_engine_that_only_bound_its_sockets_is_not_ready_yet(
    systemd: Systemd, case: str
) -> None:
    def later() -> None:
        early = systemd.elapsed < 5
        systemd.open_sockets(
            0o755 if early and case == "mode" else 0o600,
            listening=not early or case == "mode",
        )

    systemd.on["sleep"] = later
    systemd.start()
    assert systemd.elapsed == 5


def test_a_socket_of_another_user_is_refused(
    systemd: Systemd, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine, "_ENGINE_UID", os.getuid() + 1)
    systemd.on["sleep"] = lambda: systemd.open_sockets()
    with pytest.raises(Refusal, match="^session_socket_unsafe$"):
        systemd.start()


def test_the_real_kernel_tells_a_bound_socket_from_a_listening_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(engine, "_ROOT", Path("/"))
    with (
        tempfile.TemporaryDirectory(dir="/tmp") as folder,
        socket.socket(socket.AF_UNIX) as item,
    ):
        path = folder + "/control.sock"
        item.bind(path)
        assert path not in engine._listening()
        item.listen()
        assert path in engine._listening()


def test_a_strange_socket_name_does_not_hide_the_engine(systemd: Systemd) -> None:
    systemd.open_sockets()
    row = "0: 00000002 00000000 00010000 0001 01 7 @odd\nname a b zz d e f\n"
    systemd.table.write_text(row + systemd.table.read_text())
    assert engine._sockets_ready()


def _running(systemd: Systemd) -> None:
    systemd.on["sleep"] = lambda: systemd.open_sockets()
    systemd.start()
    systemd.calls.clear()
    systemd.elapsed = 0.0
    del systemd.on["sleep"]


def test_withdrawal_signals_the_engine_once_and_never_stops_a_unit(
    systemd: Systemd,
) -> None:
    _running(systemd)

    def slow() -> None:
        if systemd.elapsed >= 5:
            systemd.ended()

    systemd.on["sleep"] = slow
    assert systemd.withdraw() is True
    assert systemd.calls == [
        ["kill", "--kill-whom=main", "--signal=SIGTERM", systemd.native]
    ]


def test_an_engine_that_ends_before_its_signal_is_read_again(systemd: Systemd) -> None:
    systemd.active[systemd.native], systemd.pid = "active", "42"

    def gone() -> None:
        systemd.ended()
        raise Refusal("session_systemd_unconfirmed")

    systemd.on["kill native"] = gone
    assert systemd.withdraw() is True


def test_withdrawal_revokes_a_permit_before_reading_the_unit(systemd: Systemd) -> None:
    lifetime.issue_permit(systemd.tree.binding.permit(), _root=engine._ROOT)
    assert systemd.withdraw() is True
    assert (systemd.latch / lifetime._REVOKED).exists()
    assert systemd.calls == []


@pytest.mark.parametrize("remaining", ["job", "starting", "process", "writer"])
def test_withdrawal_reports_what_is_not_finished(
    systemd: Systemd, remaining: str
) -> None:
    if remaining == "job":
        systemd.job = "31"
    elif remaining == "starting":
        systemd.active[systemd.native] = "activating"
    elif remaining == "process":
        systemd.active[systemd.native], systemd.pid = "active", "42"
    else:
        systemd.active[systemd.writer] = "active"
    assert systemd.withdraw() is False
    assert systemd.elapsed == engine.STOP_SECONDS
    assert len(systemd.calls) == (1 if remaining in ("process", "job") else 0)


def test_a_queued_start_is_cancelled_once(systemd: Systemd) -> None:
    systemd.job = "31"
    systemd.on["cancel"] = systemd.ended
    assert systemd.withdraw() is True
    assert systemd.calls == [["cancel", "31"]]


def test_a_job_that_ends_before_its_cancellation_is_read_again(
    systemd: Systemd,
) -> None:
    systemd.job = "31"

    def gone() -> None:
        systemd.ended()
        raise Refusal("session_systemd_unconfirmed")

    systemd.on["cancel"] = gone
    assert systemd.withdraw() is True


def test_withdrawal_after_a_reboot_needs_no_permit(systemd: Systemd) -> None:
    assert systemd.withdraw() is True


def test_an_uncertain_revocation_stops_before_systemd(
    systemd: Systemd, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_token: str, *, _root: Path) -> str:
        raise lifetime.LifetimeRefusal("synthetic")

    monkeypatch.setattr(lifetime, "revoke_admission", fail)
    systemd.active[systemd.native], systemd.pid = "active", "42"
    with pytest.raises(Refusal, match="^session_permit_unconfirmed$"):
        systemd.withdraw()
    assert systemd.calls == []


@pytest.mark.parametrize(
    "answer",
    [
        "",
        "Id=other.service\nLoadState=loaded\nActiveState=inactive\nJob=\nMainPID=0\n",
        "Id={unit}\nLoadState=masked\nActiveState=inactive\nJob=\nMainPID=0\n",
        "Id={unit}\nLoadState=loaded\nActiveState=inactive\nJob=\nMainPID=?\n",
        "Id={unit}\nLoadState=loaded\nActiveState=inactive\nMainPID=0\n",
    ],
)
def test_an_unclear_systemd_answer_is_never_an_end(
    systemd: Systemd, answer: str
) -> None:
    with pytest.raises(Refusal, match="^session_systemd_unconfirmed$"):
        engine._state(
            lambda _args: answer.replace("{unit}", systemd.native), systemd.native
        )


def test_a_failed_systemctl_is_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args: object, **_options: object) -> SimpleNamespace:
        raise OSError

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(Refusal, match="^session_systemd_unconfirmed$"):
        engine._systemctl(["show"])


def test_the_published_record_is_the_one_the_engine_accepts(systemd: Systemd) -> None:
    _running(systemd)
    assert json.loads(systemd.record.read_text())["inode"] == str(
        systemd.tree.parent.stat().st_ino
    )
    with lifetime._directory(engine._ROOT, lifetime._RECORD_DIRECTORY) as parent:
        assert lifetime._record(parent, systemd.token) == systemd.tree.binding


USER_UNITS = Path(f"/run/user/{os.getuid()}/systemd/user")


def _user_systemctl(args: list[str]) -> str:
    return subprocess.run(
        ["systemctl", "--user", "--no-pager", *args],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    ).stdout


@pytest.mark.skipif(not USER_UNITS.parent.is_dir(), reason="no user systemd manager")
@pytest.mark.parametrize("moment", ["queued", "already-starting"])
def test_real_systemd_never_runs_a_withdrawn_start(
    systemd: Systemd, tmp_path: Path, moment: str
) -> None:
    """The unit spends its permit in ExecStartPre, like the engine unit."""
    ran, before = tmp_path / "ran", f"before-{systemd.token}.service"
    lifetime.issue_permit(systemd.tree.binding.permit(), _root=engine._ROOT)
    spend = f"mv {systemd.latch}/admit.json {systemd.latch}/spent.json"
    units = {
        before: "[Service]\nType=oneshot\nExecStart=/bin/sleep 3\n",
        systemd.native: f"[Unit]\nAfter={before}\n[Service]\nRestart=no\n"
        f'ExecStartPre=/bin/sh -c "sleep 1; {spend}"\n'
        f'ExecStart=/bin/sh -c "touch {ran}; sleep 30"\n',
    }
    USER_UNITS.mkdir(exist_ok=True)
    try:
        for name, content in units.items():
            (USER_UNITS / name).write_text(content)
        _user_systemctl(["daemon-reload"])
        queued = [before] if moment == "queued" else []
        _user_systemctl(["start", "--no-block", *queued, systemd.native])
        time.sleep(0.3)
        state = engine._state(_user_systemctl, systemd.native)
        assert state["Job"] != ""
        expected = "inactive" if moment == "queued" else "activating"
        assert state["ActiveState"] == expected
        assert engine.withdraw_engine(systemd.token, systemctl=_user_systemctl) is True
        # Past the moment when the queued start would have run.
        time.sleep(4 if moment == "queued" else 0.5)
        assert engine._ended(engine._state(_user_systemctl, systemd.native))
        assert not ran.exists()
        assert (systemd.latch / lifetime._REVOKED).exists()
    finally:
        for name in units:
            for verb in ("stop", "reset-failed"):
                with contextlib.suppress(subprocess.CalledProcessError):
                    _user_systemctl([verb, name])
            (USER_UNITS / name).unlink(missing_ok=True)
        _user_systemctl(["daemon-reload"])
