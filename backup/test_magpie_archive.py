"""Real age, ephemeral device homes, and a stub for every native Magpie invocation."""

import hashlib
import io
import json
import os
import subprocess as sp
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import _device
import _magpie_backup as magpie
import apps


class MagpieArchive(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.dict(os.environ, dict(HOME=str(self.root), TMPDIR=str(self.root), PATH='/usr/bin',
                                                     FNOX_AGE_KEY_FILE='not-for-children', RESTIC_PASSWORD='trap'),
                                     clear=True))
        self.enterContext(patch.multiple(_device, DEVICE='myarch', SOURCE=self.root / 'source',
                                         state_dir=lambda: Path.home() / 'state'))
        _device.SOURCE.mkdir()
        self.log = io.StringIO()
        self.enterContext(redirect_stdout(self.log))
        self.enterContext(redirect_stderr(self.log))
        self.exports, self.imports = [], []
        self.real_run = sp.run
        self.enterContext(patch.object(sp, 'run', self.command))

    def command(self, argv, **kwargs):
        self.assertTrue(set(kwargs['env']) == {'PATH', 'LANG', 'HOME'})
        self.assertEqual(kwargs['stderr'], sp.DEVNULL)
        self.assertTrue(kwargs['start_new_session'])
        if argv[0] in ('/usr/bin/age', '/usr/bin/age-keygen'):
            return self.real_run(argv, **kwargs)
        self.assertEqual(argv[0], '/usr/bin/magpie')
        self.assertEqual(kwargs['stdout'], sp.DEVNULL)
        _, action, path = argv
        data = kwargs['input']
        line = data.splitlines(keepends=True)[0]
        self.assertTrue(line.strip() not in repr((argv, kwargs['env'])).encode())
        if action == 'backup':
            self.assertTrue(data == line * 2)
            self.assertFalse(path.exists())
            self.exports.append(line)
            apps._write(path, b'native fixture ' + str(len(self.exports)).encode())
        else:
            self.assertEqual(action, 'restore')
            self.assertTrue(data == line)
            self.imports.append((line, path.read_bytes()))
        return sp.CompletedProcess(argv, 0)

    def device(self, name):
        _device.DEVICE = name
        os.environ['HOME'] = str(self.root / name)

    def provision(self, *flags):
        pins = {}
        for name in _device.DEVICES:
            path = self.root / name / magpie.IDENTITY
            path.parent.mkdir(parents=True)
            self.real_run(['/usr/bin/age-keygen', *flags, '-o', path], check=True, capture_output=True)
            result = self.real_run(['/usr/bin/age-keygen', '-y', path], check=True, capture_output=True)
            pins[name] = result.stdout.decode().strip()
        self.device('myarch')
        self.config = Path.home() / magpie.PINS
        self.config.parent.mkdir(parents=True)
        apps._write(self.config, json.dumps(pins).encode())
        return pins

    def check(self, run, source='myarch'):
        apps.main(['check-magpie', str(run), '--source-device', source])

    def import_args(self, run, source='myarch'):
        digest = hashlib.sha256((run / apps.MANIFEST).read_bytes()).hexdigest()
        return ['import-magpie', str(run), '--source-device', source, '--manifest-sha256', digest, '--apply']

    def test_default_age_both_devices(self):
        pins = self.provision()
        self.assertTrue(all(key.startswith('age1pq1') and len(key) == 1959 for key in pins.values()))
        self.config.write_bytes(self.config.read_bytes().ljust(8192))
        first, second = apps.create(['magpie']), apps.create(['magpie'])
        self.assertEqual(len(set(self.exports)), 2)
        self.assertEqual(set(apps.verify(first)['files']), apps.PAIR)
        self.config.unlink()  # Disaster recovery doesn't need the export configuration.
        for name in _device.DEVICES:
            self.device(name)
            if name == 'y7000p':
                for operation in (apps.verify, apps._manifest, lambda run: apps.restore(run, self.root / 'dest')):
                    with self.assertRaises(ValueError):
                        operation(first)
            self.check(first)
            self.assertFalse(self.imports)
            apps.main(self.import_args(first))
            self.assertTrue(self.imports.pop() == (self.exports[0], (first / apps.MAGPIE).read_bytes()))
        self.check(second)
        for line in self.exports:
            self.assertTrue(len(line) == 44 and line.endswith(b'\n'))
            self.assertTrue(line.strip() not in self.log.getvalue().encode())
            for path in self.root.rglob('*'):
                if path.is_file():
                    self.assertTrue(line.strip() not in path.read_bytes())

    def test_classic_reversed_source_and_import_gates(self):
        self.provision('-pq=false')
        self.device('y7000p')
        pins = Path.home() / magpie.PINS
        pins.parent.mkdir(parents=True)
        apps._write(pins, self.config.read_bytes())
        run = apps.create(['magpie'])
        self.device('myarch')
        args = self.import_args(run, 'y7000p')
        for bad in (args[:-1], args[:-1] + ['--app'], args[:4] + ['--apply'],
                    ['check-magpie', str(run), '--source-device', 'home-laptop']):
            with self.assertRaises(SystemExit):
                apps.main(bad)
        with self.assertRaises(ValueError):
            self.check(run, 'myarch')
        with self.assertRaises(ValueError):
            apps.main(args[:-2] + ['0' * 64, '--apply'])
        self.check(run, 'y7000p')
        self.assertFalse(self.imports)
        apps.main(args)
        self.assertTrue(self.imports[0][0] == self.exports[0])

    def test_reject_corrupt_stale_and_foreign(self):
        self.provision()
        run, other = apps.create(['magpie']), apps.create(['magpie'])
        payload, envelope = ((run / name).read_bytes() for name in (apps.MAGPIE, apps.PASSWORD))
        manifest = apps.verify(run)
        for native, sidecar in ((payload + b'changed', envelope), (payload, envelope[:-1]),
                                (payload, (other / apps.PASSWORD).read_bytes()),
                                ((other / apps.MAGPIE).read_bytes(), (other / apps.PASSWORD).read_bytes())):
            for name, data in ((apps.MAGPIE, native), (apps.PASSWORD, sidecar)):
                (run / name).write_bytes(data)
                manifest['files'][name] = hashlib.sha256(data).hexdigest()
            (run / apps.MANIFEST).write_text(json.dumps(manifest))
            with self.assertRaises(ValueError):
                apps.main(self.import_args(run))
        identity = Path.home() / magpie.IDENTITY
        identity.unlink()
        with self.assertRaises(FileNotFoundError):
            self.check(other)
        self.real_run(['/usr/bin/age-keygen', '-o', identity], check=True, capture_output=True)
        with self.assertRaises(ValueError):
            apps.main(self.import_args(other))
        self.assertFalse(self.imports)

    def test_bad_pins_and_permissions_fail_closed(self):
        pins = self.provision()
        raw = self.config.read_text()
        for bad in ('{', '[]', raw.ljust(8193), raw.replace('{', '{"myarch":"bad",'),
                    json.dumps({'myarch': pins['myarch']}), json.dumps(dict(pins, third='foreign')),
                    json.dumps(dict(pins, y7000p=pins['myarch'])), json.dumps(dict(pins, y7000p='ssh-rsa test')),
                    json.dumps(dict(pins, y7000p='age1pq1' + 'a' * 1952)),
                    json.dumps(dict(myarch=pins['y7000p'], y7000p=pins['myarch']))):
            self.config.write_text(bad)
            with self.assertRaises(ValueError):
                apps.create(['magpie'])
        self.config.write_text(raw)
        for path in (self.config, Path.home() / magpie.IDENTITY):
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                apps.create(['magpie'])
            path.chmod(0o600)
            target = path.rename(path.with_suffix('.real'))
            with self.assertRaises(FileNotFoundError):
                apps.create(['magpie'])
            path.symlink_to(target)
            with self.assertRaises(ValueError):
                apps.create(['magpie'])
            path.unlink()
            target.rename(path)
        self.assertFalse(self.exports)
        with patch.object(magpie, 'decrypt_line', return_value=b'wrong\n'), self.assertRaises(ValueError):
            apps.create(['magpie'])
        self.assertEqual(list((_device.state_dir() / 'apps').iterdir()), [])

    def test_native_only_and_silent_failures(self):
        path = self.root / 'sync.magpie-backup'
        line = b'synthetic-passphrase\n'
        for bad in (b'', b'\n', b'no LF', b'two\nlines\n', b'nul\0\n', b'CR\r\n'):
            with self.assertRaises(ValueError):
                magpie.native_export(path, bad)
        magpie.native_export(path, line)
        with self.assertRaises(ValueError):
            magpie.native_export(path, line)
        magpie.native_restore(path, line)
        self.assertTrue(self.imports[0][0] == line)
        with patch.object(sp, 'run', side_effect=sp.TimeoutExpired('native', 1, output=line, stderr=line)):
            with self.assertRaises(ValueError) as caught:
                magpie.native_restore(path, line)
        self.assertTrue(line.strip() not in (str(caught.exception) + self.log.getvalue()).encode())


if __name__ == '__main__':
    unittest.main()
