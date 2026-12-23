"""Exercise stopped creation and actual writer handoff with synthetic Docker/proc boundaries."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from retrieval_config import Refusal
from retrieval_creation import (
    ENVIRONMENT,
    LOG_CONFIG,
    TMPFS,
    ClientCreationPlan,
    GuardedClientCreator,
)
from retrieval_view import (
    CLIENT_SECCOMP,
    GuardedClientProfile,
    gateway_namespace_command,
)
from test_retrieval_launch import Fixture as LaunchFixture


class Fixture(LaunchFixture):
    """Keep initialization/files/journal/profile/creation/lifecycle real; double only OS IO."""

    def __init__(self, base: Path) -> None:
        super().__init__(base, guarded=True, prepare=False)
        self.plan = ClientCreationPlan(
            self.view.binding.installation_id,
            self.view.binding.storage_id,
            self.view.gateway_id,
            GuardedClientProfile("sha256:" + "1" * 64, "2" * 64),
            self.path,
            self.path,
        )
        self.present = False
        self.create_allowed = True
        self.create_failure = ""
        self.gateway_reads = 0
        self.gateway_namespace = self.view.binding.namespace_id
        self.deny_after_gateway = False
        self.creation_calls: list[list[str]] = []
        self.after_create: Callable[[], None] = lambda: None
        self.creator = self.fresh_creator()

    def fresh_creator(self) -> GuardedClientCreator:
        return GuardedClientCreator(
            self.root,
            lambda _plan: (
                self.create_allowed
                and not (self.deny_after_gateway and self.gateway_reads >= 2)
            ),
            execute=self.creation_exchange,
            proc=self.view.proc,
            filesystem=lambda _path: os.statvfs_result(
                (4096, 4096, 1024 * 1024, 0, 0, 0, 0, 0, 0, 255)
            ),
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )

    def creation_exchange(self, args: list[str], data: bytes, limit: int) -> bytes:
        assert data == b""
        self.creation_calls.append(args)
        if args[0] == "findmnt":
            return self.view.exchange(args, data, limit)
        if args[:2] == ["docker", "ps"]:
            assert args == [
                "docker",
                "ps",
                "--all",
                "--no-trunc",
                "--filter",
                "name=^/" + str(self.view.client["Name"]).removeprefix("/") + "$",
                "--format",
                "{{.ID}}",
            ]
            return (self.client + "\n").encode() if self.present else b""
        if args[:2] == ["docker", "create"]:
            assert limit == 1024
            assert not self.present
            assert args[-1] == self.plan.profile.image_id
            assert (
                args[args.index("--entrypoint") + 1]
                == "/usr/local/bin/client-quota-guard"
            )
            assert (
                args[args.index("--network") + 1] == "container:" + self.view.gateway_id
            )
            assert args[args.index("--pull") + 1] == "never"
            assert [
                args[i + 1] for i, value in enumerate(args) if value == "--security-opt"
            ] == ["no-new-privileges:true", "seccomp=" + str(CLIENT_SECCOMP)]
            mounts = [args[i + 1] for i, value in enumerate(args) if value == "--mount"]
            assert len(mounts) == 3
            assert (
                f"type=bind,source={self.root}/transfer/downloads,target=/data,bind-propagation=rprivate,readonly"
                in mounts
            )
            if self.create_failure == "before":
                raise Refusal("synthetic_create_uncertain")
            self.present = True
            self.view.client_config["Env"] = [
                key + "=" + value for key, value in ENVIRONMENT.items()
            ]
            self.view.client_host.update(
                Memory=805306368,
                NanoCpus=1_000_000_000,
                PidsLimit=128,
                Tmpfs=TMPFS.copy(),
                LogConfig=LOG_CONFIG,
                AutoRemove=False,
                PublishAllPorts=False,
            )
            self.after_create()
            if self.create_failure == "after":
                raise Refusal("synthetic_create_uncertain")
            if self.create_failure == "invalid-receipt":
                return b"unknown created object\n"
            return (self.client + "\n").encode()
        if args[:2] == ["docker", "exec"]:
            assert args == gateway_namespace_command(self.view.gateway_id)
            return (self.gateway_namespace + "\n").encode()
        assert args[:2] == ["docker", "inspect"]
        if args[2:] == [self.view.gateway_id]:
            self.gateway_reads += 1
            return json.dumps([self.view.gateway]).encode()
        assert args[2:] == [self.client]
        assert self.present
        return json.dumps([self.view.client]).encode()

    def creates(self) -> int:
        return sum(args[:2] == ["docker", "create"] for args in self.creation_calls)


def test_stopped_creation_hands_exact_id_to_real_guarded_writer_before_launch(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    result = h.creator.create(h.plan)
    assert result.client_id == h.client
    assert result.namespace_id == h.view.binding.namespace_id
    assert result.gateway_pid == 201
    assert result.gateway_start_ticks == 42
    assert h.state() is None
    assert h.count("start") == 0
    assert h.view.client_state["Status"] == "created"
    assert h.view.client_state["Pid"] == 0
    h.anchor = h.prepare()
    assert h.anchor.client_id == result.client_id
    assert h.anchor.client_image == h.plan.profile.image_id
    assert h.launch().anchor == h.anchor
    assert h.count("start") == 1
    assert h.creates() == 1


@pytest.mark.parametrize("failure", ["before", "after", "invalid-receipt"])
def test_unknown_creation_never_retries_removes_or_starts(
    tmp_path: Path, failure: str
) -> None:
    h = Fixture(tmp_path)
    h.create_failure = failure
    with pytest.raises(Refusal):
        h.creator.create(h.plan)
    with pytest.raises(Refusal, match="creation_already_attempted"):
        h.creator.create(h.plan)
    if h.present:
        creator = h.fresh_creator()
        with pytest.raises(Refusal, match="creation_name_occupied"):
            creator.create(h.plan)
    assert h.creates() == 1
    assert h.count("start") == 0
    assert h.state() is None
    assert not any(
        args[:2]
        in (
            ["docker", "rm"],
            ["docker", "start"],
            ["docker", "stop"],
            ["docker", "run"],
        )
        for args in h.creation_calls
    )


@pytest.mark.parametrize(
    "kind",
    ["permission", "cache", "queue", "history", "storage", "installation", "profile"],
)
def test_unqualified_fresh_installation_refuses_before_create(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)
    plan = h.plan
    if kind == "permission":
        h.create_allowed = False
    elif kind == "cache":
        (h.root / "transfer/downloads/retained").write_bytes(b"not disposable")
    elif kind == "queue":
        (h.root / "config/qBittorrent/BT_backup").mkdir()
        (h.root / "config/qBittorrent/BT_backup/retained.torrent").write_bytes(
            b"retained"
        )
    elif kind == "history":
        h.anchor = h.prepare()
    elif kind == "storage":
        h.view.host_mount["uuid"] = str(uuid4())
    elif kind == "installation":
        plan = replace(plan, installation_id="0" * 16)
    else:
        plan = replace(plan, profile=GuardedClientProfile("client:latest", "2" * 64))
    with pytest.raises(Refusal):
        h.creator.create(plan)
    assert not h.present
    assert h.creates() == 0


@pytest.mark.parametrize(
    "kind",
    [
        "entrypoint",
        "health",
        "running",
        "readonly",
        "parent",
        "memory",
        "namespace",
        "environment",
        "permission",
        "gateway",
        "gateway-restart",
        "deadline",
    ],
)
def test_post_create_drift_retains_stopped_object_without_authority(
    tmp_path: Path, kind: str
) -> None:
    h = Fixture(tmp_path)

    def mutate() -> None:
        if kind == "entrypoint":
            h.view.client_config["Entrypoint"] = ["/init"]
        elif kind == "health":
            h.view.client_config["Healthcheck"] = {
                "Test": ["CMD", "/usr/local/bin/client-health-guard"]
            }
        elif kind == "running":
            h.view.client_state.update(Status="running", Running=True, Pid=101)
        elif kind == "readonly":
            h.view.client_mounts[0]["RW"] = True
        elif kind == "parent":
            h.view.client_host["CgroupParent"] = "/foreign"
        elif kind == "memory":
            h.view.client_host["Memory"] = 0
        elif kind == "namespace":
            h.view.client_host["NetworkMode"] = "host"
        elif kind == "environment":
            h.view.client_config["Env"] = ["WEBUI_PORT=8080", "WEBUI_PORT=8081"]
        elif kind == "permission":
            h.create_allowed = False
        elif kind == "gateway":
            h.gateway_namespace = "net:[9999]"
        elif kind == "gateway-restart":
            stat = h.view.proc / "201/stat"
            stat.write_text(stat.read_text().replace(" 42", " 43"))
        else:
            h.elapsed = 30

    h.after_create = mutate
    with pytest.raises(Refusal):
        h.creator.create(h.plan)
    assert h.present
    assert h.creates() == 1
    assert h.state() is None
    assert h.count("start") == 0


def test_foreign_gateway_process_membership_refuses_before_create(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    (h.view.proc / "201/cgroup").write_text("0::/foreign/process\n")
    with pytest.raises(Refusal, match="creation_gateway_unqualified"):
        h.creator.create(h.plan)
    assert h.creates() == 0
    assert not h.present


def test_permission_withdrawn_during_final_gateway_read_never_returns_receipt(
    tmp_path: Path,
) -> None:
    h = Fixture(tmp_path)
    h.deny_after_gateway = True
    with pytest.raises(Refusal, match="creation_permission_unavailable"):
        h.creator.create(h.plan)
    assert h.gateway_reads == 2
    assert h.present
    assert h.creates() == 1
    assert h.state() is None
    assert h.count("start") == 0


@pytest.mark.parametrize("answer", ["", "mnt:[7]", "net:[7]\nnet:[8]"])
def test_unclear_gateway_namespace_refuses_before_create(
    tmp_path: Path, answer: str
) -> None:
    h = Fixture(tmp_path)
    h.gateway_namespace = answer
    with pytest.raises(Refusal, match="creation_gateway_unqualified"):
        h.creator.create(h.plan)
    assert not h.present


@pytest.mark.parametrize("name", ["bad,path", "bad path", "bad$path", "bad:path"])
def test_bind_path_cannot_inject_mount_options(tmp_path: Path, name: str) -> None:
    base = tmp_path / name
    base.mkdir()
    h = Fixture(base)
    with pytest.raises(Refusal, match="creation_bind_path_unsupported"):
        h.creator.create(h.plan)
    assert not h.creation_calls
    assert not h.present
