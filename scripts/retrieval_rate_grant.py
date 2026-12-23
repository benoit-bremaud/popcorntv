"""Read finite application scheduling authority without replacing native physical or VPN gates."""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from retrieval_config import Refusal
from retrieval_dispatch import DispatchBinding
from retrieval_registration import _uuid
from retrieval_relocation import RelocationDestination
from retrieval_source_pin import (
    FILE,
    LEDGER_WAIT,
    SourcePinInspector,
    SourcePinObservation,
    _directory,
    _private,
)


@dataclass(frozen=True, repr=False)
class RateGrantObservation:
    """Scheduling rates only; zero means no current start/rate authorization."""

    source: SourcePinObservation
    maximum_rate: int
    wanted_rate: int


class NativeRateGrantInspector:
    """Re-read the actual private WAL-aware grant ledger around concrete source inspection."""

    def __init__(
        self,
        source: SourcePinInspector,
        maximum_rate: int,
        *,
        now: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if (
            not isinstance(source, SourcePinInspector)
            or type(maximum_rate) is not int
            or not 1 <= maximum_rate <= 2147483647
        ):
            raise Refusal("rate_grant_configuration")
        self._source, self._maximum, self._now, self._clock = (
            source,
            maximum_rate,
            now,
            monotonic,
        )
        self._pid = os.getpid()

    @property
    def source_inspector(self) -> SourcePinInspector:
        return self._source

    @property
    def installation_root(self) -> Path:
        return self._source.installation_root

    def _read(
        self,
        binding: DispatchBinding,
        destination: RelocationDestination,
        epoch: str,
        deadline: float,
    ) -> tuple[int, int]:
        path = self._source.application_database
        with _directory(path.parent) as parent:
            _private(os.fstat(parent), True)
            fd = os.open(path.name, FILE, dir_fd=parent)
            try:
                original = os.fstat(fd)
                _private(original, False)
                if path.parent.resolve() != path.parent:
                    raise Refusal("rate_grant_database_changed")
                with closing(
                    sqlite3.connect(
                        path.as_uri() + "?mode=ro",
                        uri=True,
                        timeout=LEDGER_WAIT,
                        isolation_level=None,
                    )
                ) as db:
                    db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 64 * 1024)
                    db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 16 * 1024)
                    steps = 0

                    def bounded() -> int:
                        nonlocal steps
                        steps += 1
                        return int(steps > 500 or self._clock() >= deadline)

                    db.set_progress_handler(bounded, 1000)
                    db.execute("PRAGMA query_only=ON")
                    db.execute("PRAGMA trusted_schema=OFF")
                    db.execute("PRAGMA mmap_size=0")
                    db.execute("BEGIN")
                    target = db.execute(
                        "SELECT a.target_id FROM retrieval_cache_generations g JOIN preparation_attempts a ON a.id=g.attempt_id WHERE g.id=? AND g.attempt_id=?",
                        (destination.generation_id, binding.attempt_id),
                    ).fetchone()
                    rows = db.execute(
                        "SELECT generation_id,target_id,epoch,token,issued_at_ms,expires_at_ms,maximum_rate,wanted_rate,state FROM retrieval_rate_grants ORDER BY generation_id LIMIT 513"
                    ).fetchall()
                    if target is None or len(rows) > 512:
                        raise Refusal("rate_grant_inventory")
                    stamp = self._now()
                    if type(stamp) is not int or not 0 <= stamp <= 9007199254740991:
                        raise Refusal("rate_grant_clock")
                    total = 0
                    selected: tuple[int, int] = (0, 0)
                    for row in rows:
                        for item in row[:4]:
                            _uuid(item)
                        issued, expiry, maximum, wanted, state = row[4:]
                        if (
                            any(
                                type(item) is not int
                                for item in (issued, expiry, maximum, wanted)
                            )
                            or not 0 <= issued <= stamp < 9007199254740991
                            or not issued
                            < expiry
                            <= min(issued + 30_000, 9007199254740991)
                            or not 0 <= wanted <= maximum <= 2147483647
                            or state not in ("pending", "confirmed")
                            or (state == "confirmed" and maximum != wanted)
                        ):
                            raise Refusal("rate_grant_invalid")
                        total += maximum
                        if row[0] == destination.generation_id:
                            if row[1] != target[0]:
                                raise Refusal("rate_grant_binding_changed")
                            # After a server restart, the earlier grant only bounds what already
                            # runs, until its own expiry. It never permits a start or a new rate.
                            if stamp < expiry:
                                selected = maximum, wanted if row[2] == epoch else 0
                    if total > self._maximum:
                        raise Refusal("rate_grant_budget")
                current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                _private(current, False)
                if (current.st_dev, current.st_ino) != (
                    original.st_dev,
                    original.st_ino,
                ) or self._clock() >= deadline:
                    raise Refusal("rate_grant_database_changed")
                return selected
            finally:
                os.close(fd)

    def observe_locked(
        self, binding: DispatchBinding, destination: RelocationDestination
    ) -> RateGrantObservation:
        """Use under the native lifecycle lock; missing/expired grants preserve ownership-only stop."""
        if self._pid != os.getpid():
            raise Refusal("rate_grant_process")
        deadline = self._clock() + 5
        try:
            first = self._source.observe_locked(binding, destination)
            before = self._read(binding, destination, first.epoch, deadline)
            last = self._source.observe_locked(binding, destination)
            after = self._read(binding, destination, last.epoch, deadline)
            if (
                first.epoch != last.epoch
                or first.writer_token != last.writer_token
                or before != after
                or self._clock() >= deadline
            ):
                raise Refusal("rate_grant_changed")
            return RateGrantObservation(last, after[0], after[1])
        except (OSError, sqlite3.Error, ValueError, UnicodeError, TypeError, KeyError):
            raise Refusal("rate_grant_unavailable") from None

    def permits_locked(
        self,
        binding: DispatchBinding,
        destination: RelocationDestination,
        operation: str,
        rate: int | None,
        current_rate: int,
    ) -> bool:
        if operation == "stop":
            return True
        observed = self.observe_locked(binding, destination)
        if not observed.source.pins or observed.wanted_rate <= 0:
            return False
        if operation == "set_rate":
            return rate == observed.wanted_rate
        return operation == "start" and current_rate == observed.wanted_rate
