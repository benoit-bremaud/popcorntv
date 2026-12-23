"""Check orchestration with real processes/locks and substituted external CLI boundaries."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import unittest

import test_local_ci_attest as attest_fixtures

SOURCE = Path(__file__).resolve().parents[1] / 'local-ci.py'
PI_SUITE = 'scripts/tests/test_local_ci_pi_staging_fixture.py'


# The lint steps also name this file; only the pytest run of it is the real-container journey.
RUNTIME_JOURNEY = ['-q', 'scripts/tests/test_discovery_runtime.py']


class RunnerTest(unittest.TestCase):
    def setUp(self):
        fixture = attest_fixtures.AttestationTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.repo, self.env = fixture.repo, fixture.env
        self.env.pop('LOCAL_CI_DISCOVERY', None)
        self.scripts = self.repo / 'scripts'
        self.scripts.mkdir()
        (self.scripts / 'tests').mkdir()
        (self.repo / PI_SUITE).write_text(
            'import unittest\nclass Fixture(unittest.TestCase):\n def test_boundary(self): self.assertTrue(True)\n')
        self.runner = self.scripts / 'local-ci.py'
        self.runner.write_text(SOURCE.read_text())
        (self.scripts / 'test-local-ci.py').write_text((SOURCE.parent / 'test-local-ci.py').read_text())
        (self.scripts / 'attest.sh').write_text((SOURCE.parent / 'attest.sh').read_text())
        (self.repo / '.nvmrc').write_text('22.23.4\n')
        self.log = fixture.root / 'commands.jsonl'
        self.env['CI_TEST_COMMAND_LOG'] = str(self.log)
        for name in ('node', 'pnpm', 'uv', 'just', 'lefthook', 'shellcheck', 'gitleaks', 'osv-scanner', 'docker', 'make', 'sonar-scanner', 'ffmpeg'):
            path = fixture.bin / name
            path.write_text('''#!/usr/bin/env python3
import json,os,sys
from pathlib import Path
name=Path(sys.argv[0]).name
with Path(os.environ['CI_TEST_COMMAND_LOG']).open('a') as log:
 log.write(json.dumps([name,*sys.argv[1:]])+'\\n')
if '--version' in sys.argv or '-version' in sys.argv:
 print(os.environ.get('CI_TEST_NODE','v22.23.4') if name=='node' else '10.30.3')
if name=='pnpm' and '--reporter=json' in sys.argv:
 target=next(v.split('=',1)[1] for v in sys.argv if v.startswith('--outputFile='))
 skipped=int(os.environ.get('CI_TEST_SKIPPED','0'))
 Path(target).write_text(json.dumps({'success':True,'numTotalTests':1,'numPassedTests':1-skipped,'numPendingTests':skipped}))
if name=='pnpm' and 'playwright' in sys.argv:
 skipped=int(os.environ.get('CI_TEST_BROWSER_SKIP','0'))
 status='failed' if os.environ.get('CI_TEST_BROWSER_EXPECTED_FAIL') else 'passed'
 Path(os.environ['PLAYWRIGHT_JSON_OUTPUT_NAME']).write_text(json.dumps({'stats':{'expected':1,'skipped':skipped},'errors':[],
 'suites':[{'specs':[{'tests':[{'expectedStatus':status,'results':[{'status':status}]}]}]}]}))
sys.exit(1 if os.environ.get('CI_TEST_FAIL_TOOL')==name or (os.environ.get('CI_TEST_FAIL_DEPENDENCIES') and name=='node' and 'scripts/check-dependencies.mjs' in sys.argv) or (os.environ.get('CI_TEST_FAIL_DISCOVERY') and name=='just' and 'discovery-build' in sys.argv) or (os.environ.get('CI_TEST_FAIL_CLIENT_GUARD') and name=='just' and 'retrieval-client-check' in sys.argv) else 0)
''')
            path.chmod(0o755)
        for folder, package in (('packages/shared', '@popcorntv/shared'), ('apps/server', '@popcorntv/server'),
                                ('apps/web', '@popcorntv/web')):
            path = self.repo / folder
            path.mkdir(parents=True)
            (path / 'package.json').write_text(json.dumps({'name':package,'scripts':{'test':'vitest run'}}))
        fixture.git('add', '.')
        fixture.git('commit', '-m', 'ci(test): add runner fixture')
        fixture.git('push', 'origin', 'main')
        self.env['SONAR_TOKEN'] = 'fixture-only-not-a-real-secret'
        license_file = fixture.root / 'sixlabors.lic'
        license_file.write_text('fixture-only-no-real-license')
        license_file.chmod(0o600)
        self.env['SIXLABORS_LICENSE_FILE'] = str(license_file)

    def run_recipe(self, *args, good=True, **env):
        result = self.fixture.command('python3', str(self.runner), *args, good=good, env=dict(self.env, **env))
        if not good:
            self.assertNotEqual(result.returncode, 0)
        return result

    def assert_pi_lint(self, commands):
        for args in (['check'], ['format', '--check']):
            prefix = ['uv', 'run', '--frozen', '--group', 'ci', 'ruff', *args]
            self.assertTrue(any(c[:len(prefix)] == prefix and PI_SUITE in c for c in commands), args)

    def test_fast_lints_a_staged_pi_suite(self):
        suite = self.repo / PI_SUITE
        suite.write_text(suite.read_text() + '# staged change\n')
        self.fixture.git('add', PI_SUITE)
        self.run_recipe('fast')
        self.assert_pi_lint([json.loads(line) for line in self.log.read_text().splitlines()])

    def test_failed_pi_suite_blocks_attestation(self):
        (self.repo / PI_SUITE).write_text(
            'import unittest\nclass Fixture(unittest.TestCase):\n def test_pi(self): self.fail("Pi fixture failed")\n')
        self.fixture.git('add', PI_SUITE)
        self.fixture.git('commit', '-m', 'test(ci): simulate a failed Pi check')
        self.fixture.git('push', 'origin', 'main')
        result = self.run_recipe('gate', good=False)
        self.assertIn('Pi fixture failed', result.stdout)
        self.assertEqual(self.fixture.latest(), 'failure')

    def test_full_gate_runs_checks_then_publishes_real_signed_note(self):
        self.run_recipe('gate')
        head = self.fixture.git('rev-parse', 'HEAD').stdout.strip()
        self.fixture.attest('verify', 'gate', head)
        commands = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assert_pi_lint(commands)
        tests = next(c for c in commands if '--coverage' in c)
        self.assertIn('--maxWorkers=4', tests)
        self.assertIn('--allowOnly=false', tests)
        self.assertEqual(len([c for c in commands if '--coverage' in c]), 3)
        self.assertTrue(any(c[:3] == ['uv', 'sync', '--locked'] for c in commands))
        self.assertIn(['just', 'retrieval-client-check'], commands)
        python_tests = next(c for c in commands if 'python' in c and 'scripts/check_python_tests.py' in c)
        for required in ('scripts/tests/test_discovery.py', 'scripts/tests/test_python_completeness.py',
                         '--cov=local_discovery', '--cov=check_python_tests', '--cov-branch',
                         '--cov-fail-under=90'):
            self.assertIn(required, python_tests)
        # main...main changes no discovery path: no licensed rebuild, no real-container journey.
        self.assertFalse(any('discovery-build' in c for c in commands))
        self.assertNotIn(RUNTIME_JOURNEY, [c[-2:] for c in commands])
        self.assertIn(['node', 'scripts/check-dependencies.mjs'], commands)
        dependency_tests = next(c for c in commands if 'scripts/tests/check-dependencies.test.mjs' in c)
        self.assertIn('--test-coverage-lines=90', dependency_tests)
        self.assertIn('--test-coverage-branches=80', dependency_tests)
        self.assertIn('--test-coverage-functions=90', dependency_tests)
        self.assertIn(['node', 'scripts/check-design-tokens.mjs'], commands)
        token_tests = next(c for c in commands if 'scripts/tests/check-design-tokens.test.mjs' in c)
        for required in ('--test-coverage-include=scripts/check-design-tokens.mjs',
                         '--test-coverage-lines=90', '--test-coverage-branches=80',
                         '--test-coverage-functions=90'):
            self.assertIn(required, token_tests)
        # The day's date renews the cached `apt-get upgrade` layer of the scanned image (#444).
        build = next(c for c in commands if c[:2] == ['docker', 'build'])
        self.assertRegex(build[build.index('--build-arg') + 1], r'^APT_UPGRADE_DATE=\d{4}-\d{2}-\d{2}$')
        reports = list((self.repo / '.git/local-ci-runs').glob('*/result'))
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0].read_text(), 'success\n')
        self.assertEqual((reports[0].parent / 'discovery').read_text(), 'not-applicable\n')
        versions = json.loads((reports[0].parent / 'versions.json').read_text())
        self.assertEqual(set(versions), {'node', 'pnpm', 'python', 'git', 'ffmpeg', 'docker', 'sonar-scanner'})
        self.assertTrue(all(versions.values()))

    def discovery_branch(self, path='deploy/local-discovery/compose.yml'):
        self.fixture.git('checkout', '-b', 'feature')
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('fixture\n')
        self.fixture.git('add', path)
        self.fixture.git('commit', '-m', 'ci(test): touch a discovery path')
        self.fixture.git('push', '-u', 'origin', 'feature')

    def test_discovery_diff_runs_licensed_rebuild_and_real_container_journey(self):
        self.discovery_branch()
        self.run_recipe('gate')
        commands = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertTrue(any('discovery-build' in c for c in commands))
        self.assertIn(RUNTIME_JOURNEY, [c[-2:] for c in commands])
        report = next((self.repo / '.git/local-ci-runs').glob('*/discovery'))
        self.assertEqual(report.read_text(), 'run\n')

    def test_controller_and_manifest_paths_are_discovery_paths(self):
        spec = importlib.util.spec_from_file_location('fixture_local_ci', self.runner)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        # The whole list is pinned: dropping an entry is a reviewed change (ADR-0036).
        self.assertEqual(runner.DISCOVERY_PATHS, (
            'deploy/local-discovery/', 'scripts/local_discovery.py', 'scripts/check_python_tests.py',
            'scripts/tests/', 'scripts/local-ci.py', 'pyproject.toml', 'uv.lock', 'mise.toml', 'mise.lock',
            'justfile', 'Makefile', '.hadolint.yaml', '.trivyignore.yaml', '.dockerignore'))
        for path in ('scripts/local_discovery.py', 'scripts/tests/test_discovery_runtime.py', 'uv.lock',
                     'scripts/local-ci.py', 'Makefile', '.trivyignore.yaml', 'mise.toml'):
            self.assertTrue(path.startswith(runner.DISCOVERY_PATHS), path)
        for path in ('apps/web/src/main.tsx', 'docs/architecture/glossary.md', 'Dockerfile'):
            self.assertFalse(path.startswith(runner.DISCOVERY_PATHS), path)

    def test_file_renamed_out_of_a_discovery_path_still_runs_the_discovery_steps(self):
        fixture = self.repo / 'deploy/local-discovery/fixtures/torznab.mjs'
        fixture.parent.mkdir(parents=True)
        fixture.write_text('export const fixture = "synthetic torznab source for the journey";\n')
        self.fixture.git('add', 'deploy/local-discovery/fixtures/torznab.mjs')
        self.fixture.git('commit', '-m', 'ci(test): add a discovery fixture')
        self.fixture.git('push', 'origin', 'main')
        self.fixture.git('checkout', '-b', 'feature')
        (self.repo / 'elsewhere').mkdir()
        self.fixture.git('mv', 'deploy/local-discovery/fixtures/torznab.mjs', 'elsewhere/torznab.mjs')
        self.fixture.git('commit', '-m', 'ci(test): move a discovery fixture away')
        self.fixture.git('push', '-u', 'origin', 'feature')
        self.run_recipe('gate')
        self.assertIn('discovery-build', self.log.read_text())
        report = next((self.repo / '.git/local-ci-runs').glob('*/discovery'))
        self.assertEqual(report.read_text(), 'run\n')

    def test_forced_discovery_runs_on_an_unrelated_head_and_says_so(self):
        self.run_recipe('gate', LOCAL_CI_DISCOVERY='1')
        commands = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertTrue(any('discovery-build' in c for c in commands))
        self.assertIn(RUNTIME_JOURNEY, [c[-2:] for c in commands])
        report = next((self.repo / '.git/local-ci-runs').glob('*/discovery'))
        self.assertEqual(report.read_text(), 'run (forced)\n')

    def test_failed_discovery_step_is_never_recorded_as_run(self):
        self.discovery_branch()
        self.run_recipe('gate', good=False, CI_TEST_FAIL_DISCOVERY='1')
        self.assertEqual(self.fixture.latest(), 'failure')
        report = next((self.repo / '.git/local-ci-runs').glob('*/discovery'))
        self.assertEqual(report.read_text(), 'scheduled\n')

    def test_discovery_diff_without_private_license_never_attests(self):
        self.discovery_branch()
        self.run_recipe('gate', good=False, SIXLABORS_LICENSE_FILE='')
        self.assertEqual(self.fixture.latest(), 'failure')
        self.assertNotIn('discovery-build', self.log.read_text())

    def test_unrelated_diff_needs_no_license(self):
        self.discovery_branch('apps/web/src/fixture.ts')
        self.run_recipe('gate', SIXLABORS_LICENSE_FILE='')
        self.assertNotIn('discovery-build', self.log.read_text())

    def test_failed_check_keeps_other_check_results_but_never_attests(self):
        self.run_recipe('gate', good=False, CI_TEST_FAIL_DEPENDENCIES='1')
        self.assertEqual(self.fixture.latest(), 'failure')
        self.assertIn('docker', self.log.read_text())
        self.assertNotIn('sonar.qualitygate.wait', self.log.read_text())

    def test_failed_retrieval_checks_never_attest(self):
        self.run_recipe('gate', good=False, CI_TEST_FAIL_TOOL='just')
        self.assertEqual(self.fixture.latest(), 'failure')
        self.assertIn('retrieval-check', self.log.read_text())
        self.assertNotIn('sonar.qualitygate.wait', self.log.read_text())

    def test_failed_native_client_guard_never_attests(self):
        self.run_recipe('gate', good=False, CI_TEST_FAIL_CLIENT_GUARD='1')
        self.assertEqual(self.fixture.latest(), 'failure')
        self.assertIn('retrieval-client-check', self.log.read_text())
        self.assertNotIn('sonar.qualitygate.wait', self.log.read_text())

    def test_failed_python_tool_never_attests(self):
        self.run_recipe('gate', good=False, CI_TEST_FAIL_TOOL='uv')
        self.assertEqual(self.fixture.latest(), 'failure')
        self.assertIn('scripts/check_python_tests.py', self.log.read_text())
        self.assertNotIn('sonar.qualitygate.wait', self.log.read_text())

    def test_failed_pending_starts_no_checks(self):
        self.run_recipe('gate', good=False, CI_TEST_FAIL_STATE='pending')
        self.assertFalse(self.log.exists())
        self.assertEqual(json.loads(self.fixture.state.read_text()), [])

    def test_wrong_node_fails_before_checks(self):
        self.run_recipe('check', good=False, CI_TEST_NODE='v24.22.2')
        self.assertNotIn('typecheck', self.log.read_text())

    def test_successful_process_with_skipped_tests_refused(self):
        self.run_recipe('gate', good=False, CI_TEST_SKIPPED='1')
        self.assertEqual(self.fixture.latest(), 'failure')

    def test_successful_browser_process_with_skips_refused(self):
        self.run_recipe('gate', good=False, CI_TEST_BROWSER_SKIP='1')
        self.assertEqual(self.fixture.latest(), 'failure')

    def test_browser_expected_failure_cannot_count_as_passing(self):
        self.run_recipe('gate', good=False, CI_TEST_BROWSER_EXPECTED_FAIL='1')
        self.assertEqual(self.fixture.latest(), 'failure')

    def test_missing_expected_test_script_refused(self):
        path = self.repo / 'apps/server/package.json'
        path.write_text('{"name":"@popcorntv/server","scripts":{}}')
        self.run_recipe('check', good=False)

    def test_unsupported_base_and_invalid_pr_refused(self):
        for args in (('gate', 'HEAD'), ('merge', '0'), ('merge', '--admin')):
            with self.subTest(args=args):
                self.run_recipe(*args, good=False)
        self.assertFalse(self.log.exists())

    def test_gate_and_merge_share_real_repository_lock(self):
        spec = importlib.util.spec_from_file_location('fixture_local_ci', self.runner)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        previous = os.environ.copy()
        os.environ.update(self.env)
        try:
            with module.lock():
                for args in (('gate',), ('merge', '1')):
                    with self.subTest(args=args):
                        result = self.run_recipe(*args, good=False)
                        self.assertIn('holds the repository lock', result.stderr)
        finally:
            os.environ.clear()
            os.environ.update(previous)

    def test_partially_staged_file_refused(self):
        file = self.repo / 'space name.md'
        file.write_text('staged\n')
        self.fixture.git('add', str(file))
        file.write_text('different\n')
        self.run_recipe('fast', good=False)
        self.assertNotIn('prettier', self.log.read_text())

    def test_merge_uses_verified_head_and_canonical_host(self):
        self.run_recipe('gate')
        head = self.fixture.git('rev-parse', 'HEAD').stdout.strip()
        marker = self.fixture.root / 'merged'
        self.run_recipe('merge', '1', CI_TEST_PR_HEAD=head, CI_TEST_MERGED=str(marker))
        self.assertEqual(marker.read_text(), head)

    def test_move_after_verification_causes_sha_pinned_merge_failure(self):
        self.run_recipe('gate')
        head = self.fixture.git('rev-parse', 'HEAD').stdout.strip()
        marker = self.fixture.root / 'merged'
        self.run_recipe('merge', '1', good=False, CI_TEST_PR_HEAD=head,
                        CI_TEST_MERGED=str(marker), CI_TEST_MOVE_PR='1')
        self.assertFalse(marker.exists())

    def test_draft_pr_and_missing_gate_refuse_merge(self):
        head = self.fixture.git('rev-parse', 'HEAD').stdout.strip()
        marker = self.fixture.root / 'merged'
        self.run_recipe('merge', '1', good=False, CI_TEST_PR_HEAD=head,
                        CI_TEST_MERGED=str(marker), CI_TEST_DRAFT='1')
        self.run_recipe('merge', '1', good=False, CI_TEST_PR_HEAD=head,
                        CI_TEST_MERGED=str(marker))
        self.assertFalse(marker.exists())


if __name__ == '__main__':
    unittest.main()
