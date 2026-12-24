"""Exercise one-way launch with real lifecycle, view/network inspectors and private SQLite."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import local_retrieval as runtime
import pytest
import retrieval_writer as writer
from retrieval_config import Refusal, client_settings, wireguard_text, write_private
from retrieval_dispatch import operator_database
from retrieval_network import (
    RegistrationNetworkInspector,
    RegistrationNetworkObservation,
    WritableNetworkInspector,
    WritableNetworkObservation,
)
from retrieval_view import GuardedClientProfile
from retrieval_writer import WriterAnchor, WriterRunningObservation
from test_retrieval_network import Fixture as NetworkFixture
from test_retrieval_view import guarded_fixture, readonly_inspector, writable_inspector
from test_retrieval_writer import Fixture as WriterFixture


class Fixture(WriterFixture):
    """Only process/kernel/time edges are substituted; actual observers remain composed."""

    def __init__(
        self, base: Path, *, guarded: bool = False, prepare: bool = True
    ) -> None:
        super().__init__(base)
        if guarded:
            profile = guarded_fixture(self.view, writable=False)
            self.view.inspector = readonly_inspector(self.view, profile)
            self.service = self.fresh_service(profile)
        self.net = NetworkFixture()
        self.net.binding = self.view.binding
        self.net.profile = replace(self.net.profile, binding=self.view.binding)
        self.network = RegistrationNetworkInspector(
            self.view.inspector.observe_locked,
            self.net.expected,
            execute=self.net.exchange,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )
        raw = (
            "[Interface]\nPrivateKey="
            + base64.b64encode(secrets.token_bytes(32)).decode()
            + "\nAddress=10.64.0.2/32\n[Peer]\nPublicKey="
            + self.net.peer_key
            + "\nAllowedIPs=0.0.0.0/0\nEndpoint=9.9.9.9:51820\n"
        )
        tunnel = wireguard_text(raw)
        write_private(self.root / "wg0.conf", tunnel)
        manifest_path = self.root / "installation.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["wireguard_sha256"] = hashlib.sha256(tunnel.encode()).hexdigest()
        manifest_path.write_text(json.dumps(manifest))
        self.password = secrets.token_hex(32)
        write_private(self.root / "password", self.password)
        write_private(
            self.root / "credential.json",
            json.dumps(
                {
                    "name": "local-retrieval-operator",
                    "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
                }
            ),
        )
        write_private(self.root / runtime.GATEWAY_ROLES_FILE, runtime.GATEWAY_ROLES)
        write_private(self.root / "resolv.conf", "nameserver 127.0.0.1\n")
        self.maximum_rate = 5_120_000
        self.settings = self.root / "config/qBittorrent/qBittorrent.conf"
        write_private(
            self.settings,
            client_settings(self.password, secrets.token_bytes(16), self.maximum_rate),
        )
        self.start_allowed = True
        self.start_failure = ""
        self.permits = 0
        self.before_start: Callable[[], None] = lambda: None
        self.on_permit: Callable[[int], None] = lambda _count: None
        self.before_network: Callable[[], None] = lambda: None
        self.after_network: Callable[
            [RegistrationNetworkObservation], RegistrationNetworkObservation
        ] = lambda value: value
        if prepare:
            self.anchor = self.prepare()

    def record(self) -> tuple[str, str, int | None, int | None]:
        with closing(sqlite3.connect(self.database)) as db:
            row = db.execute(
                "SELECT state,launch_state,launch_pid,launch_ticks FROM writer_fences WHERE client=?",
                (self.client,),
            ).fetchone()
        assert row is not None
        state: object = row[0]
        launch: object = row[1]
        pid: object = row[2]
        ticks: object = row[3]
        assert isinstance(state, str)
        assert isinstance(launch, str)
        assert pid is None or type(pid) is int
        assert ticks is None or type(ticks) is int
        return state, launch, pid, ticks

    def exchange(self, args: list[str], data: bytes, limit: int) -> bytes:
        if args[:2] != ["docker", "start"]:
            return super().exchange(args, data, limit)
        assert args == ["docker", "start", self.client]
        assert data == b""
        assert limit == 1024 * 1024
        self.calls.append(args)
        assert self.record() == ("starting", "uncertain", None, None)
        self.before_start()
        if self.start_failure == "before":
            raise Refusal("synthetic_start_timeout")
        self.running(record_settled=False)
        if self.start_failure == "after":
            raise Refusal("synthetic_start_timeout")
        return b"Command receipt is not running/readiness proof\n"

    def permit(self, anchor: WriterAnchor) -> bool:
        assert anchor == self.anchor
        self.permits += 1
        self.on_permit(self.permits)
        return self.start_allowed

    def observe_network(self, anchor: WriterAnchor) -> RegistrationNetworkObservation:
        assert anchor == self.anchor
        assert self.record()[0:2] in (("starting", "settled"), ("running", "settled"))
        self.before_network()
        self.view.now, self.view.elapsed = self.now, self.elapsed
        return self.after_network(self.network.observe_locked(self.view.binding))

    def launch(self) -> WriterRunningObservation:
        return self.service.launch(
            self.client,
            maximum_rate=self.maximum_rate,
            permit_start=self.permit,
            observe_network=self.observe_network,
        )

    def count(self, operation: str) -> int:
        return len([args for args in self.calls if args[:2] == ["docker", operation]])


def test_complete_launch_persists_foreground_settlement_and_process_without_replay(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    result = h.launch()
    assert result.anchor == h.anchor
    assert result.network.binding == h.view.binding
    assert h.record() == ("running", "settled", 101, 42)
    assert h.count("start") == 1
    assert h.count("stop") == 0
    h.service = h.fresh_service()
    assert h.launch().anchor == h.anchor
    assert h.count("start") == 1
    with runtime.locked(h.root):
        assert h.service.running_anchor_locked(h.client) == h.anchor


@pytest.mark.parametrize(
    "kind",
    [
        "permit",
        "settings",
        "password",
        "expired",
        "resume-file",
        "sqlite-resume",
        "missing-file",
    ],
)
def test_preflight_refuses_before_start_intent_or_command(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    if kind == "permit":
        h.start_allowed = False
    elif kind == "settings":
        h.settings.write_text(
            h.settings.read_text().replace(
                "Session\\DHTEnabled=false", "Session\\DHTEnabled=true"
            )
        )
    elif kind == "password":
        (h.root / "password").write_text(secrets.token_hex(32))
    elif kind == "expired":
        (h.root / "credential.json").write_text(
            json.dumps(
                {
                    "name": "local-retrieval-operator",
                    "expires_at": "2000-01-01T00:00:00+00:00",
                }
            )
        )
    elif kind == "resume-file":
        backup = h.settings.parent / "BT_backup"
        backup.mkdir(mode=0o700)
        (backup / "untrusted.torrent").write_bytes(b"not admitted")
    elif kind == "sqlite-resume":
        (h.settings.parent / "torrents.db").write_bytes(b"")
    else:
        (h.root / "wg0.conf").unlink()
    with pytest.raises(Refusal):
        h.launch()
    assert h.record() == ("prepared", "unissued", None, None)
    assert h.count("start") == h.count("stop") == 0


@pytest.mark.parametrize(
    "before,after",
    [
        ("Session\\GlobalDLSpeedLimit=5000\n", ""),
        ("Session\\GlobalDLSpeedLimit=5000", "Session\\GlobalDLSpeedLimit=0"),
        ("Session\\AlternativeGlobalDLSpeedLimit=5000\n", ""),
        ("AlternativeGlobalDLSpeedLimit=5000", "AlternativeGlobalDLSpeedLimit=5001"),
    ],
)
def test_launch_refuses_missing_unlimited_or_unequal_global_limits(
    tmp_path: Path, before: str, after: str
) -> None:
    h = Fixture(tmp_path)
    settings = h.settings.read_text()
    assert before in settings
    h.settings.write_text(settings.replace(before, after))
    with pytest.raises(Refusal, match="writer_initial_settings_changed"):
        h.launch()
    assert h.record() == ("prepared", "unissued", None, None)
    assert h.count("start") == 0


@pytest.mark.parametrize("installed", [4_096_000, 51_200_000])
def test_launch_refuses_limits_installed_for_another_ceiling(
    tmp_path: Path, installed: int
) -> None:
    h = Fixture(tmp_path)
    h.settings.write_text(
        client_settings(h.password, secrets.token_bytes(16), installed)
    )
    with pytest.raises(Refusal, match="writer_initial_settings_changed"):
        h.launch()
    assert h.record() == ("prepared", "unissued", None, None)
    assert h.count("start") == 0


@pytest.mark.parametrize("ceiling", [1024, 5_120_001, 2147483647])
def test_launch_accepts_limits_installed_for_the_engine_ceiling(
    tmp_path: Path, ceiling: int
) -> None:
    h = Fixture(tmp_path)
    h.maximum_rate = ceiling
    h.settings.write_text(client_settings(h.password, secrets.token_bytes(16), ceiling))
    assert h.launch().anchor == h.anchor
    assert h.count("start") == 1


@pytest.mark.parametrize("when", ["before", "after"])
def test_uncertain_start_never_replays_or_becomes_exit_proof_even_after_stop(
    tmp_path: Path, when: str
) -> None:
    h = Fixture(tmp_path)
    h.start_failure = when
    with pytest.raises(Refusal, match="synthetic_start_timeout"):
        h.launch()
    assert h.record() == ("fencing", "uncertain", None, None)
    assert h.count("start") == h.count("stop") == 1
    h.service = h.fresh_service()
    with pytest.raises(Refusal, match="writer_launch_unsettled"):
        h.launch()
    with pytest.raises(Refusal, match="writer_launch_unsettled"):
        h.fence()
    assert h.count("start") == 1
    assert h.record()[0:2] == ("fencing", "uncertain")
    with pytest.raises(Refusal, match="writer_exit_unconfirmed"):
        h.service.observe(h.client)


def test_late_daemon_start_after_withdrawal_cannot_be_adopted(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.start_failure = "before"
    with pytest.raises(Refusal):
        h.launch()
    h.running(record_settled=False)  # Delayed effect of the already issued start.
    with pytest.raises(Refusal, match="writer_launch_unsettled"):
        h.launch()
    with pytest.raises(Refusal, match="writer_launch_unsettled"):
        h.fence()
    assert h.record()[0:2] == ("fencing", "uncertain")
    assert h.count("start") == 1


def test_settled_start_recovers_by_observation_without_another_start(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.running(record_settled=False)
    with closing(sqlite3.connect(h.database)) as db:
        db.execute(
            "UPDATE writer_fences SET state='starting',launch_state='settled' WHERE client=?",
            (h.client,),
        )
        db.commit()
    result = h.launch()
    assert result.anchor == h.anchor
    assert h.record() == ("running", "settled", 101, 42)
    assert h.count("start") == h.count("stop") == 0


def test_unsettled_start_remains_blocked_even_if_container_is_currently_running(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.running(record_settled=False)
    with closing(sqlite3.connect(h.database)) as db:
        db.execute(
            "UPDATE writer_fences SET state='starting',launch_state='uncertain' WHERE client=?",
            (h.client,),
        )
        db.commit()
    with pytest.raises(Refusal, match="writer_launch_unsettled"):
        h.launch()
    assert h.count("start") == h.count("stop") == 0


@pytest.mark.parametrize(
    "kind", ["network-policy", "stale-view", "wrong-client", "cancelled"]
)
def test_failed_readiness_withdraws_but_leaves_retirement_explicit(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    if kind == "network-policy":
        h.net.frames[9] = "default via 10.1.0.1 dev eth0"
    elif kind == "stale-view":
        h.after_network = lambda value: replace(value, observed_at_ms=h.now - 5001)
    elif kind == "wrong-client":
        h.after_network = lambda value: replace(
            value, binding=replace(value.binding, client_id="e" * 64)
        )
    else:

        def cancel() -> None:
            raise KeyboardInterrupt

        h.before_network = cancel
    with pytest.raises(KeyboardInterrupt if kind == "cancelled" else Refusal):
        h.launch()
    assert h.record()[0:2] == ("fencing", "settled")
    assert h.count("start") == h.count("stop") == 1
    assert h.fence().anchor == h.anchor
    assert h.record()[0:2] == ("fenced", "settled")


def test_final_permission_callback_cannot_publish_expired_handshake(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.net.profile = replace(h.net.profile, maximum_handshake_age_ms=1000)
    h.net.frames[3] = h.net.peer_key + " 999"

    def cross_boundary(count: int) -> None:
        if count == 5:
            h.now += 1

    h.on_permit = cross_boundary
    with pytest.raises(Refusal, match="writer_network_unconfirmed"):
        h.launch()
    assert h.record()[0:2] == ("fencing", "settled")
    assert h.count("start") == h.count("stop") == 1


def test_running_commit_cannot_publish_a_now_expired_handshake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Fixture(tmp_path)
    h.net.profile = replace(h.net.profile, maximum_handshake_age_ms=1000)
    h.net.frames[3] = h.net.peer_key + " 999"
    original = operator_database

    @contextmanager
    def traced(root: Path) -> Iterator[sqlite3.Connection]:
        with original(root) as db:
            publishing = False

            def trace(statement: str) -> None:
                nonlocal publishing
                if statement.startswith("UPDATE writer_fences SET state='running'"):
                    publishing = True
                elif statement == "COMMIT" and publishing:
                    h.now += 1
                    publishing = False

            db.set_trace_callback(trace)
            yield db

    monkeypatch.setattr(writer, "operator_database", traced)
    with pytest.raises(Refusal, match="writer_network_unconfirmed"):
        h.launch()
    assert h.record() == ("fencing", "settled", 101, 42)
    assert h.count("start") == h.count("stop") == 1


def test_post_readiness_permission_withdrawal_prevents_publication(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)

    def revoke(count: int) -> None:
        if count == 5:
            h.start_allowed = False

    h.on_permit = revoke
    with pytest.raises(Refusal, match="writer_start_unqualified"):
        h.launch()
    assert h.record()[0:2] == ("fencing", "settled")
    assert h.count("stop") == 1


def test_process_exit_during_final_permission_read_cannot_publish_running(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)

    def exit_process(count: int) -> None:
        if count == 5:
            h.view.client_state.update(Status="exited", Running=False, Pid=0)
            h.events(False)

    h.on_permit = exit_process
    with pytest.raises(Refusal, match="writer_not_running"):
        h.launch()
    assert h.record()[0:2] == ("fencing", "settled")
    assert h.count("start") == h.count("stop") == 1


def test_live_lookup_rejects_replaced_process_in_the_same_container(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.launch()
    process = h.view.proc / "101/stat"
    process.write_text(process.read_text().removesuffix("42") + "43")
    with pytest.raises(Refusal, match="writer_process_changed"):
        h.launch()
    assert h.record() == ("running", "settled", 101, 42)
    assert h.count("start") == 1
    assert h.count("stop") == 0


def test_withdrawal_failure_retains_the_launch_uncertainty(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    h.start_failure, h.stop_failure = "after", "before"
    with pytest.raises(Refusal, match="writer_launch_and_withdrawal_unconfirmed"):
        h.launch()
    assert h.record() == ("fencing", "uncertain", None, None)
    assert h.count("start") == 1


def test_old_writer_schema_is_not_adopted_or_upgraded_for_launch(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    with closing(sqlite3.connect(h.database)) as db:
        db.execute("DROP TABLE writer_fences")
        db.execute(
            "CREATE TABLE writer_fences(client TEXT PRIMARY KEY,parent TEXT,anchor TEXT,state TEXT)"
        )
        db.execute(
            "INSERT INTO writer_fences VALUES (?,?,?,'prepared')",
            (h.client, h.path, h.anchor.encode()),
        )
        db.commit()
    before = len(h.calls)
    with pytest.raises(Refusal, match="writer_state_unavailable"):
        h.launch()
    assert len(h.calls) == before
    with closing(sqlite3.connect(h.database)) as db:
        assert "launch_state" not in {
            row[1] for row in db.execute("PRAGMA table_info(writer_fences)")
        }


def test_changed_birth_config_is_not_launched(tmp_path: Path) -> None:
    h = Fixture(tmp_path)
    (h.root / "config").rename(h.root / "untracked-config")
    (h.root / "config").mkdir(mode=0o700)
    with pytest.raises(Refusal, match="writer_config_changed"):
        h.launch()
    assert h.record()[0:2] == ("prepared", "unissued")
    assert not any(
        call[:2] in (["docker", "start"], ["docker", "stop"]) for call in h.calls
    )


def test_guarded_image_launch_binds_actual_profile_and_still_never_replays(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path, guarded=True)
    assert h.anchor.client_image == "sha256:" + "1" * 64
    result = h.launch()
    assert result.anchor == h.anchor
    assert result.network.view.binding == h.view.binding
    assert h.record() == ("running", "settled", 101, 42)
    assert h.launch().anchor == h.anchor
    assert h.count("start") == 1
    with runtime.locked(h.root):
        assert h.service.running_anchor_locked(h.client) == h.anchor


@pytest.mark.parametrize(
    "kind", ["entrypoint", "command", "health", "image", "startup-path"]
)
def test_guarded_preparation_rejects_profile_bypass_before_launch(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path, guarded=True)
    if kind == "entrypoint":
        h.view.client_config["Entrypoint"] = ["/init"]
    elif kind == "command":
        h.view.client_config["Cmd"] = ["/bin/sh"]
    elif kind == "health":
        h.view.client_config["Healthcheck"] = {
            "Test": ["CMD", "/usr/local/bin/client-health-guard"]
        }
    elif kind == "image":
        h.view.client["Image"] = "sha256:" + "3" * 64
    else:
        h.view.client["Path"] = "/init"
    with pytest.raises(Refusal, match="view_guard_container_unqualified"):
        h.prepare()
    assert h.record() == ("prepared", "unissued", None, None)
    assert h.count("start") == 0


@pytest.mark.parametrize("kind", ["exec", "entrypoint", "profile"])
def test_guarded_running_authority_refuses_unsettled_exec_or_startup_drift(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path, guarded=True)
    h.launch()
    if kind == "exec":
        h.view.client["ExecIDs"] = ["a" * 64]
    elif kind == "entrypoint":
        h.view.client_config["Entrypoint"] = ["/init"]
    else:
        h.service = h.fresh_service(
            GuardedClientProfile("sha256:" + "3" * 64, "2" * 64)
        )
    with (
        runtime.locked(h.root),
        pytest.raises(
            Refusal,
            match="writer_exec_unsettled|view_guard_container_unqualified|writer_guard_profile_changed",
        ),
    ):
        h.service.running_anchor_locked(h.client)
    assert h.count("start") == 1


def test_guarded_running_incarnation_composes_actual_writable_network_inspection(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path, guarded=True)
    h.launch()
    # Kernel observations are synthetic; no actual mount or client command is executed.
    mount = h.view.proc / "101/mountinfo"
    mount.write_text(h.view.root_mount + h.view.data_mount.replace(" ro,", " rw,"))
    profile = GuardedClientProfile(h.anchor.client_image, "2" * 64)
    view = writable_inspector(h.view, profile)
    network = WritableNetworkInspector(
        view.observe_locked,
        h.net.expected,
        execute=h.net.exchange,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
    )
    with runtime.locked(h.root):
        anchor = h.service.running_anchor_locked(h.client)
        evidence = network.observe_locked(h.view.binding)
        assert isinstance(evidence, WritableNetworkObservation)
        assert evidence.view.client_start_ticks == 42
        assert anchor == h.anchor
        assert evidence.view.binding == h.view.binding
        assert evidence.view.guard_profile_fingerprint == profile.fingerprint()
        with pytest.raises(Refusal, match="view_payload_not_private_readonly"):
            h.network.observe_locked(h.view.binding)
    assert h.count("start") == 1
