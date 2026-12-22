"""Exercise the private wire with synthetic HTTP and disposable local children only."""

from __future__ import annotations

import hashlib
import json
import secrets
import shlex
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path
from uuid import uuid4

import pytest
import retrieval_client as wire
from retrieval_config import Refusal


class Exchange:
    """Record only the process boundary; actual endpoint/auth parsing remains real."""

    def __init__(self) -> None:
        self.cookie = secrets.token_urlsafe(24)
        self.calls: list[tuple[list[str], bytes, int]] = []
        self.reply = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n[]"

    def __call__(self, arguments: list[str], data: bytes, limit: int) -> bytes:
        self.calls.append((arguments, data, limit))
        if b"/auth/login" in data:
            return (
                b"HTTP/1.1 200 OK\r\nSet-Cookie: QBT_SID_8080="
                + self.cookie.encode()
                + b"; HttpOnly\r\n\r\nOk."
            )
        return self.reply


def session() -> tuple[wire.PrivateClientSession, Exchange]:
    exchange = Exchange()
    client = wire.PrivateClientSession("a" * 64, lambda: True, execute=exchange)
    client.login(secrets.token_urlsafe(32))
    return client, exchange


def test_credentials_stay_in_stdin_and_fixed_guard_cannot_be_redirected() -> None:
    exchange = Exchange()
    client = wire.PrivateClientSession("a" * 64, lambda: True, execute=exchange)
    password = secrets.token_urlsafe(32) + '"\\' + chr(233)
    client.login(password)
    assert client.read("torrents") == []
    login_args, login_data, _ = exchange.calls[0]
    assert password not in repr(login_args)
    assert urllib.parse.quote_plus(password).encode() in login_data
    args, data, _ = exchange.calls[1]
    assert exchange.cookie not in repr(args)
    assert exchange.cookie.encode() in data
    assert args == [
        "docker",
        "exec",
        "-i",
        "a" * 64,
        "/usr/local/bin/client-http-guard",
    ]
    assert login_args == args


@pytest.mark.parametrize(
    "operation", ["properties", "files", "piece_hashes", "piece_states"]
)
def test_only_fixed_reads_with_one_exact_reference(
    operation: wire.ReadOperation,
) -> None:
    client, exchange = session()
    assert client.read(operation, "b" * 40) == []
    assert ("hash=" + "b" * 40).encode() in exchange.calls[-1][1]
    before = len(exchange.calls)
    with pytest.raises(Refusal):
        client.read(operation)
    with pytest.raises(Refusal):
        client.read(operation, "all")
    assert len(exchange.calls) == before


def test_controls_need_fresh_authority_and_a_binding_specific_permit() -> None:
    exchange = Exchange()
    exchange.reply = b"HTTP/1.1 200 OK\r\n\r\n"
    allowed = True
    client = wire.PrivateClientSession("a" * 64, lambda: allowed, execute=exchange)
    client.login(secrets.token_urlsafe(24))
    before = len(exchange.calls)
    with pytest.raises(Refusal, match="permit"):
        client.control("start", "b" * 40, lambda: False)
    assert len(exchange.calls) == before
    permit = lambda: True
    receipt = client.control("set_rate", "b" * 40, permit, rate=2500)
    assert receipt == wire.ControlWireReceipt(
        "a" * 64, "set_rate", "b" * 40, 2500, permit
    )
    assert receipt.permit is permit
    assert b'data = "hashes=' + b"b" * 40 + b'&limit=2500"' in exchange.calls[-1][1]
    for action in ("stop", "start"):
        client.control(action, "b" * 40, lambda: True)
    allowed = False
    before = len(exchange.calls)
    with pytest.raises(Refusal, match="authority"):
        client.read("torrents")
    allowed = True
    with pytest.raises(Refusal, match="session"):
        client.read("torrents")
    assert len(exchange.calls) == before


@pytest.mark.parametrize("body", [b"[]", b"<html>Queued</html>", b"Fails.", b"Ok.\n"])
def test_control_foreground_receipt_requires_the_exact_success_body(
    body: bytes,
) -> None:
    client, exchange = session()
    exchange.reply = b"HTTP/1.1 200 OK\r\n\r\n" + body
    with pytest.raises(Refusal, match="control_unconfirmed"):
        client.control("start", "b" * 40, lambda: True)


@pytest.mark.parametrize("body", [b"", b"Ok."])
def test_control_foreground_success_preserves_exact_command_binding(
    body: bytes,
) -> None:
    client, exchange = session()
    exchange.reply = b"HTTP/1.1 200 OK\r\n\r\n" + body
    permit = lambda: True
    receipt = client.control("start", "b" * 40, permit)
    assert receipt.container_id == "a" * 64
    assert receipt.operation == "start"
    assert receipt.selector == "b" * 40
    assert receipt.rate is None
    assert receipt.permit is permit


@pytest.mark.parametrize("rate", [0, -1, 2147483648, True, None])
def test_unlimited_or_invalid_rates_never_reach_the_process(rate: int | None) -> None:
    client, exchange = session()
    before = len(exchange.calls)
    with pytest.raises(Refusal, match="rate"):
        client.control("set_rate", "b" * 40, lambda: True, rate=rate)
    assert len(exchange.calls) == before


@pytest.mark.parametrize(
    "reply",
    [
        b"HTTP/1.1 302 Found\r\nLocation: https://unapproved.example/\r\n\r\n",
        b"HTTP/1.1 401 Unauthorized\r\n\r\n",
        b"HTTP/1.1 200 OK\r\n Folded: field\r\n\r\n[]",
        b"malformed response",
    ],
)
def test_http_failures_invalidate_the_session_without_exposing_raw_bytes(
    reply: bytes,
) -> None:
    client, exchange = session()
    exchange.reply = reply
    with pytest.raises(Refusal, match="exchange_unconfirmed") as caught:
        client.read("torrents")
    assert "unapproved" not in str(caught.value)
    with pytest.raises(Refusal, match="session"):
        client.read("torrents")


@pytest.mark.parametrize(
    "body", [b'{"hash":1,"hash":2}', b"NaN", b"Infinity", b"\xff", b"{"]
)
def test_ambiguous_or_invalid_json_is_not_an_observation(body: bytes) -> None:
    client, exchange = session()
    exchange.reply = b"HTTP/1.1 200 OK\r\n\r\n" + body
    with pytest.raises(Refusal, match="json"):
        client.read("torrents")


def test_close_drops_the_cookie_without_pretending_to_stop_a_transfer() -> None:
    client, exchange = session()
    before = len(exchange.calls)
    client.close()
    with pytest.raises(Refusal, match="session"):
        client.read("torrents")
    assert len(exchange.calls) == before


@pytest.mark.parametrize("cookie_name", ["SID", "QBT_SID_8080"])
def test_login_accepts_only_one_recognized_private_session(cookie_name: str) -> None:
    cookie = secrets.token_urlsafe(24)

    def exchange(_args: list[str], _data: bytes, _limit: int) -> bytes:
        return f"HTTP/1.1 200 OK\r\nSet-Cookie: {cookie_name}={cookie}; HttpOnly\r\n\r\nOk.".encode()

    client = wire.PrivateClientSession("a" * 64, lambda: True, execute=exchange)
    client.login(secrets.token_urlsafe(24))


@pytest.mark.parametrize("kind", ["missing", "duplicate", "bad-body"])
def test_failed_reauthentication_cannot_reuse_the_previous_cookie(kind: str) -> None:
    exchange = Exchange()
    valid = True

    def reply(args: list[str], data: bytes, limit: int) -> bytes:
        if valid:
            return exchange(args, data, limit)
        cookie = f"Set-Cookie: SID={exchange.cookie}; HttpOnly\r\n"
        headers = (
            "" if kind == "missing" else cookie * (2 if kind == "duplicate" else 1)
        )
        body = "Fails." if kind == "bad-body" else "Ok."
        return f"HTTP/1.1 200 OK\r\n{headers}\r\n{body}".encode()

    client = wire.PrivateClientSession("a" * 64, lambda: True, execute=reply)
    password = secrets.token_urlsafe(24)
    client.login(password)
    valid = False
    with pytest.raises(Refusal, match="authentication"):
        client.login(password)
    with pytest.raises(Refusal, match="session"):
        client.read("torrents")


def test_an_oversized_executor_response_is_refused_even_with_a_test_double() -> None:
    client, exchange = session()
    exchange.reply = b"x" * (wire.MAX_RESPONSE + 1)
    with pytest.raises(Refusal, match="exchange_unconfirmed"):
        client.read("torrents")


def test_stopped_upload_carries_exact_binary_bytes_and_no_cookie_in_argv() -> None:
    client, exchange = session()
    exchange.reply = b"HTTP/1.1 200 OK\r\n\r\nOk."
    attempt = str(uuid4())
    payload = bytes(range(256)) * 8192
    client.add_stopped(attempt, payload, lambda: True)
    args, data, limit = exchange.calls[-1]
    assert data == b"QBT_SID_8080=" + exchange.cookie.encode() + b"\n" + payload
    assert len(data) <= wire.MAX_REQUEST
    assert exchange.cookie not in repr(args)
    assert args[:6] == ["docker", "exec", "-i", "a" * 64, "/usr/bin/env", "-i"]
    assert args[-1] == attempt
    assert limit == wire.MAX_HEADER * 2
    # The image owns the script; no shell source or configurable executable crosses exec.
    assert args[6:] == [
        "PATH=/usr/bin:/bin",
        "LC_ALL=C",
        "/usr/local/bin/client-upload-guard",
        attempt,
    ]


def test_stopped_upload_requires_authority_binding_permission_and_bounded_input() -> (
    None
):
    client, exchange = session()
    before = len(exchange.calls)
    for payload in (b"", b"x" * (wire.MAX_METAINFO + 1)):
        with pytest.raises(Refusal, match="metainfo_size"):
            client.add_stopped(str(uuid4()), payload, lambda: True)
    with pytest.raises(Refusal, match="attempt"):
        client.add_stopped("../../foreign", b"bytes", lambda: True)
    with pytest.raises(Refusal, match="permit"):
        client.add_stopped(str(uuid4()), b"bytes", lambda: False)
    assert len(exchange.calls) == before


def test_add_failure_body_does_not_confirm_a_registration() -> None:
    client, exchange = session()
    exchange.reply = b"HTTP/1.1 200 OK\r\n\r\nFails."
    with pytest.raises(Refusal, match="registration_unconfirmed"):
        client.add_stopped(str(uuid4()), b"admitted elsewhere", lambda: True)
    with pytest.raises(Refusal, match="session"):
        client.read("torrents")


def test_registration_rename_fixes_destination_and_encodes_the_source_basename() -> (
    None
):
    client, exchange = session()
    name = 'Film "example" \u00e9.mp4'
    client.rename_registration_file("b" * 40, name, lambda: True)
    args, data, _ = exchange.calls[-1]
    assert b"/api/v2/torrents/renameFile" in data
    assert (
        urllib.parse.urlencode(
            {"hash": "b" * 40, "oldPath": name, "newPath": "payload"}
        ).encode()
        in data
    )
    assert name not in repr(args)
    with pytest.raises(Refusal, match="permit"):
        client.rename_registration_file("b" * 40, name, lambda: False)


@pytest.mark.parametrize(
    "name",
    [
        "",
        ".",
        "..",
        "../foreign",
        "a\\b",
        "x:y",
        "x\x80y",
        "\ud800",
        "x" * 256,
        "\u00e9" * 128,
    ],
)
def test_registration_rename_rejects_non_basename_or_invalid_text(name: str) -> None:
    client, exchange = session()
    before = len(exchange.calls)
    with pytest.raises(Refusal, match="source_name"):
        client.rename_registration_file("b" * 40, name, lambda: True)
    assert len(exchange.calls) == before


def test_actual_upload_helper_preserves_binary_stdin_and_separate_cookie_descriptor(
    tmp_path: Path,
) -> None:
    # Only the external HTTP client is doubled: real Bash/read/pipe/redirections remain.
    stub = tmp_path / "curl-fixture"
    stub.write_text(
        f"#!{sys.executable}\n"
        "import hashlib, json, os, sys\n"
        "with os.fdopen(3, 'rb') as config: cookie = config.read()\n"
        "payload = sys.stdin.buffer.read()\n"
        "print(json.dumps({'cookie': cookie.decode(), 'sha256': hashlib.sha256(payload).hexdigest(), 'size': len(payload), 'argv': sys.argv[1:]}))\n"
    )
    stub.chmod(0o700)
    helper = Path(wire.__file__).with_name("retrieval-upload.sh").read_text()
    assert helper.count("/usr/bin/curl") == 1
    helper = helper.replace("/usr/bin/curl", shlex.quote(str(stub)))
    cookie = "QBT_SID_8080=" + secrets.token_urlsafe(24)
    payload = bytes(range(256)) * 8192
    attempt = str(uuid4())
    result = subprocess.run(
        [
            "/usr/bin/env",
            "-i",
            "PATH=/usr/bin:/bin",
            "LC_ALL=C",
            "/bin/bash",
            "--noprofile",
            "--norc",
            "-c",
            helper,
            "fixture",
            attempt,
        ],
        input=cookie.encode() + b"\n" + payload,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0
    observed = json.loads(result.stdout)
    assert observed["cookie"] == f'cookie = "{cookie}"\n'
    assert observed["size"] == len(payload)
    assert observed["sha256"] == hashlib.sha256(payload).hexdigest()
    args = observed["argv"]
    fields = [
        args[index + 1] for index, value in enumerate(args) if value == "--form-string"
    ]
    assert f"savepath=/data/{attempt}" in fields
    assert f"tags=pctv-attempt-{attempt}" in fields
    assert "stopped=true" in fields
    assert "forced=false" in fields
    assert "seedMode=false" in fields
    assert "autoTMM=false" in fields
    assert "useDownloadPath=false" in fields
    assert "contentLayout=NoSubfolder" in fields
    assert "dlLimit=1" in fields
    assert "upLimit=16384" in fields
    assert "urls" not in fields
    assert cookie not in json.dumps(args)


@pytest.mark.parametrize(
    "attempt,cookie",
    [
        ("../../foreign", "SID=x"),
        (str(uuid4()), 'SID=bad"cookie'),
        (str(uuid4()), "SID=" + "x" * 513),
    ],
)
def test_upload_helper_refuses_invalid_identity_before_any_http_client(
    attempt: str, cookie: str
) -> None:
    helper = Path(wire.__file__).with_name("retrieval-upload.sh").read_text()
    # A broken guard must fail the test without ever contacting a real localhost service.
    helper = helper.replace("/usr/bin/curl", "/bin/false")
    result = subprocess.run(
        [
            "/usr/bin/env",
            "-i",
            "PATH=/usr/bin:/bin",
            "LC_ALL=C",
            "/bin/bash",
            "--noprofile",
            "--norc",
            "-c",
            helper,
            "fixture",
            attempt,
        ],
        input=cookie.encode() + b"\nunused",
        capture_output=True,
        timeout=5,
        check=False,
    )
    assert result.returncode == 64
    assert result.stdout == b""
    assert result.stderr == b""


def test_real_local_pipe_exchange_accepts_exact_limit_and_refuses_overflow() -> None:
    program = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"
    args = [sys.executable, "-E", "-s", "-c", program]
    assert wire.bounded_exchange(args, b"x" * 65536, 65536) == b"x" * 65536
    maximum_upload_frame = b"x" * wire.MAX_REQUEST
    assert (
        wire.bounded_exchange(args, maximum_upload_frame, wire.MAX_REQUEST)
        == maximum_upload_frame
    )
    with pytest.raises(Refusal, match="response_too_large"):
        wire.bounded_exchange(args, b"x" * 65537, 65536)


def test_oversized_input_is_refused_before_any_child(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("No process may start for an oversized input frame")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    with pytest.raises(Refusal, match="io_budget"):
        wire.bounded_exchange(["not-executed"], b"x" * (wire.MAX_REQUEST + 1), 64)


def test_real_local_stderr_and_exit_failures_are_bounded_and_categorical() -> None:
    program = "import sys; sys.stderr.buffer.write(b'x' * 16385); sys.stderr.flush()"
    with pytest.raises(Refusal, match="diagnostics_too_large"):
        wire.bounded_exchange([sys.executable, "-E", "-s", "-c", program], b"", 64)
    with pytest.raises(Refusal, match="io_unconfirmed"):
        wire.bounded_exchange(
            [sys.executable, "-E", "-s", "-c", "raise SystemExit(1)"], b"", 64
        )


def test_deadline_kills_and_reaps_only_the_owned_local_child(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticks = iter([0.0, 13.0])
    monkeypatch.setattr(time, "monotonic", lambda: next(ticks, 13.0))
    with pytest.raises(Refusal, match="io_unconfirmed"):
        wire.bounded_exchange(
            [sys.executable, "-E", "-s", "-c", "import time; time.sleep(60)"], b"", 64
        )


def test_empty_204_requires_cookie_or_authorized_write_and_no_body() -> None:
    client, exchange = session()
    exchange.reply = b"HTTP/1.1 204 \r\n\r\n"
    client.exclude_registration_files("b" * 40, (1, 3), lambda: True)
    with pytest.raises(Refusal, match="exchange_unconfirmed"):
        client.read("torrents")
    with pytest.raises(Refusal, match="http_status"):
        wire._response(exchange.reply + b"unexpected", allow_empty=True)
    no_cookie = wire.PrivateClientSession(
        "a" * 64, lambda: True, execute=lambda *_: exchange.reply
    )
    password = secrets.token_urlsafe(24)
    with pytest.raises(Refusal, match="authentication"):
        no_cookie.login(password)


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"success_count": True},
        {"pending_count": 1},
        {"failure_count": 1},
        {"added_torrent_ids": ["c" * 40]},
        {"added_torrent_ids": []},
    ],
)
def test_structured_add_acknowledgement_is_exact(change: dict[str, object]) -> None:
    client, exchange = session()
    ref = "b" * 40
    result = {
        "success_count": 1,
        "failure_count": 0,
        "pending_count": 0,
        "added_torrent_ids": [ref],
        **change,
    }
    exchange.reply = b"HTTP/1.1 200 OK\r\n\r\n" + json.dumps(result).encode()
    if not change:
        assert (
            client.add_stopped(
                str(uuid4()), b"fixture", lambda: True, reference=ref
            ).operation
            == "add"
        )
    else:
        with pytest.raises(Refusal, match="registration_unconfirmed"):
            client.add_stopped(str(uuid4()), b"fixture", lambda: True, reference=ref)
