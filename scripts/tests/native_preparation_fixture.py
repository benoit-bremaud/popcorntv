"""Synthetic socket actor for completed native preparation readback; no real client is used."""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import tempfile
import threading
from contextlib import closing
from pathlib import Path

from retrieval_native_socket import NativeControlServer
from test_retrieval_native_preparation import PreparationFixture


def main() -> None:
    """Use actual transitions before writable supervision, then prove remote lookup never replays."""
    with tempfile.TemporaryDirectory(prefix="pctv-prepare-it-") as temporary:
        root = Path(temporary)
        state = root / "state"
        state.mkdir(mode=0o700)
        h = PreparationFixture(state)
        for operation in ("relocate", "promote"):
            h.bridge.apply(operation, *h.bridge.resolve(h.request(operation)))
        with closing(sqlite3.connect(h.app_database)) as db:
            db.row_factory = sqlite3.Row
            generation = db.execute(
                "SELECT * FROM retrieval_cache_generations"
            ).fetchone()
            plan = db.execute(
                "SELECT s.*,a.target_id,a.state FROM retrieval_registrations s JOIN preparation_attempts a ON a.id=s.attempt_id"
            ).fetchone()
            assert generation is not None and plan is not None
            row = {
                re.sub(r"_([a-z])", lambda match: match[1].upper(), key): value
                for key, value in dict(generation).items()
            }
            selected = {
                re.sub(r"_([a-z])", lambda match: match[1].upper(), key): value
                for key, value in dict(plan).items()
            }
        row["cacheObject"] = json.loads(row["cacheObject"])
        row["verifiedRanges"] = json.loads(row["verifiedRanges"])
        row["favourite"] = bool(row["favourite"])
        endpoint = NativeControlServer(root / "control.sock", h.service())
        thread = threading.Thread(target=endpoint.serve_forever)
        thread.start()
        print(
            json.dumps(
                {
                    "socketPath": str(root / "control.sock"),
                    "now": h.now,
                    "plan": selected,
                    "generation": row,
                }
            ),
            flush=True,
        )
        try:
            if sys.stdin.readline() != "stop\n":
                raise RuntimeError("Synthetic preparation shutdown missing")
        finally:
            endpoint.shutdown()
            thread.join(3)
            endpoint.server_close()
            if thread.is_alive():
                raise RuntimeError("Synthetic preparation did not drain")
        print(
            json.dumps(
                {"relocations": h.calls.count("relocate"), "promotions": len(h.helpers)}
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
