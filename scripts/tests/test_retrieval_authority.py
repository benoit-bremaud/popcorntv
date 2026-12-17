"""Compose actual native authority/readers/journals; only independent policy and OS/HTTP edges are synthetic."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import local_retrieval as runtime
import pytest
from retrieval_authority import NativeAuthorityProvider, NativeEnforcementObservation
from retrieval_config import Refusal
from retrieval_control import NativeTransferController
from retrieval_dispatch import DispatchBinding, operator_database
from retrieval_native_socket import NativeSourceObservation
from retrieval_promotion import MountPromotionController
from retrieval_rate_grant import NativeRateGrantInspector
from retrieval_readonly_runtime import ReadonlyRuntimeInspector
from retrieval_registration import StoppedRegistrationController
from retrieval_relocation import RelocationDestination
from retrieval_runtime import ReadonlyPreparationInspector
from test_retrieval_writable_runtime import Fixture, Kernel


class AuthorityFixture(Fixture):
    """Independent physical/all-writer/lifetime qualification is a required mocked boundary, never fixture-derived."""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(base, promoted=False)
        self.kernel = Kernel(self, monkeypatch)
        self.readonly_runtime = ReadonlyRuntimeInspector(
            self.service,
            self.view.inspector,
            self.binding,
            self.profile,
            self.net.expected,
            execute=self.net.exchange,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )

        def quota(args: list[str], data: bytes, limit: int) -> bytes:
            assert args[-1] == "/usr/local/bin/client-quota-readonly"
            return self.kernel.exchange(
                [*args[:-1], "/usr/local/bin/client-quota-read"], data, limit
            )

        self.preparation = ReadonlyPreparationInspector(
            self.readonly_runtime,
            self.source,
            101,
            owner_limit_bytes=1024**3,
            minimum_inodes=10,
            execute=quota,
            filesystem=self.reader._filesystem,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )
        self.change = ""
        self.proxy: NativeSourceObservation | None = None
        self.proxy_inspections = 0
        self.provider = NativeAuthorityProvider(
            self.readonly_runtime,
            self.preparation,
            self.reader,
            self.enforcement,
            1000,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )
        stopped = StoppedRegistrationController(
            self.root,
            self.provider.registration,
            self.provider.password,
            execute=self.http,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )
        self.promotions: list[bytes] = []

        def promote(args: list[str], data: bytes, limit: int) -> bytes:
            self.promotions.append(data)
            with pytest.raises(Refusal):
                self.readonly_runtime.observe_locked(self.client)
            return self.promote(args, data, limit)

        self.composed_promotion = MountPromotionController(
            self.root,
            self.provider.promotion,
            self.view.inspector.observe_locked,
            self.writable.observe_locked,
            stopped,
            self.provider.permit_preparation,
            source=self.source,
            execute=promote,
            now=lambda: self.now,
            monotonic=lambda: self.elapsed,
        )

    def install_proxy(self) -> None:
        self.proxy = NativeSourceObservation(
            "http://127.0.0.1:19696",
            "a" * 64,
            "sha256:" + "b" * 64,
            self.binding.namespace_id,
            "e" * 64,
            2097152,
            65536,
            self.now,
        )
        self.view.write_proc(301, self.proxy.container_id, self.view.root_mount)
        base = self.view.proc / "301"
        (base / "net").mkdir()
        (base / "fd").mkdir()
        (base / "fd/4").symlink_to("socket:[12345]")
        (base / "net/tcp").write_text(
            "sl local_address rem_address st\n"
            f"0: 0100007F:{19696:04X} 00000000:0000 0A 0:0 00:0 0 1000 0 12345\n"
        )

    def inspect_proxy(self, args: list[str], data: bytes, limit: int) -> bytes:
        assert self.proxy is not None
        assert args[:5] == ["docker", "inspect", "--type", "container", "--format"]
        assert args[-1] == self.proxy.container_id and not data and limit == 1024
        self.proxy_inspections += 1
        state = "paused" if self.change == "paused" else "running"
        started = (
            "second"
            if self.change == "restart" and self.proxy_inspections == 2
            else "first"
        )
        gateway = "0" * 64 if self.change == "gateway" else self.view.gateway_id
        image = "wrong" if self.change == "image" else self.proxy.image_id
        return f"{self.proxy.container_id} {image} {state} 301 {started} container:{gateway}\n".encode()

    def enforcement(
        self, binding: DispatchBinding, destination: RelocationDestination | None
    ) -> NativeEnforcementObservation:
        assert binding == self.binding
        assert destination is None or destination == self.destination
        info = (self.root / "transfer/downloads").stat()
        proof = NativeEnforcementObservation(
            self.now,
            self.service.running_incarnation_locked(self.client),
            self.profile,
            info.st_dev,
            info.st_ino,
            101,
            True,
            True,
            True,
            True,
            True,
            source=self.proxy,
        )
        if self.change in (
            "physical_quota_qualified",
            "all_writers_guarded",
            "lifetime_qualified",
            "source_policy_enforced",
            "rate_policy_enforced",
        ):
            proof = replace(
                proof,
                physical_quota_qualified=self.change != "physical_quota_qualified",
                all_writers_guarded=self.change != "all_writers_guarded",
                lifetime_qualified=self.change != "lifetime_qualified",
                source_policy_enforced=self.change != "source_policy_enforced",
                rate_policy_enforced=self.change != "rate_policy_enforced",
            )
        elif self.change == "writer":
            proof = replace(
                proof,
                writer=replace(proof.writer, start_ticks=proof.writer.start_ticks + 1),
            )
        elif self.change == "future":
            proof = replace(proof, observed_at_ms=self.now + 1)
        elif self.change == "project":
            proof = replace(proof, project_id=102)
        elif self.change == "profile":
            proof = replace(
                proof, profile=replace(proof.profile, qualification_digest="f" * 64)
            )
        elif self.change == "root":
            proof = replace(proof, root_inode=proof.root_inode + 1)
        elif self.change == "stale":
            proof = replace(proof, observed_at_ms=self.now - 5001)
        elif self.change == "deadline":
            self.elapsed = 5.0
        return proof


def test_first_promotion_uses_real_pre_and_post_intent_measurements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    with runtime.locked(h.root):
        registered = h.provider.registration(h.binding)
    assert registered.payload_writes_blocked is True and registered.other_jobs == ()
    promoted = h.composed_promotion.promote(h.binding, h.destination)
    assert promoted.guard_profile_fingerprint == h.profile.fingerprint()
    assert len(h.promotions) == 1 and h.kernel.reads >= 4
    h.composed_promotion.promote(h.binding, h.destination)
    assert len(h.promotions) == 1
    control = NativeTransferController(
        h.root,
        h.provider.control,
        h.provider.password,
        h.provider.permit_control,
        source=h.source,
        runtime_inspector=h.reader,
        grants=NativeRateGrantInspector(h.source, 1000, now=lambda: h.now),
        execute=h.http,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
    )
    assert control.observe(h.binding, h.destination)
    with runtime.locked(h.root), operator_database(h.root) as db:
        db.execute("UPDATE promotions SET state='started'")
    with runtime.locked(h.root):
        with pytest.raises(Refusal, match="runtime_promotion_unqualified"):
            h.reader.observe_locked(h.binding, h.destination)
        assert (
            h.reader.observe_preparation_locked(
                h.binding, h.destination
            ).inspection_only
            is True
        )
    with pytest.raises(Refusal, match="promotion_recovery_required"):
        h.composed_promotion.promote(h.binding, h.destination)
    assert len(h.promotions) == 1


@pytest.mark.parametrize(
    "kind",
    [
        "physical_quota_qualified",
        "all_writers_guarded",
        "lifetime_qualified",
        "source_policy_enforced",
        "rate_policy_enforced",
        "writer",
        "future",
        "project",
        "profile",
        "root",
        "stale",
        "deadline",
    ],
)
def test_missing_or_drifting_independent_qualification_never_promotes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    h.change = kind
    with pytest.raises(Refusal):
        h.composed_promotion.promote(h.binding, h.destination)
    assert h.promotions == []
    with closing(sqlite3.connect(h.database)) as db, db:
        assert db.execute("SELECT count(*) FROM promotions").fetchone() == (0,)


@pytest.mark.parametrize(
    "kind",
    [
        "credentials",
        "password",
        "foreign-job",
        "unbacked-retirement",
        "pending-job",
        "writer-barrier",
    ],
)
def test_actual_files_and_inventory_are_required_before_native_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    if kind == "credentials":
        path = h.root / "credential.json"
        metadata = json.loads(path.read_text())
        metadata["expires_at"] = "2000-01-01T00:00:00+00:00"
        path.write_text(json.dumps(metadata))
    elif kind == "password":
        (h.root / "password").write_text("")
    elif kind == "writer-barrier":
        with closing(sqlite3.connect(h.app_database)) as db, db:
            db.execute("DELETE FROM retrieval_cache_writers")
    else:
        other = replace(
            h.binding,
            attempt_id=str(uuid4()),
            reference="f" * 40,
            client_id="f" * 64
            if kind in ("foreign-job", "unbacked-retirement")
            else h.client,
        )
        with runtime.locked(h.root), operator_database(h.root) as db:
            db.execute(
                "INSERT INTO dispatches(attempt,binding,state) VALUES (?,?,'started')",
                (other.attempt_id, other.encode()),
            )
            if kind == "unbacked-retirement":
                db.execute(
                    "INSERT INTO provider_retirements(client,anchor,binding,state) VALUES (?,?,?,'complete')",
                    (other.client_id, h.anchor.encode(), other.encode()),
                )
    with pytest.raises(Refusal):
        if kind == "writer-barrier":
            h.composed_promotion.promote(h.binding, h.destination)
        else:
            with runtime.locked(h.root):
                h.provider.registration(h.binding)
    assert h.promotions == []


def test_composed_authenticated_service_crosses_cold_readonly_to_writable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from retrieval_authority import create_native_control_service
    from retrieval_native_socket import NativeSocketCredential
    from test_retrieval_native_socket import decode, encode, mac

    h = AuthorityFixture(tmp_path, monkeypatch)

    def promote(args: list[str], data: bytes, limit: int) -> bytes:
        h.promotions.append(data)
        return h.promote(args, data, limit)

    service = create_native_control_service(
        h.provider,
        NativeSocketCredential("composed-test", bytes(range(32)), h.now + 60000),
        execute=h.http,
        promotion_execute=promote,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
        sleep=h.sleep,
    )
    assert service.supervise() is True
    b, d = h.binding, h.destination
    for operation in ("relocate", "promote", "relocate", "promote"):
        identity = str(uuid4())
        value = {
            "binding": {
                "attemptId": b.attempt_id,
                "backend": "qbittorrent",
                "expectedBytes": b.expected_bytes,
                "generationId": d.generation_id,
                "layoutFingerprint": b.layout_fingerprint,
                "sourceId": b.source_id,
                "upstreamReference": b.reference,
            },
            "client": {
                "clientId": b.client_id,
                "installationId": b.installation_id,
                "namespaceId": b.namespace_id,
                "storageId": b.storage_id,
            },
            "destination": {
                "device": str(d.device),
                "directoryInode": str(d.directory_inode),
                "inode": str(d.inode),
            },
            "issuedAtMs": h.now,
            "validUntilMs": h.now + 5000,
            "operation": operation,
            "rate": None,
            "requestId": identity,
            "version": 3,
        }
        raw = encode(value)
        result = decode(service.exchange(raw, mac(raw)), identity, 3)
        assert result["kind"] == "preparation"
    assert len(h.promotions) == 1
    assert service.supervise() is True
    h.change = "lifetime_qualified"
    assert service.supervise() is False
    assert h.count("stop") == 1


def test_known_other_job_is_derived_from_actual_native_and_application_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    selected = replace(h.binding, attempt_id=str(uuid4()), reference="f" * 40)
    provider = NativeAuthorityProvider(
        h.readonly_runtime,
        h.preparation,
        h.reader,
        lambda _binding, _destination: h.enforcement(h.binding, None),
        1000,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
    )
    with runtime.locked(h.root):
        proof = provider.registration(selected)
    assert len(proof.other_jobs) == 1
    assert (
        proof.other_jobs[0].reference,
        proof.other_jobs[0].attempt_id,
        proof.other_jobs[0].directory_id,
    ) == (h.binding.reference, h.binding.attempt_id, h.destination.generation_id)
    with closing(sqlite3.connect(h.app_database)) as db, db:
        db.execute("DELETE FROM retrieval_cache_writers")
    with runtime.locked(h.root), pytest.raises(Refusal):
        provider.registration(selected)


def test_native_factory_has_no_missing_enforcement_or_rate_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from collections.abc import Callable
    from typing import cast

    h = AuthorityFixture(tmp_path, monkeypatch)
    with pytest.raises(Refusal, match="native_authority_configuration"):
        NativeAuthorityProvider(
            h.readonly_runtime,
            h.preparation,
            h.reader,
            cast(
                Callable[
                    [DispatchBinding, RelocationDestination | None],
                    NativeEnforcementObservation,
                ],
                None,
            ),
            1000,
        )
    with pytest.raises(Refusal, match="native_authority_configuration"):
        NativeAuthorityProvider(
            h.readonly_runtime, h.preparation, h.reader, h.enforcement, 0
        )


@pytest.mark.parametrize(
    "kind",
    [
        "attempt",
        "binding",
        "installation",
        "unallocated",
        "destination",
        "canonical",
        "budget",
    ],
)
def test_inconsistent_native_history_never_becomes_a_known_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    selected = replace(h.binding, attempt_id=str(uuid4()), reference="f" * 40)
    provider = NativeAuthorityProvider(
        h.readonly_runtime,
        h.preparation,
        h.reader,
        lambda _binding, _destination: h.enforcement(h.binding, None),
        1000,
        now=lambda: h.now,
        monotonic=lambda: h.elapsed,
    )
    with runtime.locked(h.root), operator_database(h.root) as db:
        if kind == "attempt":
            db.execute("UPDATE dispatches SET attempt=?", (str(uuid4()),))
        elif kind == "binding":
            changed = replace(h.binding, reference="e" * 40)
            db.execute("UPDATE dispatches SET binding=?", (changed.encode(),))
            selected = h.binding
        elif kind == "installation":
            changed = replace(h.binding, installation_id="f" * 16)
            db.execute("UPDATE dispatches SET binding=?", (changed.encode(),))
        elif kind == "unallocated":
            db.execute("DELETE FROM relocations")
        elif kind == "destination":
            db.execute("UPDATE relocations SET destination='{}'")
        elif kind == "canonical":
            db.execute("UPDATE relocations SET destination=destination || ' '")
        else:
            for i in range(130):
                changed = replace(
                    h.binding, attempt_id=str(uuid4()), reference=f"{i:040x}"
                )
                db.execute(
                    "INSERT INTO dispatches(attempt,binding,state) VALUES (?,?,'complete')",
                    (changed.attempt_id, changed.encode()),
                )
    with runtime.locked(h.root), pytest.raises(Refusal):
        provider.registration(selected)


def test_exact_completed_retirement_excludes_only_its_original_foreign_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    old = replace(
        h.binding, attempt_id=str(uuid4()), client_id="f" * 64, reference="f" * 40
    )
    parent = "/pctv-writer-" + old.installation_id + "-" + str(uuid4())
    anchor = replace(
        h.anchor, client_id=old.client_id, cgroup_path=parent, cgroup_parent=parent
    )
    with runtime.locked(h.root), operator_database(h.root) as db:
        # Seed historical receipts; the producer's actual object retirement is tested separately.
        db.execute(
            "INSERT INTO dispatches(attempt,binding,state) VALUES (?,?,'complete')",
            (old.attempt_id, old.encode()),
        )
        db.execute(
            "INSERT INTO writer_fences(client,parent,anchor,state,launch_state,launch_pid,launch_ticks,removal_requested_ns,removal_daemon_id,removal_daemon_version,removal_fingerprint,removal_evidence) VALUES (?,?,?,'retired','settled',303,42,1,'test-daemon','synthetic-1',?,'foreground')",
            (old.client_id, parent, anchor.encode(), "f" * 64),
        )
        db.execute(
            "INSERT INTO provider_retirements(client,anchor,binding,state) VALUES (?,?,?,'complete')",
            (old.client_id, anchor.encode(), old.encode()),
        )
    with runtime.locked(h.root):
        assert h.provider.registration(h.binding).other_jobs == ()
    with runtime.locked(h.root), operator_database(h.root) as db:
        db.execute("UPDATE provider_retirements SET binding=?", (h.binding.encode(),))
    with (
        runtime.locked(h.root),
        pytest.raises(Refusal, match="native_authority_foreign_writer"),
    ):
        h.provider.registration(h.binding)


def test_completed_promotion_never_substitutes_for_a_live_operation_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    h.composed_promotion.promote(h.binding, h.destination)
    with closing(sqlite3.connect(h.app_database)) as db, db:
        db.execute("DELETE FROM retrieval_cache_pins")
    with (
        runtime.locked(h.root),
        pytest.raises(Refusal, match="native_authority_pin_unavailable"),
    ):
        h.provider.promotion(h.binding, h.destination)
    assert len(h.promotions) == 1


def test_foreign_inspection_identity_and_malformed_credentials_refuse_categorically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    selected = replace(h.binding, namespace_id="net:[999999]")
    with (
        runtime.locked(h.root),
        pytest.raises(Refusal, match="native_authority_identity_changed"),
    ):
        h.provider.registration(selected)
    (h.root / "credential.json").write_text("{")
    with (
        runtime.locked(h.root),
        pytest.raises(Refusal, match="^native_authority_credentials_unavailable$"),
    ):
        h.provider.registration(h.binding)


def test_source_uses_oldest_independent_measurement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    h.install_proxy()
    assert h.proxy is not None
    h.proxy = replace(h.proxy, observed_at_ms=h.now - 5000)
    assert h.provider.observe_source(h.inspect_proxy, h.view.proc) == h.proxy
    assert h.proxy_inspections == 2


@pytest.mark.parametrize(
    "change",
    [
        "absent",
        "stale_proxy",
        "source_policy_enforced",
        "rate_policy_enforced",
        "gateway",
        "paused",
        "restart",
        "image",
        "namespace",
        "membership",
        "wrong_client",
        "foreign_origin",
        "rate",
        "deadline",
    ],
)
def test_source_refuses_unqualified_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    h.change = change
    if change != "absent":
        h.install_proxy()
        assert h.proxy is not None
        if change == "stale_proxy":
            h.proxy = replace(h.proxy, observed_at_ms=h.now - 5001)
        elif change == "wrong_client":
            h.proxy = replace(h.proxy, container_id=h.binding.client_id)
        elif change == "foreign_origin":
            h.proxy = replace(h.proxy, origin="http://example.org:9696")
        elif change == "rate":
            h.proxy = replace(h.proxy, maximum_bytes_per_second=0)
        elif change == "namespace":
            link = h.view.proc / "301/ns/net"
            link.unlink()
            link.symlink_to("net:[9999]")
        elif change == "membership":
            (h.view.proc / "301/cgroup").write_text("0::/other.scope\n")
    with pytest.raises(Refusal):
        h.provider.observe_source(h.inspect_proxy, h.view.proc)


@pytest.mark.parametrize(
    "change", ["wrong_owner", "duplicate", "wildcard", "connected", "port", "truncated"]
)
def test_proxy_requires_its_own_loopback_listener(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    h = AuthorityFixture(tmp_path, monkeypatch)
    h.install_proxy()
    tcp = h.view.proc / "301/net/tcp"
    raw = tcp.read_text()
    tcp.write_text(
        {
            "wrong_owner": raw.replace("12345", "54321"),
            "duplicate": raw + raw.splitlines(keepends=True)[1],
            "wildcard": raw.replace("0100007F", "00000000"),
            "connected": raw.replace(" 0A ", " 01 "),
            "port": raw.replace(f":{19696:04X}", ":0001"),
            "truncated": raw[:35],
        }[change]
    )
    with pytest.raises(Refusal, match="native_source_listener"):
        h.provider.observe_source(h.inspect_proxy, h.view.proc)
