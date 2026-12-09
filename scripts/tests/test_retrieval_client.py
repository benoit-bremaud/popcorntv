"""Exercise the private wire with synthetic HTTP and disposable local children only."""

from __future__ import annotations

import secrets
import sys
import urllib.parse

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


def test_credentials_stay_in_stdin_and_curl_cannot_load_config_or_proxy() -> None:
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
    assert args[:6] == ["docker", "exec", "-i", "a" * 64, "curl", "--disable"]
    assert args[args.index("--noproxy") + 1] == "*"
    assert args[args.index("--proxy") + 1] == ""
    assert "--location" not in args
    assert "--config" in args and args[-1] == "-"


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
    allowed = True
    client = wire.PrivateClientSession("a" * 64, lambda: allowed, execute=exchange)
    client.login(secrets.token_urlsafe(24))
    before = len(exchange.calls)
    with pytest.raises(Refusal, match="permit"):
        client.control("start", "b" * 40, lambda: False)
    assert len(exchange.calls) == before
    client.control("set_rate", "b" * 40, lambda: True, rate=2500)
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


def test_real_local_pipe_exchange_accepts_exact_limit_and_refuses_overflow() -> None:
    program = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"
    args = [sys.executable, "-E", "-s", "-c", program]
    assert wire.bounded_exchange(args, b"x" * 65536, 65536) == b"x" * 65536
    with pytest.raises(Refusal, match="response_too_large"):
        wire.bounded_exchange(args, b"x" * 65537, 65536)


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
    monkeypatch.setattr(wire.time, "monotonic", lambda: next(ticks, 13.0))
    with pytest.raises(Refusal, match="io_unconfirmed"):
        wire.bounded_exchange(
            [sys.executable, "-E", "-s", "-c", "import time; time.sleep(60)"], b"", 64
        )
