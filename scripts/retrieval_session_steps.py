"""Run one fixed step of a retrieval session as uid 1000 (#564, S10).

`python3 -I -B retrieval_session_steps.py <step>`, started only by the root session command. The
request and the answer are one JSON object on stdin and stdout. A refusal carries only its code.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__":
    # `-I` drops the script directory: add only this root-owned package directory.
    sys.path.insert(0, str(Path(__file__).absolute().parent))

import json
from collections.abc import Callable

import local_retrieval as runtime
import retrieval_session_files as files
from retrieval_config import Refusal
from retrieval_lifetime import LifetimeRefusal

REQUEST_LIMIT = 64 * 1024
Request = dict[str, object]


def _text(request: Request, name: str) -> str:
    value = request[name]
    if not isinstance(value, str):
        raise TypeError
    return value


def _root(request: Request) -> Path:
    return Path(_text(request, "storage")) / "retrieval"


def _answer(record: bytes | None) -> str | None:
    return None if record is None else record.decode("ascii")


def closable(request: Request) -> Request:
    root = _root(request)
    return {
        "identity": runtime.installation_manifest(root)["identity"],
        "record": _answer(files.closable_record(root, _text(request, "generation"))),
    }


def archive(request: Request) -> Request:
    record, partial = request["record"], request["partial"]
    if not (record is None or isinstance(record, str)) or type(partial) is not bool:
        raise ValueError
    saved = files.archive(
        _root(request),
        _text(request, "generation"),
        None if record is None else record.encode("ascii"),
        partial=partial,
    )
    return {"record": _answer(saved)}


STEPS: dict[str, Callable[[Request], Request]] = {
    "closable": closable,
    "archive": archive,
}


def main(argv: list[str]) -> int:
    try:
        if len(argv) != 1 or argv[0] not in STEPS:
            raise Refusal("session_step_invalid")
        raw = sys.stdin.buffer.read(REQUEST_LIMIT + 1)
        request = json.loads(raw) if len(raw) <= REQUEST_LIMIT else None
        if not isinstance(request, dict):
            raise Refusal("session_step_invalid")
        answer = STEPS[argv[0]](request)
    except (Refusal, LifetimeRefusal) as error:
        print(json.dumps({"refused": str(error)}))
        return 1
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        print(json.dumps({"refused": "session_step_failed"}))
        return 1
    print(json.dumps(answer))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
