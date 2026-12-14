"""Synthetic kernel/client actor for actual native process signals, IPC and lifecycle tests only."""

from __future__ import annotations

import base64
import json
import os
import signal
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Never
from uuid import uuid4

import local_retrieval as runtime
import pytest
from retrieval_client import Executor
from retrieval_config import Refusal
from retrieval_control import NativeTransferController
from retrieval_dispatch import operator_database
from retrieval_native_service import (
    NativeRuntimeConfiguration,
    compose_native_service,
    run_native_service,
)
from retrieval_native_socket import (
    NativeControlService,
    NativeSocketCredential,
    NativeSourceObservation,
)
from source_pin_fixture import source_pin_fixture
from test_retrieval_authority import AuthorityFixture
from test_retrieval_native_socket import encode, request
from test_retrieval_retirement import Fixture as RetirementFixture
from test_retrieval_retirement import accepted_transfer


def configuration(h: AuthorityFixture, path: Path) -> NativeRuntimeConfiguration:
    return NativeRuntimeConfiguration(
        h.root,
        h.app_database,
        path,
        h.binding,
        h.profile,
        h.net.profile,
        NativeSocketCredential(
            "composed-lifecycle-test", bytes(range(32)), h.now + 60000
        ),
        101,
        1024**3,
        10,
        1000,
        "12345678123442348234123456789abc",
        "a" * 64,
        4096,
        100,
    )


def composed(
    h: AuthorityFixture,
    config: NativeRuntimeConfiguration,
    http: Executor | None = None,
    observe: bool = False,
) -> NativeControlService:
    def exchange(args: list[str], data: bytes, limit: int) -> bytes:
        if args[0] == "findmnt":
            target = h.exchange if "--target" in args else h.view.exchange
            return target(args, data, limit)
        if args[:2] == ["docker", "inspect"]:
            target = h.exchange if len(args) == 3 else h.view.exchange
            return target(args, data, limit)
        if args[:2] == ["docker", "info"] or args[:2] == ["docker", "stop"]:
            return h.exchange(args, data, limit)
        if args[-1] in (
            "/usr/local/bin/client-quota-read",
            "/usr/local/bin/client-quota-readonly",
        ):
            return h.kernel.exchange(
                [*args[:-1], "/usr/local/bin/client-quota-read"], data, limit
            )
        if args[-1] == "/usr/local/bin/client-view-promote":
            h.promotions.append(data)
            return h.promote(args, data, limit)
        if args[-1] == "/usr/local/bin/client-http-guard":
            return (http or h.http)(args, data, limit)
        return h.net.exchange(args, data, limit)

    return compose_native_service(
        config,
        h.enforcement,
        source_observer=(
            lambda: NativeSourceObservation(
                "http://127.0.0.1:19696",
                "a" * 64,
                "sha256:" + "b" * 64,
                "net:[1234]",
                "e" * 64,
                2097152,
                65536,
                h.now,
            )
        )
        if observe
        else None,
        execute=exchange,
        proc=h.view.proc,
        cgroups=h.cgroups,
        descriptor_stat=h.kernel_stat,
        view_stat=h.view.view_stat,
        filesystem=h.reader._filesystem,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
        sleep=h.sleep,
    )


def retired_actor(state: Path, path: Path) -> None:
    h = RetirementFixture(state)
    d = accepted_transfer(h)
    binding = h.view.binding
    source, database = source_pin_fixture(h.root, binding, d, lambda: h.now)
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("DELETE FROM retrieval_cache_pins")
        db.execute(
            "INSERT INTO retrieval_cache_eviction(id,token,generation_id,reason) VALUES (1,?,?,'unplayed_prefetch')",
            (str(uuid4()), d.generation_id),
        )
    quarantine = state / "quarantine"
    quarantine.mkdir(mode=0o700)
    (quarantine / "pending").mkdir(mode=0o700)
    h.retire()
    h.finality.archive_cache_transfer(
        binding,
        d,
        permit_eviction=lambda selected, dest: (selected, dest) == (binding, d),
    )

    def forbidden(*args: object) -> Never:
        raise AssertionError

    controller = NativeTransferController(
        h.root,
        forbidden,
        forbidden,
        forbidden,
        source=source,
    )
    service = NativeControlService(
        controller,
        NativeSocketCredential(
            "cache-retirement-test", bytes(range(32)), h.now + 60000
        ),
        h.service,
        now=lambda: h.now,
    )

    def ready() -> None:
        message = request(SimpleNamespace(binding=binding, destination=d, now=h.now))
        print(
            json.dumps(
                {
                    "socket": str(path),
                    "request": base64.b64encode(encode(message)).decode(),
                    "applicationDatabase": str(database),
                    "quarantine": str(quarantine),
                    "payload": str(h.root / "downloads" / d.generation_id / "payload"),
                }
            ),
            flush=True,
        )

    run_native_service(service, path, on_ready=ready)


def main() -> None:
    mode = sys.argv[1]
    with (
        tempfile.TemporaryDirectory(prefix="pctv-svc-") as temporary,
        pytest.MonkeyPatch.context() as monkeypatch,
    ):
        folder = Path(temporary)
        state = folder / "state"
        state.mkdir(mode=0o700)
        if mode == "retirement":
            retired_actor(state, folder / "control.sock")
            return
        h = AuthorityFixture(state, monkeypatch)
        if mode == "startup":
            with runtime.locked(h.root), operator_database(h.root) as db, db:
                db.execute("DELETE FROM relocations")
                db.execute("DELETE FROM dispatches")
            h.info.clear()
        if mode in ("drain", "inventory"):
            h.composed_promotion.promote(h.binding, h.destination)
        armed, blocked = False, False

        def http(args: list[str], data: bytes, limit: int) -> bytes:
            nonlocal blocked
            if mode == "drain" and armed and not blocked:
                blocked = True
                print(json.dumps({"event": "operation-entered"}), flush=True)
                if sys.stdin.readline() != "release\n":
                    raise Refusal("synthetic_release_missing")
            return h.http(args, data, limit)

        path = folder / "control.sock"
        monkeypatch.setattr(
            "retrieval_native_service.observe_native_lifetime",
            lambda *args, **kwargs: "a" * 64,
        )
        endpoint = composed(
            h, configuration(h, path), http=http, observe=mode == "startup"
        )
        if mode == "stale":
            path.write_text("retained")
        if mode == "startup-failure":
            mount = h.view.proc / "101/mountinfo"
            mount.write_text(mount.read_text().replace(" ro,", " rw,"))
        if mode == "withdrawal-failure":
            h.stop_failure = "before"
        before = {
            number: signal.getsignal(number)
            for number in (signal.SIGTERM, signal.SIGINT)
        }

        signalled = False

        def terminate_during_inspection(_count: int) -> None:
            nonlocal signalled
            if not signalled:
                signalled = True
                os.kill(os.getpid(), signal.SIGTERM)

        if mode == "startup-signal":
            h.on_inspect = terminate_during_inspection

        def ready() -> None:
            nonlocal armed
            armed = True
            message = request(h)
            print(
                json.dumps(
                    {
                        "event": "ready",
                        "socket": str(path),
                        "request": base64.b64encode(encode(message)).decode(),
                        "request_id": message["requestId"],
                    }
                ),
                flush=True,
            )
            if mode == "supervision-signal":
                h.on_inspect = terminate_during_inspection
            elif mode == "supervision-failure":
                mount = h.view.proc / "101/mountinfo"
                mount.write_text(mount.read_text().replace(" ro,", " rw,"))
            elif mode == "ready-failure":
                raise RuntimeError("synthetic_ready_failure")

        result = "stopped"
        try:
            run_native_service(endpoint, path, on_ready=ready)
        except Refusal as error:
            result = str(error)
        except RuntimeError as error:
            if str(error) != "synthetic_ready_failure":
                raise
            result = str(error)
        with closing(sqlite3.connect(h.app_database)) as db:
            retained = db.execute(
                "SELECT count(*) FROM retrieval_cache_writers"
            ).fetchone()[0]
        print(
            json.dumps(
                {
                    "event": "result",
                    "result": result,
                    "writer_state": h.state(),
                    "socket_exists": path.exists(),
                    "retained_socket": path.read_text() if mode == "stale" else None,
                    "handlers_restored": all(
                        signal.getsignal(number) == old
                        for number, old in before.items()
                    ),
                    "starts": h.count("start"),
                    "stops": h.count("stop"),
                    "retained_application_writers": retained,
                }
            ),
            flush=True,
        )
        if result != "stopped":
            raise SystemExit(2)


if __name__ == "__main__":
    main()
