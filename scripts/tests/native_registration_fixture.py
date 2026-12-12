"""Synthetic native registration socket actor; no real client or provider is contacted."""

from __future__ import annotations

import base64
import json
import sys
import tempfile
import threading
from pathlib import Path

from retrieval_native_socket import NativeControlServer
from test_retrieval_native_registration import RegistrationFixture


def main() -> None:
    """Expose the real ledger/registrar/socket against the private HTTP fixture only."""
    with tempfile.TemporaryDirectory(prefix="pctv-register-it-") as temporary:
        root = Path(temporary)
        state = root / "state"
        state.mkdir(mode=0o700)
        h = RegistrationFixture(state)
        endpoint = NativeControlServer(root / "control.sock", h.service())
        thread = threading.Thread(target=endpoint.serve_forever)
        thread.start()
        print(
            json.dumps(
                {
                    "socketPath": str(root / "control.sock"),
                    "now": h.now,
                    "plan": {**h.client, **h.selector, "state": "uncertain"},
                    "artifact": base64.b64encode(h.blob).decode("ascii"),
                }
            ),
            flush=True,
        )
        try:
            if sys.stdin.readline() != "stop\n":
                raise RuntimeError("Synthetic registration shutdown missing")
        finally:
            endpoint.shutdown()
            thread.join(3)
            endpoint.server_close()
            if thread.is_alive():
                raise RuntimeError("Synthetic registration did not drain")
        print(
            json.dumps(
                {"adds": h.calls.count("add"), "renames": h.calls.count("rename")}
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
