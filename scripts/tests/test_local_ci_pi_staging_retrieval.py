"""Check the opt-in retrieval overlay guard against synthetic host state (ADR-0053, F1)."""

import importlib.util
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest import mock


REPOSITORY = Path(__file__).resolve().parents[2]
SOURCE = REPOSITORY / 'deploy/pi-staging/check-retrieval.py'
GENERATION = 'a' * 32
STORAGE_ID = '0b9e6f3c-58a1-4c55-9d4e-0f0e8d2c1a77'
SPEC = importlib.util.spec_from_file_location('check_retrieval', SOURCE)
assert SPEC is not None
assert SPEC.loader is not None
check_retrieval = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check_retrieval)


class RetrievalOverlayGuardTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        for name, value in (('_ROOT_UID', os.getuid()), ('_UID', os.getuid()), ('_GID', os.getgid())):
            patcher = mock.patch.object(check_retrieval, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        self.root = self.base / 'host'
        (self.root / 'etc/popcorntv').mkdir(parents=True)
        for directory in (self.root, self.root / 'etc', self.root / 'etc/popcorntv'):
            directory.chmod(0o755)
        run = self.root / 'run/popcorntv-retrieval'
        run.mkdir(parents=True)
        run.chmod(0o700)
        self.sockets = []
        for name in ('control.sock', 'search.sock'):
            listener = socket.socket(socket.AF_UNIX)
            listener.bind(str(run / name))
            (run / name).chmod(0o600)
            self.addCleanup(listener.close)
        self.installation = self.base / 'storage/retrieval'
        self.application = self.installation / 'application'
        self.paths = []
        for name in ('application/cache', 'application/quarantine', 'transfer/downloads'):
            path = self.installation / name
            path.mkdir(parents=True)
            path.chmod(0o700)
            self.paths.append(str(path))
        self.application.chmod(0o700)
        self.mounted = [str(self.application), self.paths[2]]
        self.config = {
            'kind': 'popcorntv-server-retrieval-v1',
            'socketPath': '/run/popcorntv-retrieval/control.sock',
            'cacheRoot': self.paths[0],
            'quarantineRoot': self.paths[1],
            'writerRoots': [self.paths[2]],
            'client': {'storageId': STORAGE_ID},
        }
        self.write_config()
        self.calls = []
        self.unit = 'active\n'
        self.uuid = STORAGE_ID + '\n'
        self.model = self.merged_model()

    def write_config(self, mode=0o440):
        path = self.root / 'etc/popcorntv/retrieval-server.json'
        if path.exists():
            path.chmod(0o600)
            path.unlink()
        path.write_text(json.dumps(self.config))
        path.chmod(mode)

    def merged_model(self):
        base = [
            {'type': 'bind', 'source': source, 'target': target}
            for source, target in (
                ('/mnt/appdata/popcorntv-staging/data', '/app/data'),
                ('/mnt/appdata/popcorntv-staging/cache', '/app/cache'),
                ('/mnt/appdata/popcorntv-staging/media', '/app/media'),
            )
        ]
        overlay = [
            {'type': 'bind', 'source': path, 'target': path, 'read_only': read_only}
            for path, read_only in (
                ('/run/popcorntv-retrieval', True),
                ('/etc/popcorntv/retrieval-server.json', True),
                (self.mounted[0], False),
                (self.mounted[1], True),
            )
        ]
        return {
            'services': {
                'popcorntv': {
                    'user': '1000:1000',
                    'environment': {'RETRIEVAL_ENABLED': '1'},
                    'volumes': base + overlay,
                },
                'caddy': {'volumes': [{'type': 'bind', 'source': '/mnt/appdata/popcorntv-staging/web'}]},
            },
        }

    def run_command(self, arguments):
        self.calls.append(arguments[0])
        if arguments[0] == 'systemctl':
            self.assertEqual(arguments, ['systemctl', 'is-active', f'retrieval-native-{GENERATION}.service'])
            return self.unit
        if arguments[0] == 'findmnt':
            return self.uuid
        self.assertEqual(arguments[-3:], ['config', '--format', 'json'])
        self.assertIn('compose.retrieval.yml', arguments[-4])
        self.assertEqual(os.environ['PCTV_RETRIEVAL_APPLICATION'], self.mounted[0])
        self.assertEqual(os.environ['PCTV_RETRIEVAL_WRITER'], self.mounted[1])
        self.assertNotIn('PCTV_RETRIEVAL_CACHE', os.environ)
        self.assertNotIn('PCTV_RETRIEVAL_QUARANTINE', os.environ)
        return json.dumps(self.model)

    def check(self, generation=GENERATION):
        return check_retrieval.check(self.base, generation, root=self.root, run=self.run_command)

    def assert_refused(self, reason, generation=GENERATION):
        with self.assertRaises(check_retrieval.CheckRefusal) as raised:
            self.check(generation)
        self.assertEqual(str(raised.exception), reason)

    def test_returns_the_application_and_writer_paths_in_overlay_order(self):
        self.assertEqual(self.check(), self.mounted)
        self.assertEqual(self.calls, ['systemctl', 'findmnt', 'findmnt', 'findmnt', 'docker'])

    def test_refuses_an_unsafe_config_file(self):
        for mode in (0o444, 0o640, 0o400):
            with self.subTest(mode=oct(mode)):
                self.write_config(mode)
                self.assert_refused('config_file_unsafe')

    def test_refuses_a_linked_or_writable_config_location(self):
        target = self.root / 'etc/popcorntv/retrieval-server.json'
        target.rename(self.root / 'elsewhere.json')
        target.symlink_to(self.root / 'elsewhere.json')
        with self.assertRaises(OSError):
            self.check()
        target.unlink()
        self.write_config()
        (self.root / 'etc/popcorntv').chmod(0o775)
        self.assert_refused('config_directory_unsafe')

    def test_refuses_another_config_kind(self):
        self.config['kind'] = 'other'
        self.write_config()
        self.assert_refused('config_invalid')

    def test_refuses_an_inactive_engine_or_an_invalid_generation(self):
        self.unit = 'inactive\n'
        self.assert_refused('engine_inactive')
        for generation in ('', 'A' * 32, 'a' * 31, 'a' * 32 + '\n'):
            with self.subTest(generation=generation):
                self.assert_refused('generation_invalid', generation)

    def test_refuses_a_missing_or_unsafe_socket(self):
        run = self.root / 'run/popcorntv-retrieval'
        (run / 'search.sock').chmod(0o660)
        self.assert_refused('socket_unavailable')
        (run / 'search.sock').unlink()
        (run / 'search.sock').write_text('not a socket')
        (run / 'search.sock').chmod(0o600)
        self.assert_refused('socket_unavailable')
        run.chmod(0o750)
        self.assert_refused('socket_directory_unsafe')

    def test_refuses_another_socket_path(self):
        self.config['socketPath'] = '/tmp/control.sock'
        self.write_config()
        self.assert_refused('socket_path_unexpected')

    def test_refuses_an_unsupported_storage_layout(self):
        for writers in ([], [self.paths[2], self.paths[2]], [self.paths[0]]):
            with self.subTest(writers=writers):
                self.config['writerRoots'] = writers
                self.write_config()
                self.assert_refused('storage_layout_unsupported')

    def test_refuses_a_cache_and_quarantine_layout_that_is_not_one_application_tree(self):
        other = self.base / 'storage/other'
        other.mkdir()
        other.chmod(0o700)
        cases = {
            'quarantine_elsewhere': ('quarantineRoot', str(other)),
            'cache_renamed': ('cacheRoot', str(self.application / 'quarantine')),
            'writer_elsewhere': ('writerRoots', [str(other)]),
        }
        for name, (key, value) in cases.items():
            with self.subTest(name=name):
                self.config.update(cacheRoot=self.paths[0], quarantineRoot=self.paths[1],
                                   writerRoots=[self.paths[2]])
                self.config[key] = value
                self.write_config()
                with self.assertRaises(check_retrieval.CheckRefusal):
                    self.check()

    def test_refuses_an_application_tree_with_another_entry_or_mode(self):
        (self.application / 'extra').mkdir()
        self.assert_refused('storage_directory_unsafe')
        (self.application / 'extra').rmdir()
        self.application.chmod(0o750)
        self.assert_refused('storage_directory_unsafe')

    def test_refuses_cache_and_quarantine_on_different_devices(self):
        original = Path.stat

        def stat(path, *args, **kwargs):
            info = original(path, *args, **kwargs)
            if str(path) != self.paths[1]:
                return info
            return os.stat_result((*info[:2], info.st_dev + 1, *info[3:]))

        with mock.patch.object(Path, 'stat', stat):
            self.assert_refused('storage_directory_unsafe')

    def test_refuses_storage_paths_outside_the_allowed_set(self):
        for path in (
            '/etc/popcorntv', '/run/popcorntv-retrieval', '/mnt/appdata/popcorntv-staging/data',
            'relative', self.paths[0] + '/../writer', self.paths[0] + ' x', self.paths[0] + '/',
        ):
            with self.subTest(path=path):
                self.config['cacheRoot'] = path
                self.write_config()
                self.assert_refused('storage_path_invalid')

    def test_refuses_shared_redirected_or_private_storage_directories(self):
        cache = Path(self.paths[0])
        cache.chmod(0o750)
        self.assert_refused('storage_directory_unsafe')
        cache.chmod(0o700)
        for name in ('installation.json', 'wg0.conf', 'retrieval'):
            with self.subTest(name=name):
                (cache / name).write_text('private')
                self.assert_refused('storage_directory_unsafe')
                (cache / name).unlink()
        link = self.base / 'storage/link'
        link.symlink_to(cache)
        self.config['cacheRoot'] = str(link)
        self.write_config()
        self.assert_refused('storage_directory_unsafe')

    def test_refuses_storage_on_another_filesystem(self):
        self.uuid = '11111111-2222-4333-8444-555555555555\n'
        self.assert_refused('storage_identity_changed')

    def test_refuses_a_directory_bind_of_the_private_configuration(self):
        for service, source in (
            ('popcorntv', '/etc/popcorntv'),
            ('popcorntv', '/etc/popcorntv/retrieval-native'),
            ('caddy', '/etc/popcorntv/retrieval-server.json'),
            ('caddy', '/etc'),
            ('caddy', '/'),
        ):
            with self.subTest(service=service, source=source):
                self.model = self.merged_model()
                self.model['services'][service]['volumes'].append(
                    {'type': 'bind', 'source': source, 'target': '/x'},
                )
                self.assert_refused('overlay_mount_refused')

    def test_refuses_a_widened_or_changed_server_model(self):
        cases = {
            'writable_socket_directory': lambda server: server['volumes'][3].update(read_only=False),
            'writable_writer_bind': lambda server: server['volumes'][6].update(read_only=False),
            'read_only_application_bind': lambda server: server['volumes'][5].update(read_only=True),
            'separate_cache_bind': lambda server: server['volumes'].insert(
                5, {'type': 'bind', 'source': self.paths[0], 'target': self.paths[0], 'read_only': False}),
            'duplicate_application_bind': lambda server: server['volumes'].append(dict(server['volumes'][5])),
            'moved_target': lambda server: server['volumes'][5].update(target='/data'),
            'extra_bind': lambda server: server['volumes'].append(
                {'type': 'bind', 'source': '/srv', 'target': '/srv'}),
            'volume_type': lambda server: server['volumes'][5].update(type='volume'),
            'missing_bind': lambda server: server['volumes'].pop(),
            'root_user': lambda server: server.update(user='0:0'),
            'disabled': lambda server: server.update(environment={}),
        }
        for name, change in cases.items():
            with self.subTest(name=name):
                self.model = self.merged_model()
                change(self.model['services']['popcorntv'])
                with self.assertRaises(check_retrieval.CheckRefusal):
                    self.check()

    def test_main_prints_paths_or_a_categorical_refusal(self):
        with mock.patch.object(check_retrieval, 'check', return_value=self.mounted), \
                mock.patch('builtins.print') as printed:
            self.assertEqual(check_retrieval.main([str(self.base), GENERATION]), 0)
        printed.assert_called_once_with('\n'.join(self.mounted))
        for error, expected in (
            (check_retrieval.CheckRefusal('engine_inactive'), 'engine_inactive'),
            (OSError('secret path'), 'retrieval_unconfirmed'),
            (ValueError(), 'retrieval_unconfirmed'),
        ):
            with self.subTest(error=error), \
                    mock.patch.object(check_retrieval, 'check', side_effect=error), \
                    mock.patch('builtins.print') as printed:
                self.assertEqual(check_retrieval.main([str(self.base), GENERATION]), 1)
                message = printed.call_args.args[0]
                self.assertEqual(message, f'pi-staging.retrieval_refused:{expected}')
        with mock.patch('builtins.print'):
            self.assertEqual(check_retrieval.main([]), 2)


if __name__ == '__main__':
    unittest.main()
