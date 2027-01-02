#!/usr/bin/env python3
"""Run local checks and serialize exact-head gate/merge operations for one clone."""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
ATTEST = ['sh', str(ROOT / 'scripts/attest.sh')]
SEMGREP = 'semgrep/semgrep:1.181.0@sha256:81474464c1f07483ba0682a44787fd93c91397419762a04abe2bafaae396304b'
REPORT = None
PYTHON_SOURCES = ('scripts/local_discovery.py', 'scripts/check_python_tests.py',
                  'scripts/retrieval_client.py', 'scripts/tests/test_retrieval_client.py',
                  'scripts/retrieval_dispatch.py', 'scripts/tests/test_retrieval_dispatch.py',
                  'scripts/retrieval_registration.py', 'scripts/tests/test_retrieval_registration.py',
                  'scripts/retrieval_mounts.py', 'scripts/tests/test_retrieval_mounts.py',
                  'scripts/retrieval_view.py', 'scripts/tests/test_retrieval_view.py',
                  'scripts/retrieval_network.py', 'scripts/tests/test_retrieval_network.py',
                  'scripts/retrieval_writer.py', 'scripts/tests/test_retrieval_writer.py',
                  'scripts/retrieval_session.py', 'scripts/tests/test_retrieval_session.py', 'scripts/retrieval_session_steps.py', 'scripts/retrieval_session_config.py',
                  'scripts/tests/test_retrieval_session_config.py', 'scripts/tests/test_retrieval_session_start.py',
                  'scripts/retrieval_session_engine.py', 'scripts/tests/test_retrieval_session_engine.py',
                  'scripts/retrieval_session_files.py', 'scripts/tests/test_retrieval_session_files.py',
                  'scripts/retrieval_session_film.py', 'scripts/tests/test_retrieval_session_film.py',
                  'scripts/retrieval_session_layout.py', 'scripts/tests/test_retrieval_session_layout.py',
                  'scripts/retrieval_session_containers.py', 'scripts/tests/test_retrieval_session_containers.py',
                  'scripts/retrieval_session_store.py', 'scripts/tests/test_retrieval_session_store.py',
                  'scripts/retrieval_lifetime.py', 'scripts/tests/test_retrieval_lifetime.py',
                  'scripts/retrieval_service.py', 'scripts/tests/test_retrieval_service.py',
                  'scripts/install_retrieval_engine.py',
                  'scripts/tests/test_install_retrieval_engine.py',
                  'scripts/replace_retrieval_engine.py',
                  'scripts/tests/test_replace_retrieval_engine.py',
                  'scripts/retrieval_tracked.py',
                  'scripts/tests/test_retrieval_tracked.py',
                  'deploy/pi-staging/check-retrieval.py',
                  'scripts/retrieval_removal.py', 'scripts/tests/test_retrieval_removal.py',
                  'scripts/retrieval_archive.py', 'scripts/tests/test_retrieval_archive.py',
                  'scripts/retrieval_retirement.py', 'scripts/tests/test_retrieval_retirement.py',
                  'scripts/tests/test_retrieval_retirement_packet.py',
                  'scripts/retrieval_metainfo.py', 'scripts/tests/test_retrieval_metainfo.py',
                  'scripts/retrieval_relocation.py', 'scripts/tests/test_retrieval_relocation.py',
                  'scripts/retrieval_control.py', 'scripts/tests/test_retrieval_control.py',
                  'scripts/retrieval_authority.py', 'scripts/tests/test_retrieval_authority.py',
                  'scripts/retrieval_rate_grant.py', 'scripts/tests/test_retrieval_rate_grant.py',
                  'scripts/retrieval_promotion.py', 'scripts/tests/test_retrieval_promotion.py',
                  'scripts/retrieval_creation.py', 'scripts/tests/test_retrieval_creation.py',
                  'scripts/retrieval_native_socket.py', 'scripts/tests/test_retrieval_native_socket.py',
                  'scripts/retrieval_native_launch.py', 'scripts/tests/test_retrieval_native_launch.py',
                  'scripts/retrieval_native_lifetime.py', 'scripts/tests/test_retrieval_native_lifetime.py',
                  'scripts/retrieval_native_config.py', 'scripts/tests/test_retrieval_native_config.py',
                  'scripts/retrieval_native_service.py', 'scripts/tests/test_retrieval_native_service.py',
                  'scripts/tests/native_service_fixture.py',
                  'scripts/tests/native_control_fixture.py',
                  'scripts/retrieval_native_registration.py', 'scripts/tests/test_retrieval_native_registration.py',
                  'scripts/tests/native_registration_fixture.py',
                  'scripts/retrieval_film.py', 'scripts/tests/test_retrieval_film.py',
                  'scripts/retrieval_indexer.py', 'scripts/tests/test_retrieval_indexer.py',
                  'scripts/tests/test_retrieval_indexer_runtime.py',
                  'scripts/retrieval_native_preparation.py', 'scripts/tests/test_retrieval_native_preparation.py',
                  'scripts/tests/native_preparation_fixture.py',
                  'scripts/retrieval_source_pin.py', 'scripts/tests/test_retrieval_source_pin.py',
                  'scripts/retrieval_runtime.py', 'scripts/tests/test_retrieval_writable_runtime.py',
                  'scripts/retrieval_readonly_runtime.py', 'scripts/tests/test_retrieval_readonly_runtime.py',
                  'scripts/retrieval_quota_reader.py', 'scripts/tests/test_retrieval_quota_reader.py',
                  'scripts/tests/source_pin_fixture.py',
                  'scripts/tests/test_retrieval_object_retirement.py',
                  'scripts/tests/test_retrieval_launch.py',
                  'scripts/cache_quota_inspection.py', 'scripts/tests/test_cache_quota_inspection.py',
                  'scripts/cache_quota_qualification.py', 'scripts/tests/test_cache_quota_qualification.py',
                  'scripts/cache_quota_guard.py', 'scripts/tests/test_cache_quota_guard.py',
                  'scripts/tests/test_discovery.py', 'scripts/tests/test_python_completeness.py',
                  'scripts/tests/test_discovery_runtime.py')
# test-local-ci.py already runs these unittest suites. Include them in both Ruff tiers.
RUFF_SOURCES = PYTHON_SOURCES + tuple(
    path.relative_to(ROOT).as_posix()
    for path in sorted((ROOT / 'scripts/tests').glob('test_local_ci_pi_staging_*.py'))
)
# Everything that builds, scans, runs or tests the discovery images and their controller, including
# the pinned toolchain and the scanner configuration, so a changed scanner cannot exempt itself.
DISCOVERY_PATHS = ('deploy/local-discovery/', 'scripts/local_discovery.py', 'scripts/check_python_tests.py',
                   'scripts/tests/', 'scripts/local-ci.py', 'pyproject.toml', 'uv.lock', 'mise.toml', 'mise.lock',
                   'justfile', 'Makefile', '.hadolint.yaml', '.trivyignore.yaml', '.dockerignore')


def output(*cmd):
    """Capture machine-readable output; leave stderr visible for ordinary local checks."""
    return subprocess.check_output(cmd, text=True, cwd=ROOT).strip()


def invoke(cmd, env=None):
    started = time.monotonic()
    print('local-ci: start ' + cmd[0] + ' ' + (cmd[1] if len(cmd) > 1 else ''), flush=True)
    if REPORT is None:
        code = subprocess.run(cmd, cwd=ROOT, env=env).returncode
    else:
        number = len(list(REPORT.glob('step-*.log'))) + 1
        with (REPORT / f'step-{number:02d}.log').open('w') as log:
            with subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True) as process:
                for line in process.stdout:
                    print(line, end='', flush=True)
                    log.write(line)
                code = process.wait()
        with (REPORT / 'steps.jsonl').open('a') as stream:
            stream.write(json.dumps({'command': cmd, 'exit': code,
                                     'seconds': round(time.monotonic()-started, 3)}) + '\n')
    print(f'local-ci: exit={code} seconds={time.monotonic()-started:.2f}', flush=True)
    return code == 0


def runtime():
    expected = (ROOT / '.nvmrc').read_text().strip()
    if output('node', '--version') != 'v' + expected or output('pnpm', '--version') != '10.30.3':
        raise RuntimeError('wrong runtime; use mise x -- just <recipe>')


def fast():
    runtime()
    # Index scanning covers staged bytes, not an unstaged repair masking a staged secret.
    if not invoke(['gitleaks', 'git', '--staged', '--redact', '--no-banner']):
        return False
    files = subprocess.check_output(['git', 'diff', '--cached', '--name-only', '--diff-filter=ACMR', '-z'],
                                    cwd=ROOT).decode().split('\0')
    files = [name for name in files if name]
    if not files:
        return True
    # Avoid validating a working file different from what is about to be committed.
    for name in files:
        if subprocess.run(['git', 'diff', '--quiet', '--', name], cwd=ROOT).returncode:
            raise RuntimeError('partially staged file: stage its complete reviewed contents')
    good = invoke(['pnpm', 'exec', 'prettier', '--check', '--ignore-unknown', '--', *files])
    source = [f for f in files if Path(f).suffix in ('.ts', '.tsx', '.js', '.mjs', '.cjs')]
    if source:
        good = invoke(['pnpm', 'exec', 'eslint', '--', *source]) and good
    python_source = [name for name in files if name in RUFF_SOURCES]
    if python_source:
        prefix = ['uv', 'run', '--frozen', '--group', 'ci', 'ruff']
        good = invoke([*prefix, 'format', '--check', *python_source]) and good
        good = invoke([*prefix, 'check', *python_source]) and good
    return good


def check():
    runtime()
    env = dict(os.environ, FFMPEG_IT='1', PYTHONDONTWRITEBYTECODE='1', PYTEST_ADDOPTS='')
    if REPORT is not None:
        env['PCTV_DEPENDENCY_REPORT_DIR'] = str(REPORT / 'dependencies')
    (ROOT / 'coverage').mkdir(exist_ok=True)
    commands = [
        ['pnpm', 'install', '--frozen-lockfile'],
        ['pnpm', 'typecheck'], ['pnpm', 'lint'], ['pnpm', 'format:check'],
        ['python3', 'scripts/test-local-ci.py'],
        ['uv', 'sync', '--locked', '--group', 'ci'],
        ['just', 'retrieval-check'],
        ['just', 'retrieval-client-check'],
        ['uv', 'run', '--frozen', '--group', 'ci', 'ruff', 'check', *RUFF_SOURCES],
        ['uv', 'run', '--frozen', '--group', 'ci', 'ruff', 'format', '--check', *RUFF_SOURCES],
        ['uv', 'run', '--frozen', '--group', 'ci', 'mypy', *PYTHON_SOURCES],
        ['uv', 'run', '--frozen', '--group', 'ci', 'python', 'scripts/check_python_tests.py',
         '-q', 'scripts/tests/test_discovery.py', 'scripts/tests/test_python_completeness.py',
         'scripts/tests/test_cache_quota_inspection.py', '--cov=cache_quota_inspection',
         'scripts/tests/test_cache_quota_qualification.py', '--cov=cache_quota_qualification',
         'scripts/tests/test_cache_quota_guard.py', '--cov=cache_quota_guard',
         '--cov=local_discovery', '--cov=check_python_tests', '--cov-branch',
         '--cov-fail-under=90', '--cov-report=term', '--cov-report=json:coverage/python.json',
         '--cov-report=xml:coverage/python.xml'],
        ['lefthook', 'validate'], ['shellcheck', 'scripts/attest.sh', 'scripts/check-commit-msg.sh',
                                 'scripts/retrieval-f02-rule.sh', 'scripts/retrieval-upload.sh',
                                 'scripts/retrieval-network-read.sh'],
        ['gitleaks', 'git', '--redact', '--no-banner'],
        ['node', '--experimental-test-coverage',
         '--test-coverage-include=scripts/check-dependencies.mjs',
         '--test-coverage-lines=90', '--test-coverage-branches=80', '--test-coverage-functions=90',
         '--test-reporter=tap', '--test-reporter=lcov',
         '--test-reporter-destination=stdout', '--test-reporter-destination=coverage/dependencies.lcov',
         '--test', 'scripts/tests/check-dependencies.test.mjs'],
        ['node', 'scripts/check-dependencies.mjs'],
        ['node', '--experimental-test-coverage',
         '--test-coverage-include=scripts/check-design-tokens.mjs',
         '--test-coverage-lines=90', '--test-coverage-branches=80', '--test-coverage-functions=90',
         '--test-reporter=tap', '--test-reporter=lcov',
         '--test-reporter-destination=stdout', '--test-reporter-destination=coverage/design-tokens.lcov',
         '--test', 'scripts/tests/check-design-tokens.test.mjs'],
        ['node', 'scripts/check-design-tokens.mjs'],
        ['docker', 'run', '--rm', '--user', str(os.getuid()) + ':' + str(os.getgid()),
         '-e', 'SEMGREP_SEND_METRICS=off', '-e', 'SEMGREP_ENABLE_VERSION_CHECK=0',
         '-e', 'EIO_BACKEND=posix', '-v', str(ROOT) + ':/src:ro', '-w', '/src', SEMGREP,
         'semgrep', 'scan', '--config', 'p/javascript', '--config', 'p/typescript', '--config', 'p/nodejs',
         '--config', 'p/python',
         '--error', '--metrics', 'off', '--disable-version-check',
         '--exclude', '**/node_modules', '--exclude', '**/dist', '--exclude', '**/coverage',
         '--exclude', '.env*', '--exclude', '**/.env*'],
    ]
    good = True
    for command in commands:
        try:
            good = invoke(command, env) and good
        except OSError:
            print('local-ci: required tool unavailable: ' + command[0], file=sys.stderr)
            good = False
    for folder, package in (('packages/shared', '@popcorntv/shared'),
                            ('apps/server', '@popcorntv/server'), ('apps/web', '@popcorntv/web')):
        try:
            manifest = json.loads((ROOT / folder / 'package.json').read_text())
            if manifest.get('name') != package or not manifest.get('scripts', {}).get('test'):
                raise RuntimeError('missing required test package ' + package)
            # Fresh reports outside coverage are unaffected by Vitest's coverage cleanup.
            with tempfile.TemporaryDirectory(prefix='local-ci-vitest-') as temporary:
                report = Path(temporary) / 'tests.json'
                passed = invoke(['pnpm', '--filter', package, 'test', '--coverage', '--maxWorkers=4',
                                 '--allowOnly=false', '--reporter=default', '--reporter=json',
                                 '--outputFile=' + str(report)], env)
                data = json.loads(report.read_text())
                complete = data.get('success') is True and data.get('numTotalTests', 0) > 0
                complete = complete and data.get('numPassedTests') == data.get('numTotalTests')
                complete = complete and all(data.get(key, 0) == 0 for key in
                    ('numFailedTests', 'numPendingTests', 'numTodoTests', 'numFailedTestSuites'))
                if REPORT is not None:
                    (REPORT / (package.rsplit('/', 1)[1] + '-tests.json')).write_text(json.dumps(data))
                if not passed or not complete:
                    raise RuntimeError('failed, empty or incomplete test report for ' + package)
        except (OSError, ValueError, RuntimeError) as error:
            print('local-ci: ' + str(error), file=sys.stderr)
            good = False
    return good


@contextlib.contextmanager
def lock():
    """Share the lock across gate, merge and linked worktrees; never remove its inode."""
    common = Path(output('git', 'rev-parse', '--git-common-dir'))
    if not common.is_absolute():
        common = ROOT / common
    with (common / 'local-ci.lock').open('a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError('another local gate/merge operation holds the repository lock') from error
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def gate(base):
    global REPORT
    if base != 'origin/main':
        raise RuntimeError('only the trusted origin/main comparison base is supported')
    with lock():
        head = output(*ATTEST, 'head')
        report_root = Path(output('git', 'rev-parse', '--git-path', 'local-ci-runs'))
        if not report_root.is_absolute():
            report_root = ROOT / report_root
        report_root.mkdir(mode=0o700, exist_ok=True)
        REPORT = report_root / (time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()) + '-' + head + '-' + str(os.getpid()))
        REPORT.mkdir(mode=0o700)
        (REPORT / 'head').write_text(head + '\n')
        print('local-ci: retained evidence directory ' + str(REPORT), flush=True)
        # Abort before checks if pending cannot be confirmed. Do not claim to revoke older evidence.
        try:
            subprocess.run([*ATTEST, 'pending', head], cwd=ROOT, check=True)
        except BaseException:
            (REPORT / 'result').write_text('pending-unconfirmed\n')
            raise
        try:
            versions = {}
            for name, command in (
                ('node', ['node', '--version']), ('pnpm', ['pnpm', '--version']),
                ('python', ['python3', '--version']), ('git', ['git', '--version']),
                ('ffmpeg', ['ffmpeg', '-version']), ('docker', ['docker', '--version']),
                ('sonar-scanner', ['sonar-scanner', '--version']),
            ):
                versions[name] = output(*command)
                if not versions[name]:
                    raise RuntimeError('empty prerequisite version: ' + name)
            (REPORT / 'versions.json').write_text(json.dumps(versions, indent=2) + '\n')
            if not check():
                raise RuntimeError('required check failed')
            # The licensed Radarr rebuild and real-container journey run only for a diff that can
            # affect them (owner decision 2026-11-15, ADR-0036); LOCAL_CI_DISCOVERY=1 forces them on any
            # head, which is how #315 replays them on the merged epic. A rename lists both of its paths
            # and no name is quoted, so moving a file out of a discovery path still counts.
            changed = subprocess.check_output(
                ['git', 'diff', '--name-only', '--no-renames', '-z', base + '...' + head], cwd=ROOT).decode().split('\0')
            forced = os.environ.get('LOCAL_CI_DISCOVERY') == '1'
            discovery = []
            if forced or any(name.startswith(DISCOVERY_PATHS) for name in changed):
                license_file = Path(os.environ.get('SIXLABORS_LICENSE_FILE', ''))
                if not license_file.is_absolute() or not license_file.is_file() or license_file.stat().st_mode & 0o077:
                    raise RuntimeError('SIXLABORS_LICENSE_FILE must name an existing private license file')
                discovery = [
                    ['just', 'discovery-build', str(license_file)],
                    ['uv', 'run', '--frozen', '--group', 'ci', 'python', 'scripts/check_python_tests.py',
                     '-q', 'scripts/tests/test_discovery_runtime.py'],
                ]
            else:
                print('local-ci: discovery image steps not applicable: no discovery path changed', flush=True)
            (REPORT / 'discovery').write_text('scheduled\n' if discovery else 'not-applicable\n')
            for command in (
                *discovery,
                ['pnpm', 'build'],
                ['sonar-scanner', '-Dsonar.qualitygate.wait=true', '-Dsonar.qualitygate.timeout=180'],
                ['pnpm', '--filter', '@popcorntv/web', 'exec', 'playwright', 'test', '--config=playwright.local-ci.config.ts'],
                ['make', 'lint-docker'], ['make', 'scan-docker-config'],
                ['make', 'scan-source-security'],
                # The date renews the cached `apt-get upgrade` layer once a day (#444).
                ['docker', 'build', '--pull', '--build-arg',
                 'APT_UPGRADE_DATE=' + time.strftime('%Y-%m-%d', time.gmtime()),
                 '-t', 'popcorntv:gate-' + head, '.'],
                ['make', 'scan-docker-image', 'IMAGE=popcorntv:gate-' + head],
                ['make', 'gate-sbom', 'IMAGE=popcorntv:gate-' + head],
            ):
                env = None
                if command[0] == 'sonar-scanner':
                    env = dict(os.environ)
                    if not env.get('SONAR_TOKEN'):
                        config = Path(os.environ.get('XDG_CONFIG_HOME', str(Path.home() / '.config')))
                        token = Path(os.environ.get('SONAR_TOKEN_FILE', str(config / 'sonarqube/analysis-token')))
                        if token.stat().st_mode & 0o077:
                            raise RuntimeError('Sonar token file must be private (mode 600)')
                        env['SONAR_TOKEN'] = token.read_text().strip()
                    env.setdefault('SONAR_HOST_URL', 'http://localhost:9000')
                if 'playwright' in command:
                    env = dict(os.environ, PLAYWRIGHT_JSON_OUTPUT_NAME=str(REPORT / 'browser-tests.json'))
                if not invoke(command, env):
                    raise RuntimeError('required gate step failed')
                if discovery and command is discovery[-1]:
                    (REPORT / 'discovery').write_text('run (forced)\n' if forced else 'run\n')
                if 'playwright' in command:
                    report = json.loads((REPORT / 'browser-tests.json').read_text())
                    stats = report.get('stats', {})
                    if (stats.get('expected', 0) < 1 or report.get('errors') or
                            any(stats.get(key, 0) != 0 for key in ('skipped', 'unexpected', 'flaky'))):
                        raise RuntimeError('failed, empty or incomplete browser test report')
                    def tests(suites):
                        for suite in suites:
                            for spec in suite.get('specs', []):
                                yield from spec.get('tests', [])
                            yield from tests(suite.get('suites', []))
                    cases = list(tests(report.get('suites', [])))
                    if not cases or any(case.get('expectedStatus') != 'passed' or
                            len(case.get('results', [])) != 1 or case['results'][0].get('status') != 'passed'
                            for case in cases):
                        raise RuntimeError('browser test did not pass exactly once')
            # The application container checks always run: no path exemption can hide a failure there.
            subprocess.run([*ATTEST, 'write', 'gate', head], cwd=ROOT, check=True)
            (REPORT / 'result').write_text('success\n')
        except BaseException:
            (REPORT / 'result').write_text('failure\n')
            try:
                subprocess.run([*ATTEST, 'failure', head], cwd=ROOT, timeout=30, check=False)
            except (OSError, subprocess.TimeoutExpired):
                print('local-ci: failure status unavailable; no success issued', file=sys.stderr)
            raise


def merge(pr):
    if not pr.isdecimal() or int(pr) < 1:
        raise RuntimeError('expected a positive PR number')
    with lock():
        repo = output(*ATTEST, 'repo')
        info = json.loads(output('gh', 'api', '--hostname', 'github.com', f'repos/{repo}/pulls/{pr}'))
        if info.get('state') != 'open' or info.get('draft') or info['base']['ref'] != 'main':
            raise RuntimeError('expected an open non-draft PR targeting main')
        head = info['head']['sha']
        subprocess.run(['git', 'fetch', '--quiet', 'origin', head], cwd=ROOT, check=True)
        subprocess.run([*ATTEST, 'verify', 'gate', head], cwd=ROOT, check=True)
        subprocess.run(['gh', 'pr', 'merge', pr, '--repo', 'github.com/' + repo, '--squash', '--match-head-commit', head],
                       cwd=ROOT, check=True)


def main():
    os.chdir(ROOT)
    args = sys.argv[1:]
    if args == ['fast']:
        return 0 if fast() else 1
    if args == ['check']:
        return 0 if check() else 1
    if args in (['gate'], ['gate', 'origin/main']):
        gate('origin/main')
        return 0
    if len(args) == 2 and args[0] == 'merge':
        merge(args[1])
        return 0
    raise RuntimeError('usage: local-ci.py fast|check|gate [origin/main]|merge PR')


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
        print('local-ci: ' + str(error), file=sys.stderr)
        sys.exit(1)
