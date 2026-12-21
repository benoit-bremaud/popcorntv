"""Seed the real application migrations and cache identity for native source inspection tests."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from retrieval_dispatch import DispatchBinding
from retrieval_relocation import RelocationDestination
from retrieval_source_pin import SourcePinInspector, descriptor_birth_ns


def source_pin_fixture(
    root: Path,
    binding: DispatchBinding,
    destination: RelocationDestination,
    now: Callable[[], int],
) -> tuple[SourcePinInspector, Path]:
    """Reuse actual SQL migrations, retained payload and original native binding; no domain doubles."""
    state = root.parent / "application-state"
    state.mkdir(mode=0o700)
    database = state / "state.db"
    folder = root / "transfer/downloads" / destination.generation_id
    payload = folder / "payload"
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with payload.open("rb") as file:
            info = os.fstat(file.fileno())
            identity = json.dumps(
                {
                    "device": str(info.st_dev),
                    "inode": str(info.st_ino),
                    "birthtimeNs": str(descriptor_birth_ns(file.fileno())),
                    "directoryInode": str(os.fstat(directory).st_ino),
                    "directoryBirthtimeNs": str(descriptor_birth_ns(directory)),
                }
            )
    finally:
        os.close(directory)
    epoch, pin, demand, target = (str(uuid4()) for _ in range(4))
    with closing(sqlite3.connect(database)) as db:
        migrations = Path(__file__).resolve().parents[2] / "apps/server/drizzle"
        for path in sorted(migrations.glob("*.sql")):
            db.executescript(path.read_text())
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute(
            "INSERT INTO preparation_demands(id,kind,tmdb_id,created_at) VALUES (?,'movie',1,'2026-12-12')",
            (demand,),
        )
        db.execute(
            "INSERT INTO preparation_targets(id,demand_id,kind,tmdb_id,season,episode,created_at) VALUES (?,?,'movie',1,-1,-1,'2026-12-12')",
            (target, demand),
        )
        db.execute(
            "INSERT INTO preparation_attempts(id,target_id,backend,state,upstream_reference,created_at,updated_at) VALUES (?,?,'qbittorrent','accepted',?,'2026-12-12','2026-12-12')",
            (binding.attempt_id, target, binding.reference),
        )
        db.execute(
            "INSERT INTO retrieval_registrations(attempt_id,reference,source_id,source_name,expected_bytes,layout_fingerprint,installation_id,client_id,namespace_id,storage_id,dispatched_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                binding.attempt_id,
                binding.reference,
                binding.source_id,
                binding.source_name,
                binding.expected_bytes,
                binding.layout_fingerprint,
                binding.installation_id,
                binding.client_id,
                binding.namespace_id,
                binding.storage_id,
                now(),
            ),
        )
        db.execute(
            "INSERT INTO retrieval_cache_runtime(id,epoch) VALUES (1,?)", (epoch,)
        )
        db.execute(
            "INSERT INTO retrieval_cache_generations(id,attempt_id,backend,upstream_reference,source_id,layout_fingerprint,expected_bytes,reserved_bytes,cache_object,reconciled_epoch,last_opened_at,priority) VALUES (?,?,'qbittorrent',?,?,?,?,?,?,?,?,0)",
            (
                destination.generation_id,
                binding.attempt_id,
                binding.reference,
                binding.source_id,
                binding.layout_fingerprint,
                binding.expected_bytes,
                binding.expected_bytes,
                identity,
                epoch,
                now(),
            ),
        )
        db.execute(
            "INSERT INTO retrieval_cache_pins(token,generation_id) VALUES (?,?)",
            (pin, destination.generation_id),
        )
        db.execute(
            "INSERT INTO retrieval_cache_writers(generation_id,token) VALUES (?,?)",
            (destination.generation_id, str(uuid4())),
        )
        db.commit()
    database.chmod(0o600)
    return SourcePinInspector(root, database, now=now, monotonic=lambda: 0.0), database
