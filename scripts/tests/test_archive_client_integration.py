"""Opt-in real qBittorrent protocol test. No peer, host mount, VPN or external tracker."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import subprocess
import time
from dataclasses import replace
from pathlib import Path

import pytest
import retrieval_registration as registration
from retrieval_client import PrivateClientSession
from retrieval_registration import _record
from test_retrieval_registration import Fixture

ROOT = Path(__file__).resolve().parents[2]
IMAGE = json.loads((ROOT / "deploy/local-retrieval/compose.json").read_text())[
    "services"
]
PIECE = 16384


def docker(*args: str, data: bytes = b"") -> bytes:
    result = subprocess.run(
        ["docker", *args], input=data, capture_output=True, timeout=25, check=False
    )
    if result.returncode:
        raise RuntimeError(f"Isolated Docker {args[0]} failed: {result.returncode}")
    return result.stdout


def configuration(password: str) -> bytes:
    salt = secrets.token_bytes(16)
    key = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, 100000, 64)
    encoded = ":".join(base64.b64encode(x).decode() for x in (salt, key))
    return (
        r"""[LegalNotice]
Accepted=true
[BitTorrent]
Session\DHTEnabled=false
Session\PeXEnabled=false
Session\LSDEnabled=false
Session\DefaultSavePath=/data/
[Preferences]
Connection\UPnP=false
General\CheckForUpdates=false
WebUI\Username=operator
WebUI\LocalHostAuth=true
WebUI\Address=127.0.0.1
WebUI\Password_PBKDF2="@ByteArray("""
        + encoded
        + ')"'
        + "\n"
    ).encode()


def synthetic() -> tuple[bytes, str]:
    files = b"d6:lengthi16384e4:pathl7:alt.mp4eed6:lengthi16381e4:pathl9:movie.mp4eed4:attr1:p6:lengthi3e4:pathl17:.____padding_file1:1eed6:lengthi16384e4:pathl8:tone.mp3ee"
    hashes = b"".join(
        hashlib.sha1(piece).digest()
        for piece in (b"a" * PIECE, b"b" * (PIECE - 3) + bytes(3), b"c" * PIECE)
    )
    info = (
        b"d5:filesl"
        + files
        + b"e4:name7:fixture12:piece lengthi16384e6:pieces60:"
        + hashes
        + b"7:privatei1ee"
    )
    return b"d4:info" + info + b"e", hashlib.sha1(info).hexdigest()


@pytest.mark.skipif(
    os.environ.get("PCTV_ARCHIVE_CLIENT_IT") != "1",
    reason="explicit disposable Docker test",
)
def test_networkless_archive_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = next(
        row["image"]
        for row in IMAGE.values()
        if "/qbittorrent:" in row.get("image", "")
    )
    assert "@sha256:" in image
    mounts = [
        arg
        for path in ("/config", "/data", "/tmp")
        for arg in (
            "--tmpfs",
            path + ":uid=1000,gid=1000,mode=0700,noexec,nodev,nosuid,size=32m",
        )
    ]
    cid = (
        docker(
            "run",
            "-d",
            "--rm",
            "--pull=never",
            "--network=none",
            "--user=1000:1000",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--memory=384m",
            "--cpus=1",
            "--pids-limit=128",
            "--no-healthcheck",
            *mounts,
            "--entrypoint=/bin/sh",
            image,
            "-c",
            "sleep 240",
        )
        .decode()
        .strip()
    )
    try:
        password = secrets.token_urlsafe(32)
        docker(
            "exec",
            "-i",
            cid,
            "sh",
            "-c",
            "umask 077; mkdir -p /config/qBittorrent && cat > /config/qBittorrent/qBittorrent.conf",
            data=configuration(password),
        )
        docker(
            "exec",
            "-d",
            cid,
            "env",
            "HOME=/config",
            "XDG_CONFIG_HOME=/config",
            "XDG_DATA_HOME=/config",
            "/app/qbittorrent-nox",
            "--webui-port=8080",
        )
        for _ in range(14):
            if (
                docker(
                    "exec",
                    cid,
                    "sh",
                    "-c",
                    "curl -fsS --max-time 1 -o /dev/null http://127.0.0.1:8080/ && echo ready || :",
                ).strip()
                == b"ready"
            ):
                break
            time.sleep(0.15)
        else:
            raise RuntimeError("Client unavailable")
        upload = (ROOT / "scripts/retrieval-upload.sh").read_text()

        def exchange(args: list[str], data: bytes, limit: int) -> bytes:
            if "/usr/local/bin/client-upload-guard" in args:
                cmd = ["/bin/bash", "-c", upload, "upload", args[-1]]
            else:
                cmd = [
                    "curl",
                    "--disable",
                    "-sS",
                    "--http1.1",
                    "--max-time",
                    "5",
                    "-D",
                    "-",
                    "-K",
                    "-",
                ]
            raw = docker("exec", "-i", cid, *cmd, data=data)

            assert len(raw) <= limit
            return raw

        # Only the operator authority, VPN preference and guard executables are
        # test substitutes. Run the actual dispatch journal and stopped readbacks.
        def networkless_preferences(value: object) -> None:
            prefs = _record(value)
            assert prefs.get("current_network_interface") in ("", "lo")
            assert all(
                prefs.get(k) is False
                for k in ("dht", "pex", "lsd", "upnp", "bypass_local_auth")
            )

        monkeypatch.setattr(registration, "_preferences", networkless_preferences)
        h = Fixture(tmp_path)
        blob, ref = synthetic()
        digest = hashlib.sha1(b"b" * (PIECE - 3) + bytes(3)).hexdigest()
        layout = hashlib.sha256(
            json.dumps([PIECE - 3, PIECE, [digest], 3], separators=(",", ":")).encode()
        ).hexdigest()
        binding = replace(
            h.binding,
            client_id=cid,
            reference=ref,
            metainfo_digest=hashlib.sha256(blob).hexdigest(),
            layout_fingerprint=layout,
            expected_bytes=PIECE - 3,
        )
        controller = registration.StoppedRegistrationController(
            h.root,
            lambda _: replace(h.authority, binding=binding),
            lambda: password,
            execute=exchange,
            now=lambda: h.now,
        )
        packet = controller.register(binding, blob, lambda: True)
        assert packet is not None
        snapshot = json.loads(packet)["client"]
        assert snapshot["pieceHashes"] == [digest]
        assert snapshot["properties"]["tailPaddingBytes"] == 3
        assert snapshot["pieceStates"] == [0]
        client = PrivateClientSession(cid, lambda: True, execute=exchange)
        client.login(password)
        jobs = client.read("torrents", ref)
        assert isinstance(jobs, list) and len(jobs) == 1
        assert jobs[0]["state"] == "stoppedDL"
        assert jobs[0]["content_path"] == "/data/" + binding.attempt_id
        assert jobs[0]["total_size"] == 3 * PIECE
        final = client.read("files", ref)
        assert isinstance(final, list)
        assert {row["name"]: row["priority"] for row in final} == {
            "payload": 1,
            "tone.mp3": 0,
            "alt.mp4": 0,
        }
        assert all(row["progress"] == 0 for row in final)
        assert _record(client.read("properties", ref))["total_downloaded"] == 0
        client.close()
    finally:
        docker("stop", "--time=1", cid)
