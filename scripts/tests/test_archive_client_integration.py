"""Opt-in real qBittorrent protocol test. Synthetic data only, no host mounts, VPN or external trackers."""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import secrets
import subprocess
import time
import urllib.parse
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
import retrieval_registration as registration
from retrieval_client import Executor, PrivateClientSession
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
Session\Port=6881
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


def synthetic(video: bytes) -> tuple[bytes, str, list[str], int]:
    padding = (-len(video)) % PIECE
    assert padding
    files = (
        b"d6:lengthi16384e4:pathl7:alt.mp4eed6:lengthi"
        + str(len(video)).encode()
        + b"e4:pathl9:movie.mp4eed4:attr1:p6:lengthi"
        + str(padding).encode()
        + b"e4:pathl17:.____padding_file1:1eed6:lengthi16384e4:pathl8:tone.mp3ee"
    )
    source = b"a" * PIECE + video + bytes(padding) + b"c" * PIECE
    hashes = [
        hashlib.sha1(source[i : i + PIECE]).digest()
        for i in range(0, len(source), PIECE)
    ]
    info = (
        b"d5:filesl"
        + files
        + b"e4:name7:fixture12:piece lengthi16384e6:pieces"
        + str(len(hashes) * 20).encode()
        + b":"
        + b"".join(hashes)
        + b"7:privatei1ee"
    )
    return (
        b"d4:info" + info + b"e",
        hashlib.sha1(info).hexdigest(),
        [h.hex() for h in hashes[1:-1]],
        padding,
    )


@contextmanager
def isolated_client(network: str = "none") -> Iterator[tuple[str, str, Executor]]:
    if network != "none":
        settings = json.loads(docker("network", "inspect", network))[0]
        assert settings["Internal"]
        assert not settings["EnableIPv6"]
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
            "--network=" + network,
            "--dns=127.0.0.1",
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
            assert args[3] == cid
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

        yield cid, password, exchange
    finally:
        docker("stop", "--time=1", cid)


def register_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: tuple[str, str, Executor],
    video: bytes,
) -> tuple[PrivateClientSession, str, str, list[str]]:
    cid, password, exchange = target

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
    blob, ref, digests, padding = synthetic(video)
    layout = hashlib.sha256(
        json.dumps(
            [len(video), PIECE, digests, padding], separators=(",", ":")
        ).encode()
    ).hexdigest()
    binding = replace(
        h.binding,
        client_id=cid,
        reference=ref,
        metainfo_digest=hashlib.sha256(blob).hexdigest(),
        layout_fingerprint=layout,
        expected_bytes=len(video),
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
    assert snapshot["pieceHashes"] == digests
    assert snapshot["properties"]["tailPaddingBytes"] == padding
    assert snapshot["pieceStates"] == [0] * len(digests)
    client = PrivateClientSession(cid, lambda: True, execute=exchange)
    client.login(password)
    jobs = client.read("torrents", ref)
    assert isinstance(jobs, list)
    assert len(jobs) == 1
    assert jobs[0]["state"] == "stoppedDL"
    assert jobs[0]["content_path"] == "/data/" + binding.attempt_id
    assert jobs[0]["total_size"] == (2 + len(digests)) * PIECE
    final = client.read("files", ref)
    assert isinstance(final, list)
    assert {row["name"]: row["priority"] for row in final} == {
        "payload": 1,
        "tone.mp3": 0,
        "alt.mp4": 0,
    }
    assert all(row["progress"] == 0 for row in final)
    assert _record(client.read("properties", ref))["total_downloaded"] == 0
    return client, ref, "/data/" + binding.attempt_id, digests


@pytest.mark.skipif(
    os.environ.get("PCTV_ARCHIVE_CLIENT_IT") != "1",
    reason="explicit disposable Docker test",
)
def test_networkless_archive_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with isolated_client() as target:
        client, _, _, _ = register_target(
            tmp_path, monkeypatch, target, b"b" * (PIECE - 3)
        )
        client.close()


def frame(video: bytes) -> bytes:
    return subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-threads",
            "1",
            "-i",
            "pipe:0",
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "yuv420p",
            "pipe:1",
        ],
        input=video,
        capture_output=True,
        check=True,
        timeout=10,
    ).stdout


def fixture_post(
    client: PrivateClientSession, action: str, ref: str, **fields: str
) -> None:
    # Peer injection and seeder control are confined to this test.
    assert action in ("addPeers", "setUploadLimit")
    _, body = client._exchange(
        "/api/v2/torrents/" + action,
        urllib.parse.urlencode({"hashes": ref, **fields}),
        65536,
        permit=lambda: True,
    )
    if action == "addPeers":
        assert json.loads(body) == {ref: {"added": 1, "failed": 0}}
    else:
        assert body.strip() in (b"", b"Ok.")


def prepare_seed(seed: tuple[str, str, Executor], video: bytes) -> str:
    cid, password, execute = seed
    details = json.loads(docker("inspect", cid))[0]["NetworkSettings"]["Networks"]
    assert len(details) == 1
    ip = ipaddress.IPv4Address(next(iter(details.values()))["IPAddress"])
    assert ip.is_private
    folder = str(uuid4())
    docker("exec", cid, "mkdir", "/data/" + folder)
    for name, data in (
        ("alt.mp4", b"a" * PIECE),
        ("movie.mp4", video),
        ("tone.mp3", b"c" * PIECE),
    ):
        docker(
            "exec",
            "-i",
            cid,
            "sh",
            "-c",
            'cat > "$1"',
            "seed",
            "/data/" + folder + "/" + name,
            data=data,
        )
    client = PrivateClientSession(cid, lambda: True, execute=execute)
    client.login(password)
    blob, ref, _, _ = synthetic(video)
    client.add_stopped(folder, blob, lambda: True, reference=ref)
    fixture_post(client, "setUploadLimit", ref, limit="524288")
    client.control("set_rate", ref, lambda: True, rate=65536)
    client.control("start", ref, lambda: True)
    for _ in range(20):
        jobs = client.read("torrents", ref)
        if isinstance(jobs, list) and len(jobs) == 1 and jobs[0]["progress"] == 1:
            client.close()
            return f"{ip}:6881"
        time.sleep(0.25)
    raise AssertionError("Synthetic seed failed its piece check")


@pytest.mark.skipif(
    os.environ.get("PCTV_ARCHIVE_TRANSFER_IT") != "1",
    reason="explicit internal peer test",
)
def test_archive_transfer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "fixture.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=24",
            "-t",
            "18",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-preset",
            "ultrafast",
            "-movflags",
            "+faststart",
            str(path),
        ],
        check=True,
        timeout=30,
    )
    video = path.read_bytes()
    assert 2 * 1024**2 < len(video) < 20 * 1024**2
    expected = frame(video)
    assert len(expected) == 640 * 360 * 3 // 2
    net = (
        docker("network", "create", "--internal", "pctv-archive-" + uuid4().hex)
        .decode()
        .strip()
    )
    try:
        with isolated_client(net) as seed, isolated_client(net) as target:
            peer = prepare_seed(seed, video)
            client, ref, folder, hashes = register_target(
                tmp_path, monkeypatch, target, video
            )
            client.control("set_rate", ref, lambda: True, rate=262144)
            jobs = client.read("torrents", ref)
            assert isinstance(jobs, list)
            assert len(jobs) == 1
            assert jobs[0]["up_limit"] == 16384
            assert jobs[0]["dl_limit"] == 262144
            client.control("start", ref, lambda: True)
            fixture_post(client, "addPeers", ref, peers=peer)
            deadline = time.monotonic() + 75
            verified = 0
            first_frame = 0
            while time.monotonic() < deadline:
                states = client.read("piece_states", ref)
                assert isinstance(states, list)
                assert len(states) == len(hashes) + 2
                assert states[0] == states[-1] == 0
                count = next(
                    (i for i, state in enumerate(states[1:-1]) if state != 2),
                    len(hashes),
                )
                assert count >= verified
                if count == len(hashes):
                    break
                if count >= 16 and not first_frame:
                    prefix = docker(
                        "exec",
                        target[0],
                        "head",
                        "-c",
                        str(PIECE * count),
                        folder + "/payload",
                    )
                    assert len(prefix) == PIECE * count < len(video)
                    for i in range(count):
                        assert (
                            hashlib.sha1(
                                prefix[i * PIECE : (i + 1) * PIECE]
                            ).hexdigest()
                            == hashes[i]
                        )
                    actual = frame(prefix)
                    assert len(actual) == len(expected)
                    assert actual == expected
                    after = client.read("piece_states", ref)
                    assert isinstance(after, list)
                    assert 0 in after[1:-1]
                    first_frame = len(prefix)
                verified = count
                time.sleep(0.25)
            else:
                raise AssertionError(
                    f"Transfer stalled at {verified}/{len(hashes)} pieces"
                )
            assert first_frame
            payload = docker("exec", target[0], "cat", folder + "/payload")
            assert len(payload) == len(video)
            assert hashlib.sha256(payload).digest() == hashlib.sha256(video).digest()
            assert payload == video
            files = client.read("files", ref)
            assert isinstance(files, list)
            assert {
                row["name"]: (row["priority"], row["progress"]) for row in files
            } == {"payload": (1, 1), "alt.mp4": (0, 0), "tone.mp3": (0, 0)}
            print(
                json.dumps(
                    {
                        "verified_prefix_bytes": first_frame,
                        "video_bytes": len(video),
                        "selected_pieces": len(hashes),
                        "sibling_bytes": 0,
                    }
                )
            )
            client.close()
    finally:
        docker("network", "rm", net)


PLAYER = ROOT / "scripts/archive-player-spike.mjs"


def publish_prefix(
    cid: str, folder: str, path: Path, hashes: list[str], states: list[int], size: int
) -> None:
    assert len(states) == len(hashes) + 2
    assert states[0] == states[-1] == 0
    count = next((i for i, state in enumerate(states[1:-1]) if state != 2), len(hashes))
    end = min(size, count * PIECE)
    previous = path.stat().st_size
    assert previous <= end
    if end == previous:
        return
    data = docker("exec", cid, "head", "-c", str(end), folder + "/payload")
    assert len(data) == end
    for i in range(previous // PIECE, count):
        piece = data[i * PIECE : (i + 1) * PIECE].ljust(PIECE, b"\0")
        assert hashlib.sha1(piece).hexdigest() == hashes[i]
    with path.open("ab") as stream:
        stream.write(data[previous:])


@pytest.mark.skipif(
    os.environ.get("PCTV_ARCHIVE_BROWSER_IT") != "1",
    reason="explicit local peer and Chromium test",
)
def test_archive_browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    subprocess.run(["node", PLAYER, "fixture"], cwd=tmp_path, check=True, timeout=40)
    sheet = os.environ.get("PCTV_ARCHIVE_SHEET_IT") == "1"
    video = (tmp_path / "front.mp4").read_bytes()
    path = tmp_path / "received" / "Archive (2026).mp4"
    path.parent.mkdir()
    path.touch()
    net = (
        docker("network", "create", "--internal", "pctv-browser-" + uuid4().hex)
        .decode()
        .strip()
    )
    try:
        with isolated_client(net) as seed, isolated_client(net) as target:
            peer = prepare_seed(seed, video)
            client, ref, folder, hashes = register_target(
                tmp_path, monkeypatch, target, video
            )
            (tmp_path / "layout.json").write_text(
                json.dumps(
                    {
                        "fileSize": len(video),
                        "pieceSize": PIECE,
                        "pieceHashes": hashes,
                        "tailPaddingBytes": (-len(video)) % PIECE,
                    }
                )
            )
            client.control("set_rate", ref, lambda: True, rate=98304)

            def resume() -> None:
                client.control("start", ref, lambda: True)
                fixture_post(client, "addPeers", ref, peers=peer)

            def update() -> None:
                states = client.read("piece_states", ref)
                assert isinstance(states, list)
                publish_prefix(target[0], folder, path, hashes, states, len(video))

            resume()
            deadline = time.monotonic() + 60
            while path.stat().st_size < (len(video) // 2 if sheet else PIECE * 24):
                assert time.monotonic() < deadline
                update()
                time.sleep(0.2)
            client.control("stop", ref, lambda: True)
            assert path.stat().st_size < len(video)
            if sheet:
                monkeypatch.setenv("PCTV_PEER_FIXTURE", str(tmp_path))
                monkeypatch.setenv("FFMPEG_IT", "1")
                child = subprocess.Popen(
                    [
                        "node_modules/.bin/vitest",
                        "run",
                        "src/retrieval/movie-runtime.integration.test.ts",
                        "--maxWorkers=1",
                        "-t",
                        "sheet delivery",
                    ],
                    cwd=ROOT / "apps/server",
                    start_new_session=True,
                )
            else:
                child = subprocess.Popen(
                    ["node", PLAYER, "play"], cwd=tmp_path, start_new_session=True
                )
            try:
                deadline = time.monotonic() + 50
                while not (tmp_path / "resume").exists():
                    assert child.poll() is None
                    assert time.monotonic() < deadline
                    time.sleep(0.2)
                resume()
                incomplete = False
                deadline = time.monotonic() + 75
                while path.stat().st_size < len(video):
                    assert child.poll() is None
                    assert time.monotonic() < deadline
                    if not incomplete and (tmp_path / "frame").exists():
                        states = client.read("piece_states", ref)
                        assert isinstance(states, list)
                        assert 0 in states[1:-1]
                        incomplete = True
                    update()
                    time.sleep(0.2)
                assert incomplete
                assert path.read_bytes() == video
                assert child.wait(timeout=55) == 0
                if sheet:
                    frame_evidence = json.loads((tmp_path / "frame").read_text())
                    assert 0 < frame_evidence["bytes"] < len(video)
                    print(json.dumps({**frame_evidence, "ended": True, "closed": True}))
                assert docker("exec", target[0], "cat", folder + "/payload") == video
            finally:
                if child.poll() is None:
                    os.killpg(child.pid, 15)
                    child.wait(timeout=10)
                client.close()
    finally:
        docker("network", "rm", net)
