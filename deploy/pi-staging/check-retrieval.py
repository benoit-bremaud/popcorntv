"""Read-only guard for the opt-in retrieval overlay (ADR-0053, F1). It never starts anything.

`python3 -I check-retrieval.py <stage-dir> <generation>` checks the server's private config file,
the engine sockets, the active native unit, the storage directories and the merged Compose model,
then prints the application and read-only writer paths, one per line, for start.sh to export.
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path("/")
CONFIG = "etc/popcorntv/retrieval-server.json"
RUN = "run/popcorntv-retrieval"
SOCKETS = ("control.sock", "search.sock")
SAFE_PATH = re.compile(r"/[A-Za-z0-9_./-]{1,1023}")
ENVIRONMENT = (
    "PCTV_RETRIEVAL_APPLICATION",
    "PCTV_RETRIEVAL_WRITER",
)
_ROOT_UID = 0
_UID = 1000
_GID = 1000
# The base project's own binds; any other source must be one the overlay adds.
BASE_SOURCES = {
    "/mnt/appdata/popcorntv-staging/data",
    "/mnt/appdata/popcorntv-staging/cache",
    "/mnt/appdata/popcorntv-staging/media",
}

Run = Callable[[list[str]], str]


class CheckRefusal(Exception):
    """A categorical refusal; the reason never carries a path or a key."""


def _run(arguments: list[str]) -> str:
    return subprocess.run(
        arguments, capture_output=True, text=True, timeout=30, check=True
    ).stdout


def read_config(root: Path) -> dict[str, object]:
    """Read the server file under the same rules the server applies, without following links."""
    for directory in (root, root / "etc", root / "etc/popcorntv"):
        info = os.lstat(directory)
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != _ROOT_UID
            or info.st_mode & 0o022
        ):
            raise CheckRefusal("config_directory_unsafe")
    fd = os.open(root / CONFIG, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != _ROOT_UID
            or info.st_gid != _GID
            or stat.S_IMODE(info.st_mode) != 0o440
            or info.st_nlink != 1
            or not 0 < info.st_size <= 65536
        ):
            raise CheckRefusal("config_file_unsafe")
        raw = os.read(fd, 65537)
    finally:
        os.close(fd)
    value = json.loads(raw)
    if (
        not isinstance(value, dict)
        or value.get("kind") != "popcorntv-server-retrieval-v1"
    ):
        raise CheckRefusal("config_invalid")
    return value


def check_sockets(root: Path, config: dict[str, object]) -> None:
    """Require the engine's private directory and both sockets, as systemd and the engine make them."""
    if config.get("socketPath") != "/" + RUN + "/control.sock":
        raise CheckRefusal("socket_path_unexpected")
    directory = os.lstat(root / RUN)
    if (
        not stat.S_ISDIR(directory.st_mode)
        or directory.st_uid != _UID
        or stat.S_IMODE(directory.st_mode) != 0o700
    ):
        raise CheckRefusal("socket_directory_unsafe")
    for name in SOCKETS:
        info = os.lstat(root / RUN / name)
        if (
            not stat.S_ISSOCK(info.st_mode)
            or info.st_uid != _UID
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise CheckRefusal("socket_unavailable")


def check_unit(generation: str, run: Run) -> None:
    if re.fullmatch(r"[0-9a-f]{32}", generation) is None:
        raise CheckRefusal("generation_invalid")
    unit = f"retrieval-native-{generation}.service"
    if run(["systemctl", "is-active", unit]).strip() != "active":
        raise CheckRefusal("engine_inactive")


def storage_paths(config: dict[str, object], run: Run) -> list[str]:
    """Expose one private eviction tree and one read-only downloads tree."""
    writers = config.get("writerRoots")
    client = config.get("client")
    if (
        not isinstance(writers, list)
        or len(writers) != 1
        or not isinstance(client, dict)
    ):
        raise CheckRefusal("storage_layout_unsupported")
    paths = [config.get("cacheRoot"), config.get("quarantineRoot"), writers[0]]
    if len({str(path) for path in paths}) != 3:
        raise CheckRefusal("storage_layout_unsupported")
    checked: list[str] = []
    for path in paths:
        if (
            not isinstance(path, str)
            or SAFE_PATH.fullmatch(path) is None
            or os.path.normpath(path) != path
            or path.startswith(("/etc", "/run", "/mnt/appdata/popcorntv-staging"))
        ):
            raise CheckRefusal("storage_path_invalid")
        info = os.lstat(path)
        if (
            not stat.S_ISDIR(info.st_mode)
            or os.path.realpath(path) != path
            or info.st_uid != _UID
            or stat.S_IMODE(info.st_mode) != 0o700
        ):
            raise CheckRefusal("storage_directory_unsafe")
        # Never hand the server the controller's private root (WireGuard file, password).
        if any(
            os.path.lexists(os.path.join(path, name))
            for name in ("installation.json", "wg0.conf", "retrieval")
        ):
            raise CheckRefusal("storage_directory_unsafe")
        uuid = run(["findmnt", "--noheadings", "--output", "UUID", "--target", path])
        if uuid.strip() != client.get("storageId"):
            raise CheckRefusal("storage_identity_changed")
        checked.append(path)
    cache, quarantine, writer = map(Path, checked)
    application = cache.parent
    installation = application.parent
    if (
        installation.name != "retrieval"
        or application.name != "application"
        or cache.name != "cache"
        or quarantine != application / "quarantine"
        or writer != installation / "transfer/downloads"
    ):
        raise CheckRefusal("storage_layout_unsupported")
    # Eviction uses rename(2). Separate Docker binds would cross a mount boundary.
    info = application.lstat()
    if (
        info.st_uid != _UID
        or stat.S_IMODE(info.st_mode) != 0o700
        or not stat.S_ISDIR(info.st_mode)
        or set(os.listdir(application)) != {"cache", "quarantine"}
        or any(child.stat().st_dev != info.st_dev for child in (cache, quarantine))
    ):
        raise CheckRefusal("storage_directory_unsafe")
    return [str(application), str(writer)]


def check_model(stage: Path, paths: list[str], run: Run) -> None:
    """Refuse a merged model that widens the overlay, above all a directory bind of /etc/popcorntv."""
    raw = run(
        [
            "docker",
            "--host",
            "unix:///var/run/docker.sock",
            "compose",
            "--project-name",
            "popcorntv-pi-staging",
            "--env-file",
            "/dev/null",
            "-f",
            str(stage / "compose.yml"),
            "-f",
            str(stage / "compose.retrieval.yml"),
            "config",
            "--format",
            "json",
        ]
    )
    services = json.loads(raw)["services"]
    for name, service in services.items():
        for volume in service.get("volumes", []):
            source = str(volume.get("source", ""))
            if source in ("/", "/etc", "/run") or (
                source.startswith("/etc/popcorntv")
                and (name != "popcorntv" or source != "/" + CONFIG)
            ):
                raise CheckRefusal("overlay_mount_refused")
    server = services["popcorntv"]
    expected = {
        "/" + RUN: True,
        "/" + CONFIG: True,
        paths[0]: False,  # shared eviction mount
        paths[1]: True,  # native writer root
    }
    observed: dict[str, bool] = {}
    for volume in server.get("volumes", []):
        source, target = volume.get("source"), volume.get("target")
        if source in BASE_SOURCES:
            continue
        if volume.get("type") != "bind" or source != target or source in observed:
            raise CheckRefusal("overlay_mount_refused")
        observed[str(source)] = volume.get("read_only") is True
    if (
        observed != expected
        or server.get("user") != "1000:1000"
        or server.get("environment", {}).get("RETRIEVAL_ENABLED") != "1"
    ):
        raise CheckRefusal("overlay_model_unexpected")


def check(
    stage: Path, generation: str, *, root: Path = ROOT, run: Run = _run
) -> list[str]:
    config = read_config(root)
    check_unit(generation, run)
    check_sockets(root, config)
    paths = storage_paths(config, run)
    # The overlay reads these two variables; Compose inherits them for `config`.
    for key, path in zip(ENVIRONMENT, paths, strict=True):
        os.environ[key] = path
    check_model(stage, paths, run)
    return paths


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("pi-staging.retrieval_refused:arguments_invalid", file=sys.stderr)
        return 2
    try:
        paths = check(Path(argv[0]), argv[1])
    except CheckRefusal as error:
        print(f"pi-staging.retrieval_refused:{error}", file=sys.stderr)
        return 1
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        subprocess.SubprocessError,
    ):
        print("pi-staging.retrieval_refused:retrieval_unconfirmed", file=sys.stderr)
        return 1
    print("\n".join(paths))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
