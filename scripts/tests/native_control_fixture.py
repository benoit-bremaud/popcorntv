"""Synthetic native socket actor for the required TypeScript/Python integration test only."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import threading
from contextlib import closing
from pathlib import Path

from retrieval_native_socket import (
    NativeControlServer,
    NativeControlService,
    NativeSocketCredential,
)
from retrieval_rate_grant import NativeRateGrantInspector
from retrieval_writer import WriterLifecycle
from test_retrieval_control import Fixture


def main() -> None:
    """Use actual journals/controllers/socket code with the existing synthetic Docker/policy fixture."""
    with tempfile.TemporaryDirectory(prefix="pctv-native-it-") as temporary:
        root = Path(temporary)
        data = root / "state"
        data.mkdir(mode=0o700)
        h = Fixture(data)
        if sys.argv[1:] == ["--rate-grant"]:
            h.native = h.fresh_native(
                NativeRateGrantInspector(
                    h.source, 1000, now=lambda: h.now, monotonic=lambda: h.elapsed
                )
            )
        elif sys.argv[1:]:
            raise RuntimeError("Synthetic fixture arguments invalid")
        service = NativeControlService(
            h.native,
            NativeSocketCredential(
                "retrieval-control-test", bytes(range(32)), h.now + 60_000
            ),
            WriterLifecycle(h.root, lambda _client: False),
            now=lambda: h.now,
        )
        endpoint = NativeControlServer(root / "control.sock", service)
        thread = threading.Thread(target=endpoint.serve_forever)
        thread.start()
        b = h.binding
        with closing(sqlite3.connect(h.app_database)) as application:
            cache_object = json.loads(
                application.execute(
                    "SELECT cache_object FROM retrieval_cache_generations"
                ).fetchone()[0]
            )
        print(
            json.dumps(
                {
                    **(
                        {"applicationDatabase": str(h.app_database)}
                        if sys.argv[1:]
                        else {}
                    ),
                    "socketPath": str(root / "control.sock"),
                    "now": h.now,
                    "payloadPath": str(h.payload),
                    "cacheObject": cache_object,
                    "client": {
                        "installationId": b.installation_id,
                        "clientId": b.client_id,
                        "namespaceId": b.namespace_id,
                        "storageId": b.storage_id,
                    },
                    "binding": {
                        "attemptId": b.attempt_id,
                        "backend": "qbittorrent",
                        "expectedBytes": b.expected_bytes,
                        "generationId": h.destination.generation_id,
                        "layoutFingerprint": b.layout_fingerprint,
                        "sourceId": b.source_id,
                        "upstreamReference": b.reference,
                    },
                }
            ),
            flush=True,
        )
        try:
            if sys.stdin.readline() != "stop\n":
                raise RuntimeError("Synthetic socket actor shutdown missing")
        finally:
            endpoint.shutdown()
            thread.join(3)
            endpoint.server_close()
            if thread.is_alive():
                raise RuntimeError("Synthetic socket actor did not drain")
        with closing(sqlite3.connect(h.root / "dispatch/state.sqlite3")) as db:
            complete = db.execute(
                "SELECT count(*) FROM controls WHERE state='complete'"
            ).fetchone()[0]
        print(
            json.dumps(
                {
                    "complete": complete,
                    "writes": [call for call in h.calls if call.startswith("control/")],
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
