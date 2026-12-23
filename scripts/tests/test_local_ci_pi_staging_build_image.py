"""Exercise the Pi build command with a real Git archive and a Docker boundary fixture."""

import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2] / "deploy/pi-staging/build-image.sh"
IMAGE_ID = "sha256:" + "a" * 64
GUARD_LABEL = "io.popcorntv.retrieval.quota-guard.version"


class PiStagingBuildImageTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.git("init", "--quiet")
        (self.root / "Dockerfile").write_text("FROM scratch\n")
        self.git("add", "Dockerfile")
        self.git(
            "-c",
            "user.name=Build fixture",
            "-c",
            "user.email=build@example.test",
            "commit",
            "--quiet",
            "-m",
            "fixture",
        )
        self.revision = self.git("rev-parse", "HEAD")
        self.version = self.revision[:12]
        self.archive = self.root / "reviewed release.tar"
        self.git("archive", "--format=tar", f"--output={self.archive}", self.revision)
        self.log = self.root / "docker.jsonl"
        binaries = self.root / "bin"
        binaries.mkdir()
        docker = binaries / "docker"
        docker.write_text("""#!/usr/bin/env python3
import hashlib
import json
import os
from pathlib import Path
import sys

arguments = sys.argv[1:]
if any(key in os.environ for key in ('BUILDX_BUILDER', 'DOCKER_CONTEXT', 'DOCKER_HOST')):
    sys.exit('unexpected Docker context')
invocation = {'args': arguments}
if arguments[2] == 'build':
    invocation['archive'] = hashlib.sha256(sys.stdin.buffer.read()).hexdigest()
    iidfile = arguments.index('--iidfile') + 1
    Path(arguments[iidfile]).write_text(os.environ['FIXTURE_BUILT_ID'])
    arguments[iidfile] = '<build-id-file>'
with open(os.environ['FIXTURE_LOG'], 'a') as log:
    print(json.dumps(invocation), file=log)
if arguments[2:4] == ['image', 'inspect']:
    if os.environ.get('FIXTURE_INSPECT_FAIL') == '1':
        sys.exit(1)
    print(os.environ['FIXTURE_IMAGE'])
""")
        docker.chmod(0o700)
        self.image = {
            "Id": IMAGE_ID,
            "Os": "linux",
            "Architecture": "arm64",
            "Config": {
                "Labels": {"org.opencontainers.image.revision": self.revision},
                "Env": ["NODE_ENV=production", f"APP_VERSION={self.version}"],
            },
        }
        self.env = dict(
            os.environ,
            PATH=f"{binaries}:{os.defpath}",
            FIXTURE_LOG=str(self.log),
            FIXTURE_BUILT_ID=IMAGE_ID,
            BUILDX_BUILDER="unrelated",
            DOCKER_CONTEXT="unrelated",
            DOCKER_HOST="tcp://unrelated.invalid:2375",
        )

    def git(self, *args):
        return subprocess.check_output(
            ["git", *args],
            cwd=self.root,
            text=True,
            timeout=5,
        ).strip()

    def build(self, archive=None, checksum=None, extra=(), **observations):
        self.log.write_text("")
        archive = archive or self.archive
        if checksum is None:
            checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
        return subprocess.run(
            ["sh", str(SOURCE), str(archive), checksum, *extra],
            cwd=self.root,
            env=dict(self.env, FIXTURE_IMAGE=json.dumps(self.image), **observations),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )

    def test_builds_the_archived_commit_with_the_app_version_on_arm64(self):
        # Control the build clock instead of sampling the host clock after Docker returns.
        date = self.root / "bin/date"
        date.write_text(
            "#!/bin/sh\n"
            '[ "$#" -eq 2 ] && [ "$1" = -u ] && [ "$2" = +%F ] || exit 1\n'
            'echo "$FIXTURE_BUILD_DATE"\n'
        )
        date.chmod(0o755)
        for day in ("2024-12-31", "2025-01-01"):
            with self.subTest(day=day):
                self.assert_archived_build(day)

    def assert_archived_build(self, day):
        result = self.build(FIXTURE_BUILD_DATE=day)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), IMAGE_ID)
        tag = f"popcorntv:git-{self.revision}-arm64"
        daemon = ["--host", "unix:///var/run/docker.sock"]
        self.assertEqual(
            [json.loads(line) for line in self.log.read_text().splitlines()],
            [
                {
                    "args": [
                        *daemon,
                        "build",
                        "--iidfile",
                        "<build-id-file>",
                        "--platform",
                        "linux/arm64",
                        "--label",
                        f"org.opencontainers.image.revision={self.revision}",
                        "--build-arg",
                        f"APP_VERSION={self.version}",
                        "--build-arg",
                        f"APT_UPGRADE_DATE={day}",
                        "--tag",
                        tag,
                        "-",
                    ],
                    "archive": hashlib.sha256(self.archive.read_bytes()).hexdigest(),
                },
                {
                    "args": [
                        *daemon,
                        "image",
                        "inspect",
                        "--format",
                        "{{json .}}",
                        IMAGE_ID,
                    ]
                },
            ],
        )

    def test_uses_the_archive_commit_after_the_checkout_advances(self):
        self.git(
            "-c",
            "user.name=Build fixture",
            "-c",
            "user.email=build@example.test",
            "commit",
            "--quiet",
            "--allow-empty",
            "-m",
            "later fixture commit",
        )
        self.assertNotEqual(self.git("rev-parse", "HEAD")[:12], self.version)
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"APP_VERSION={self.version}", self.log.read_text())

    def test_refuses_a_caller_supplied_version_before_build(self):
        result = self.build(extra=("deadbeef1234",))
        self.assertEqual(result.returncode, 2)
        self.assertIn("Usage:", result.stderr)
        self.assertEqual(self.log.read_text(), "")

    def test_refuses_failed_image_inspection_without_printing_an_id(self):
        result = self.build(FIXTURE_INSPECT_FAIL="1")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("artifact_version_unconfirmed", result.stderr)

    def test_refuses_payload_changes_even_when_the_git_header_matches(self):
        original = self.archive.read_bytes()
        modified = self.root / "modified release.tar"
        modified.write_bytes(original.replace(b"FROM scratch", b"FROM changed", 1))
        self.assertNotEqual(original, modified.read_bytes())
        with modified.open("rb") as archive:
            version = subprocess.check_output(
                ["git", "get-tar-commit-id"],
                stdin=archive,
                text=True,
                timeout=5,
            ).strip()
        self.assertEqual(version, self.revision)
        result = self.build(
            archive=modified, checksum=hashlib.sha256(original).hexdigest()
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("archive_digest_mismatch", result.stderr)
        self.assertEqual(self.log.read_text(), "")

    def test_refuses_a_malformed_expected_digest_before_build(self):
        result = self.build(checksum="x" * 64)
        self.assertEqual(result.returncode, 2)
        self.assertIn("archive_digest_unconfirmed", result.stderr)
        self.assertEqual(self.log.read_text(), "")

    def test_refuses_an_archive_without_a_git_commit_before_build(self):
        invalid = self.root / "invalid.tar"
        invalid.write_bytes(b"not a Git archive")
        result = self.build(archive=invalid)
        self.assertEqual(result.returncode, 2)
        self.assertIn("archive_revision_unconfirmed", result.stderr)
        self.assertEqual(self.log.read_text(), "")

    def test_refuses_a_built_image_that_falls_back_to_dev(self):
        self.image["Config"]["Env"] = ["APP_VERSION=dev"]
        result = self.build()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("artifact_version_unconfirmed", result.stderr)

    def test_refuses_a_built_image_that_claims_another_archived_revision(self):
        self.image["Config"]["Labels"]["org.opencontainers.image.revision"] = "b" * 40
        result = self.build()
        self.assertEqual(result.returncode, 1)
        self.assertIn("artifact_version_unconfirmed", result.stderr)

    def test_refuses_an_amd64_image(self):
        self.image["Architecture"] = "amd64"
        result = self.build()
        self.assertEqual(result.returncode, 1)
        self.assertIn("artifact_version_unconfirmed", result.stderr)

    def retrieval(self):
        config = self.image["Config"]
        config["Labels"][GUARD_LABEL] = "1"
        config["Entrypoint"] = ["/usr/local/bin/server-quota-guard"]
        config["Cmd"] = None
        config["Healthcheck"] = {"Test": ["CMD", "/usr/local/bin/server-health-guard"]}
        self.env["PCTV_STAGE_RETRIEVAL"] = "1"

    def assert_guard_refused(self, result):
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn(
            "pi-staging.build_refused:retrieval_guard_unconfirmed", result.stderr
        )

    def test_builds_the_retrieval_runtime_target_with_its_own_tag(self):
        self.retrieval()
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), IMAGE_ID)
        arguments = json.loads(self.log.read_text().splitlines()[0])["args"]
        self.assertEqual(
            arguments[arguments.index("build") + 1 :][:2],
            ["--target", "retrieval-runtime"],
        )
        self.assertEqual(
            arguments[arguments.index("--tag") + 1],
            f"popcorntv:git-{self.revision}-retrieval-arm64",
        )
        self.assertEqual(arguments[-1], "-")

    def test_retrieval_accepts_an_empty_command_list(self):
        self.retrieval()
        self.image["Config"]["Cmd"] = []
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_retrieval_refuses_a_missing_guard_label(self):
        self.retrieval()
        del self.image["Config"]["Labels"][GUARD_LABEL]
        self.assert_guard_refused(self.build())

    def test_retrieval_refuses_a_wrong_guard_label_version(self):
        self.retrieval()
        self.image["Config"]["Labels"][GUARD_LABEL] = "2"
        self.assert_guard_refused(self.build())

    def test_retrieval_refuses_a_wrong_entrypoint(self):
        self.retrieval()
        for entrypoint in (
            None,
            ["/usr/local/bin/node"],
            ["/usr/local/bin/server-quota-guard", "x"],
        ):
            with self.subTest(entrypoint=entrypoint):
                self.image["Config"]["Entrypoint"] = entrypoint
                self.assert_guard_refused(self.build())

    def test_retrieval_refuses_a_non_empty_command(self):
        self.retrieval()
        self.image["Config"]["Cmd"] = ["node", "server.js"]
        self.assert_guard_refused(self.build())

    def test_retrieval_refuses_a_wrong_or_missing_healthcheck(self):
        self.retrieval()
        for healthcheck in (
            {"Test": ["CMD", "/usr/local/bin/other-guard"]},
            {"Test": ["CMD-SHELL", "/usr/local/bin/server-health-guard"]},
            {"Test": ["NONE"]},
        ):
            with self.subTest(healthcheck=healthcheck):
                self.image["Config"]["Healthcheck"] = healthcheck
                self.assert_guard_refused(self.build())

    def test_retrieval_refuses_an_image_without_a_healthcheck_section(self):
        # A missing key is a KeyError, reported under the generic artifact category.
        for healthcheck in (None, {}):
            with self.subTest(healthcheck=healthcheck):
                self.retrieval()
                if healthcheck is None:
                    del self.image["Config"]["Healthcheck"]
                else:
                    self.image["Config"]["Healthcheck"] = healthcheck
                result = self.build()
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertIn("artifact_version_unconfirmed", result.stderr)

    def test_retrieval_still_refuses_a_wrong_revision_when_the_guard_is_valid(self):
        self.retrieval()
        self.image["Config"]["Labels"]["org.opencontainers.image.revision"] = "b" * 40
        result = self.build()
        self.assertEqual(result.returncode, 1)
        self.assertIn("artifact_version_unconfirmed", result.stderr)

    def test_refuses_an_unknown_retrieval_mode_before_any_docker_call(self):
        for mode in ("yes", "2", "1 ", "true"):
            with self.subTest(mode=mode):
                self.env["PCTV_STAGE_RETRIEVAL"] = mode
                result = self.build()
                self.assertEqual(result.returncode, 2)
                self.assertIn("pi-staging.build_refused:mode_invalid", result.stderr)
                self.assertEqual(self.log.read_text(), "")

    def test_default_target_and_no_guard_requirement_when_retrieval_is_unset_or_zero(
        self,
    ):
        for mode in (None, "0"):
            with self.subTest(mode=mode):
                self.env.pop("PCTV_STAGE_RETRIEVAL", None)
                if mode is not None:
                    self.env["PCTV_STAGE_RETRIEVAL"] = mode
                result = self.build()
                self.assertEqual(result.returncode, 0, result.stderr)
                arguments = json.loads(self.log.read_text().splitlines()[0])["args"]
                self.assertNotIn("--target", arguments)
                self.assertEqual(
                    arguments[arguments.index("--tag") + 1],
                    f"popcorntv:git-{self.revision}-arm64",
                )
