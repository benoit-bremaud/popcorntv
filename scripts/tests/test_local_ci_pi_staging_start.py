"""Run the guarded staging entry point with synthetic host observations."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2] / "deploy/pi-staging/start.sh"
TAILNET_IP = "100.100.10.20"
STAGE_HOST = "popcorntv-staging.bb-homelab.local"
APP_IMAGE = "sha256:" + "a" * 64
CADDY_IMAGE = "popcorntv-caddy@sha256:" + "b" * 64
GUARD_LABEL = "io.popcorntv.retrieval.quota-guard.version"


def guarded_config():
    return {
        "Labels": {GUARD_LABEL: "1"},
        "Entrypoint": ["/usr/local/bin/server-quota-guard"],
        "Cmd": None,
        "Healthcheck": {"Test": ["CMD", "/usr/local/bin/server-health-guard"]},
    }


class PiStagingStartTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.stage = self.root / "pi staging"
        self.stage.mkdir()
        self.script = self.stage / SOURCE.name
        self.installed_caddyfile = self.root / "installed-Caddyfile"
        self.installed_caddyfile.write_text("reviewed Caddyfile")
        (self.stage / "Caddyfile").write_text("reviewed Caddyfile")
        self.script.write_text(
            SOURCE.read_text().replace(
                "/mnt/appdata/popcorntv-staging/Caddyfile",
                str(self.installed_caddyfile),
            )
        )
        (self.stage / "compose.yml").touch()
        (self.stage / "check-storage.sh").write_text("""
printf '%s\\n' storage >> "$FIXTURE_LOG"
exit "${FIXTURE_STORAGE_CODE:-0}"
""")
        self.log = self.root / "calls.log"
        binaries = self.root / "bin"
        binaries.mkdir()
        commands = {
            "tailscale": '''[ "$*" = 'ip -4' ] || exit 2
printf '%s\\n' tailscale >> "$FIXTURE_LOG"
[ "${FIXTURE_TAILSCALE_CODE:-0}" = 0 ] || exit 2
printf '%s\\n' "$FIXTURE_TAILSCALE_IP"''',
            "ip": '''[ "$*" = '-j -4 addr show dev tailscale0' ] || exit 2
printf '%s\\n' interface >> "$FIXTURE_LOG"
printf '%s\\n' "$FIXTURE_INTERFACE"''',
            "docker": """[ -z "${DOCKER_CONTEXT+x}${DOCKER_HOST+x}" ] || exit 2
[ "$1:$2" = '--host:unix:///var/run/docker.sock' ] || exit 2
if [ "$3" = image ] && [ "$4" = inspect ]; then
    printf 'inspect:%s\\n' "$7" >> "$FIXTURE_LOG"
    case "$7" in
        "$PCTV_STAGE_IMAGE") printf '%s\\n' "$FIXTURE_APP_IMAGE" ;;
        "$PCTV_STAGE_CADDY_IMAGE") printf '%s\\n' "$FIXTURE_CADDY_IMAGE" ;;
        *) exit 2 ;;
    esac
else
    printf '%s\\n' docker "$@" >> "$FIXTURE_LOG"
fi""",
        }
        for name, body in commands.items():
            binary = binaries / name
            binary.write_text("#!/bin/sh\n" + body + "\n")
            binary.chmod(0o700)
        self.env = dict(
            os.environ,
            PATH=f"{binaries}:{os.defpath}",
            FIXTURE_LOG=str(self.log),
            PCTV_STAGE_HOST=STAGE_HOST,
            PCTV_STAGE_TAILNET_IP=TAILNET_IP,
            FIXTURE_TAILSCALE_IP=TAILNET_IP,
            FIXTURE_INTERFACE=json.dumps([{"addr_info": [{"local": TAILNET_IP}]}]),
            PCTV_STAGE_IMAGE=APP_IMAGE,
            PCTV_STAGE_CADDY_IMAGE=CADDY_IMAGE,
            FIXTURE_APP_IMAGE=json.dumps(
                {
                    "id": APP_IMAGE,
                    "os": "linux",
                    "architecture": "arm64",
                    "digests": [],
                    "config": guarded_config(),
                }
            ),
            FIXTURE_CADDY_IMAGE=json.dumps(
                {
                    "id": "sha256:" + "c" * 64,
                    "os": "linux",
                    "architecture": "arm64",
                    "digests": [CADDY_IMAGE],
                }
            ),
            DOCKER_CONTEXT="unrelated-context",
            DOCKER_HOST="tcp://unrelated.invalid:2375",
        )

    def launch(self, **observations):
        self.log.write_text("")
        return subprocess.run(
            ["sh", str(self.script)],
            cwd=self.root,
            env=dict(self.env, **observations),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )

    def test_matching_address_launches_only_staging_on_local_daemon(self):
        result = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.log.read_text().splitlines(),
            [
                "storage",
                "tailscale",
                "interface",
                f"inspect:{APP_IMAGE}",
                f"inspect:{CADDY_IMAGE}",
                "docker",
                "--host",
                "unix:///var/run/docker.sock",
                "compose",
                "--project-name",
                "popcorntv-pi-staging",
                "--env-file",
                "/dev/null",
                "-f",
                str(self.stage / "compose.yml"),
                "up",
                "-d",
                "--wait",
            ],
        )

    def test_refuses_empty_wildcard_lan_ipv6_and_other_tailnet_addresses(self):
        for address in ("", "0.0.0.0", "192.168.1.20", "::", "100.100.10.21"):
            with self.subTest(address=address):
                self.assert_ingress_refused(self.launch(PCTV_STAGE_TAILNET_IP=address))

    def test_reported_address_must_also_be_assigned_to_tailscale0(self):
        self.assert_ingress_refused(
            self.launch(FIXTURE_INTERFACE='[{"addr_info": []}]')
        )

    def test_refuses_other_hosts_and_malformed_values_before_host_checks(self):
        for host in (
            "",
            "bb-homelab",
            "popcorntv.bb-homelab.local",
            "other.bb-homelab.local",
            f"{STAGE_HOST}:8443",
            f"{STAGE_HOST}.",
            f"{STAGE_HOST}\nother",
        ):
            with self.subTest(host=host):
                result = self.launch(PCTV_STAGE_HOST=host)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(
                    result.stderr.strip(),
                    "pi-staging.ingress_refused:stage_host_invalid",
                )
                self.assertEqual(self.log.read_text(), "")

    def test_refuses_unavailable_or_malformed_host_observations(self):
        for observation in (
            {"FIXTURE_TAILSCALE_CODE": "2"},
            {"FIXTURE_INTERFACE": "invalid"},
        ):
            with self.subTest(observation=observation):
                self.assert_ingress_refused(self.launch(**observation))

    def test_storage_failure_prevents_network_checks_and_compose(self):
        result = self.launch(FIXTURE_STORAGE_CODE="1")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.log.read_text().splitlines(), ["storage"])

    def test_refuses_an_installed_caddyfile_that_differs_from_the_checkout(self):
        self.installed_caddyfile.write_text("stale Caddyfile")
        result = self.launch()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            result.stderr.strip(), "pi-staging.ingress_refused:caddyfile_mismatch"
        )
        self.assertEqual(self.log.read_text().splitlines(), ["storage"])

    def test_refuses_an_app_image_with_the_wrong_raw_identity(self):
        result = self.launch(
            FIXTURE_APP_IMAGE=json.dumps(
                {
                    "id": "sha256:" + "d" * 64,
                    "os": "linux",
                    "architecture": "arm64",
                    "digests": [],
                }
            )
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("app_identity_unconfirmed", result.stderr)
        self.assertNotIn("compose", self.log.read_text().splitlines())

    def test_refuses_a_mutable_tag_before_compose(self):
        result = self.launch(PCTV_STAGE_CADDY_IMAGE="popcorntv-caddy:latest")
        self.assertEqual(result.returncode, 1)
        self.assertIn("caddy_immutable_reference_required", result.stderr)
        self.assertNotIn("compose", self.log.read_text().splitlines())

    def test_refuses_wrong_platform_or_an_unbound_manifest_before_compose(self):
        for architecture, digests in (
            ("amd64", [CADDY_IMAGE]),
            ("arm64", []),
            ("arm64", CADDY_IMAGE),
        ):
            with self.subTest(architecture=architecture, digests=digests):
                result = self.launch(
                    FIXTURE_CADDY_IMAGE=json.dumps(
                        {
                            "id": "sha256:" + "b" * 64,
                            "os": "linux",
                            "architecture": architecture,
                            "digests": digests,
                        }
                    )
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn("caddy_identity_unconfirmed", result.stderr)
                self.assertNotIn("compose", self.log.read_text().splitlines())

    def install_checker(self, code=0):
        (self.stage / "check-retrieval.py").write_text(f"""import os, sys
with open(os.environ["FIXTURE_LOG"], "a") as log:
    log.write("check:" + ":".join(sys.argv[1:]) + "\\n")
if {code}:
    sys.exit({code})
print("/srv/writer")
""")

    def test_retrieval_mode_checks_then_starts_with_the_overlay(self):
        self.install_checker()
        result = self.launch(
            PCTV_STAGE_RETRIEVAL="1", PCTV_RETRIEVAL_GENERATION="a" * 32
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.log.read_text().splitlines()
        self.assertEqual(calls[5], f"check:{self.stage}:{'a' * 32}")
        self.assertEqual(
            calls[-7:],
            [
                "-f",
                str(self.stage / "compose.yml"),
                "-f",
                str(self.stage / "compose.retrieval.yml"),
                "up",
                "-d",
                "--wait",
            ],
        )

    def test_retrieval_mode_exports_the_checked_path_to_compose(self):
        self.install_checker()
        docker = self.root / "bin/docker"
        docker.write_text(
            docker.read_text().replace(
                'printf \'%s\\n\' docker "$@" >> "$FIXTURE_LOG"',
                "printf '%s\\n' \"env:$PCTV_RETRIEVAL_WRITER:"
                '${PCTV_RETRIEVAL_APPLICATION-unset}" >> "$FIXTURE_LOG"',
            )
        )
        result = self.launch(
            PCTV_STAGE_RETRIEVAL="1", PCTV_RETRIEVAL_GENERATION="a" * 32
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.log.read_text().splitlines()[-1],
            "env:/srv/writer:unset",
        )

    def launch_retrieval(self, config):
        self.install_checker()
        return self.launch(
            PCTV_STAGE_RETRIEVAL="1",
            PCTV_RETRIEVAL_GENERATION="a" * 32,
            FIXTURE_APP_IMAGE=json.dumps(
                {
                    "id": APP_IMAGE,
                    "os": "linux",
                    "architecture": "arm64",
                    "digests": [],
                    "config": config,
                }
            ),
        )

    def assert_guard_refused(self, result):
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            result.stderr.strip(),
            "pi-staging.image_refused:retrieval_guard_unconfirmed",
        )
        calls = self.log.read_text().splitlines()
        self.assertNotIn("compose", calls)
        self.assertFalse(any(call.startswith("check:") for call in calls))

    def test_retrieval_mode_accepts_an_empty_command_list(self):
        config = guarded_config()
        config["Cmd"] = []
        result = self.launch_retrieval(config)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_retrieval_mode_refuses_a_wrong_guard_label_version(self):
        for version in ("0", "2", ""):
            with self.subTest(version=version):
                config = guarded_config()
                config["Labels"] = {GUARD_LABEL: version}
                self.assert_guard_refused(self.launch_retrieval(config))

    def test_retrieval_mode_refuses_a_missing_guard_label(self):
        # The lookup is a subscript, so the refusal carries the generic identity category.
        config = guarded_config()
        config["Labels"] = {}
        result = self.launch_retrieval(config)
        self.assertEqual(result.returncode, 1)
        self.assertIn("app_identity_unconfirmed", result.stderr)
        self.assertNotIn("compose", self.log.read_text().splitlines())

    def test_retrieval_mode_refuses_a_wrong_entrypoint(self):
        for entrypoint in (
            None,
            ["/usr/local/bin/node"],
            ["/usr/local/bin/server-quota-guard", "x"],
        ):
            with self.subTest(entrypoint=entrypoint):
                config = guarded_config()
                config["Entrypoint"] = entrypoint
                self.assert_guard_refused(self.launch_retrieval(config))

    def test_retrieval_mode_refuses_a_non_empty_command(self):
        config = guarded_config()
        config["Cmd"] = ["node", "server.js"]
        self.assert_guard_refused(self.launch_retrieval(config))

    def test_retrieval_mode_refuses_a_wrong_healthcheck(self):
        for healthcheck in (
            {"Test": ["CMD", "/usr/local/bin/other-guard"]},
            {"Test": ["CMD-SHELL", "/usr/local/bin/server-health-guard"]},
            {"Test": ["NONE"]},
        ):
            with self.subTest(healthcheck=healthcheck):
                config = guarded_config()
                config["Healthcheck"] = healthcheck
                self.assert_guard_refused(self.launch_retrieval(config))

    def test_retrieval_mode_refuses_an_image_without_a_config_section(self):
        self.install_checker()
        result = self.launch(
            PCTV_STAGE_RETRIEVAL="1",
            PCTV_RETRIEVAL_GENERATION="a" * 32,
            FIXTURE_APP_IMAGE=json.dumps(
                {
                    "id": APP_IMAGE,
                    "os": "linux",
                    "architecture": "arm64",
                    "digests": [],
                }
            ),
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("app_identity_unconfirmed", result.stderr)
        self.assertNotIn("compose", self.log.read_text().splitlines())

    def test_default_mode_does_not_require_the_guard(self):
        result = self.launch(
            FIXTURE_APP_IMAGE=json.dumps(
                {
                    "id": APP_IMAGE,
                    "os": "linux",
                    "architecture": "arm64",
                    "digests": [],
                    "config": {"Labels": {}, "Entrypoint": ["node"], "Cmd": ["x"]},
                }
            )
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_retrieval_check_failure_prevents_compose(self):
        self.install_checker(code=1)
        result = self.launch(PCTV_STAGE_RETRIEVAL="1")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("compose", self.log.read_text().splitlines())

    def test_refuses_an_unknown_retrieval_mode_before_any_check(self):
        for mode in ("", "yes", "2", "1 "):
            with self.subTest(mode=mode):
                result = self.launch(PCTV_STAGE_RETRIEVAL=mode)
                if mode == "":
                    self.assertEqual(result.returncode, 0, result.stderr)
                    continue
                self.assertEqual(result.returncode, 1)
                self.assertEqual(
                    result.stderr.strip(), "pi-staging.retrieval_refused:mode_invalid"
                )
                self.assertEqual(self.log.read_text(), "")

    def assert_ingress_refused(self, result):
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            result.stderr.strip(), "pi-staging.ingress_refused:tailnet_ipv4_unconfirmed"
        )
        self.assertNotIn("docker", self.log.read_text().splitlines())
