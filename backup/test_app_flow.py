"""Offline integration tests for records and the rclone local alias; no user accounts."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _device
import _magpie_backup
import apps
from test_rime import installation
import record

HERE = Path(__file__).resolve().parent


class Flow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / 'source'
        installation(self.root, self.source)
        self.archive = self.root / 'state/apps'
        self.report = self.source / 'backup-record.md'
        (self.root / 'sitecustomize.py').write_text("import socket\nsocket.gethostname = lambda: 'myarch'\n")
        self.env = dict(HOME=str(self.root), PATH=os.defpath, TMPDIR=str(self.root), PYTHONPATH=str(self.root),
                        BACKUP_SOURCE_ROOT=str(self.source), BACKUP_STATE_DIR=str(self.root / 'state'),
                        RCLONE_CONFIG=os.devnull, RCLONE_CONFIG_ALIST_TYPE='alias',
                        RCLONE_CONFIG_ALIST_URL='http://127.0.0.1:1/dav',
                        RCLONE_CONFIG_ALIST_REMOTE=str(self.root / 'alias'))
        self.enterContext(patch.dict(os.environ, self.env, clear=True))
        self.enterContext(patch.multiple(_device, DEVICE='myarch', SOURCE=self.source,
                                         state_dir=lambda: self.root / 'state'))
        for path in ('apps/rime/archlinux/dict.txt', 'apps/rime/y7000p/dict.txt', 'extensions/ScriptCat/s.user.js',
                     'secrets/keepassxc/Passwords.kdbx',
                     'apps/magpie/old.magpie-backup', 'apps/magpie/auto.json'):
            f = self.source / path
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b'fixture')

    def cli(self, script, *args, fail=False):
        result = subprocess.run([sys.executable, '-B', str(HERE / script), *args], env=self.env,
                                cwd=self.root, text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode == 0, not fail, result.stderr)
        return result.stdout.strip()

    def test_no_fallback(self):
        with patch('subprocess.Popen', side_effect=AssertionError), self.assertRaises(FileNotFoundError):
            apps.create(['magpie'])
        self.assertFalse(self.report.exists())
        self.assertEqual(list(self.archive.glob('*/manifest.json')), [])

    def test_report_preserved(self):
        run = apps.create(['rime'])
        self.cli('record.py')
        self.assertIn(run.name, self.report.read_text())
        previous = self.report.read_text().split(record.PENDING)[1].split(record.PENDING_END)[0]
        pending = self.root / 'state/pending.json'
        original = pending.read_bytes()
        new = apps.create(['scriptcat'])
        summary = self.report.read_text()
        for token in (record.APP, record.PENDING, run.name, new.name):
            self.assertEqual(summary.count(token), 1)
        self.assertNotIn(record.MARK, summary)
        self.assertIn(previous, summary)
        self.assertIn('仅代表当时', previous)
        self.assertEqual(pending.read_bytes(), original)
        self.assertTrue(run.is_dir())

    def round_trip(self, run, relative, *flags):
        expected = 'alist:/baidu/backup/apps/' + relative
        preview = self.cli('app_cloud.py', 'upload', run)
        self.assertIn(expected + ' ', preview)
        remote = self.root / 'alias/baidu/backup/apps' / relative
        self.assertFalse(remote.exists())
        self.cli('app_cloud.py', 'upload', run, '--apply', *flags)
        self.assertEqual({p.name: p.read_bytes() for p in remote.iterdir()},
                         {p.name: p.read_bytes() for p in run.iterdir()})
        self.assertIn('| 已完成 | 未知 | 未知 |', self.report.read_text())
        self.assertIn(expected, self.cli('app_cloud.py', 'readback', run, '--apply'))
        row = json.loads(self.cli('app_retention.py', '--scope', 'cloud'))['runs'][run.name]
        self.assertEqual(row['remote'], expected)
        self.assertTrue(row['recorded_readback'])
        self.assertEqual(row['status'], 'keep')
        # A time directory alone is not the original name bound into the manifest.
        downloaded = self.root / run.name
        shutil.copytree(remote, downloaded)
        self.cli('apps.py', 'restore', downloaded, self.root / ('restored-' + run.name), '--apply')
        return remote

    @unittest.skipUnless(shutil.which('rclone', path=os.defpath), 'requires rclone alias backend')
    def test_transfer(self):
        def export(path, limit):
            apps._write(path, b'fresh')
            return hashlib.sha256(b'fresh').hexdigest(), b'encrypted envelope'

        output = self.cli('apps.py', 'create', 'rime', 'scriptcat', 'keepass', '--apply')
        rime, cat, vault = map(Path, output.splitlines())
        with patch.object(_magpie_backup, 'export_magpie', export):
            run = apps.create(['magpie'])
        for batch in (cat, rime):
            self.cli('app_cloud.py', 'upload', batch, '--apply', fail=True)
        self.assertFalse((self.root / 'alias').exists())
        self.round_trip(rime, 'rime/myarch/' + rime.name[7:], '--allow-plaintext')
        restored = self.root / ('restored-' + rime.name) / 'apps/rime'
        self.assertEqual([p.name for p in restored.iterdir()], ['archlinux'])
        self.assertEqual((restored / 'archlinux/dict.txt').read_bytes(), b'fixture')
        self.round_trip(cat, 'scriptcat/' + cat.name[7:], '--allow-plaintext')
        self.round_trip(vault, 'keepass/' + vault.name[7:])
        remote = self.round_trip(run, 'magpie/' + run.name[7:])
        self.assertEqual(self.report.read_text().count('| 已完成 | 通过 |'), 4)
        (remote / 'magpie.password.age').write_bytes(b'broken')
        self.cli('app_cloud.py', 'readback', run, '--apply', fail=True)
        self.assertIn('| 已完成 | 失败 |', self.report.read_text())
        self.assertEqual(self.report.read_text().count('| 已完成 | 通过 |'), 3)
        self.assertFalse((self.root / 'state/pending.json').exists())
        (run / 'manifest.json').write_text(json.dumps(json.loads((run / 'manifest.json').read_text())))
        self.cli('app_cloud.py', 'upload', run, '--apply', fail=True)

    @unittest.skipUnless(shutil.which('rclone', path=os.defpath), 'requires rclone alias backend')
    def test_legacy_single_and_mixed(self):
        for version in (1, 2):
            # Build an original-style manifest and unversioned history entry.
            with patch('_app_record.record_run'):
                run = apps.create(['rime'])
            manifest = apps.verify(run)
            manifest.pop('installation_id')
            manifest.pop('size_bytes')
            manifest['version'] = 3
            if version == 2:
                for name in apps.PAIR:
                    apps._write(run / name, b'legacy')
                    manifest['files'][name] = hashlib.sha256(b'legacy').hexdigest()
                (run / apps.MANIFEST).write_text(json.dumps(manifest))
                with self.assertRaises(ValueError):
                    apps.verify(run)  # A mixed v3 batch must never route anywhere.
            manifest['version'] = version
            raw = json.dumps(manifest).encode()
            (run / apps.MANIFEST).write_bytes(raw)
            _device.event(self.archive.parent, 'apps_created', source=_device.scope(str(self.source)),
                          run=run.name, files=sorted(manifest['files']), manifest_sha256=hashlib.sha256(raw).hexdigest(),
                          target=None)
            self.round_trip(run, 'myarch/' + run.name, '--allow-plaintext')
            self.cli('record.py', '--history-only')
            self.assertIn('| 已完成 | 通过 |', self.report.read_text())
            self.assertNotIn('apps/rime', self.report.read_text())
        self.assertEqual(self.report.read_text().count(run.name), 2)

    @unittest.skipUnless(shutil.which('rclone', path=os.defpath), 'requires rclone alias backend')
    def test_old_whole_tree(self):
        with patch('_app_record.record_run'):
            run = apps.create(['rime'])
        payload = apps.pack(apps.tree(self.source, 'apps/rime'))
        (run / 'rime.tar.zst').write_bytes(payload)
        obj = json.loads((run / apps.MANIFEST).read_bytes())
        obj.pop('installation_id')
        obj.pop('size_bytes')
        obj.update(version=3, files={'rime.tar.zst': hashlib.sha256(payload).hexdigest()})
        (run / apps.MANIFEST).write_text(json.dumps(obj))
        from _app_record import record_run
        record_run(run, apps.verify(run))
        self.cli('app_cloud.py', 'upload', run, '--apply', '--allow-plaintext', fail=True)
        path = self.root / 'alias/baidu/backup/apps/rime' / run.name[7:]
        shutil.copytree(run, path)
        record_run(run, obj, 'upload_requested', _device.target_id(apps.RIME_REMOTE))
        self.cli('app_cloud.py', 'readback', run, '--apply')
        self.assertIn('| 已完成 | 通过 |', self.report.read_text())
        self.cli('apps.py', 'restore', run, self.root / 'old', '--apply')
        self.assertEqual({p.name for p in (self.root / 'old/apps/rime').iterdir()}, {'archlinux', 'y7000p'})
        apps.create(['rime'])
        self.assertNotIn('| 已完成 | 通过 |', self.report.read_text())

    @unittest.skipUnless(shutil.which('rclone', path=os.defpath), 'requires rclone alias backend')
    def test_v3_and_v5_separate_targets(self):
        import _app_record
        with patch('_app_record.record_run'):
            old = apps.create(['keepass'])
        obj = apps.verify(old)
        obj['version'] = 3
        (old / apps.MANIFEST).write_text(json.dumps(obj))
        _app_record.record_run(old, apps.verify(old))
        shared = _device.target_id('alist:/baidu/backup/apps/keepass')
        legacy = _device.target_id('alist:/baidu/backup/apps/myarch/keepass')
        for stage in ('upload_requested', 'readback_verified'):
            _app_record.record_run(old, obj, stage, shared)
        self.assertNotIn('| 通过 |', self.report.read_text())
        self.round_trip(old, 'myarch/keepass/' + old.name[7:])
        self.assertIn('| 已完成 | 通过 |', self.report.read_text())
        new = apps.create(['keepass'])
        for stage in ('upload_requested', 'readback_verified'):
            _app_record.record_run(new, apps.verify(new), stage, legacy)
        rows = json.loads(self.cli('app_retention.py', '--scope', 'cloud'))['runs']
        self.assertTrue(rows[old.name]['recorded_readback'])
        self.assertFalse(rows[new.name]['recorded_readback'])
        self.assertNotIn('| 通过 |', self.report.read_text())
        self.round_trip(new, 'keepass/' + new.name[7:])

    @unittest.skipUnless(shutil.which('rclone', path=os.defpath), 'requires rclone alias backend')
    def test_shared_versions_and_foreign_restore(self):
        def export(path, limit):
            apps._write(path, host.encode())
            return hashlib.sha256(host.encode()).hexdigest(), b'envelope-' + host.encode()

        plans, downloads = [], {}
        for host in _device.DEVICES:
            home = self.root / ('home-' + host)
            source = home / 'source'
            shutil.copytree(self.source, source)
            (home / 'sitecustomize.py').write_text(f"import socket\nsocket.gethostname = lambda: '{host}'\n")
            state = home / 'state'
            local = state if host == 'myarch' else state / host
            with patch.dict(self.env, HOME=str(home), PYTHONPATH=str(home), BACKUP_SOURCE_ROOT=str(source),
                            BACKUP_STATE_DIR=str(state)), patch.object(self, 'report', source / 'backup-record.md'), \
                    patch.multiple(_device, DEVICE=host, SOURCE=source, state_dir=lambda: local), \
                    patch.object(_magpie_backup, 'export_magpie', export):
                for app in ('keepass', 'scriptcat', 'magpie'):
                    run = apps.create([app])
                    obj = apps.verify(run)
                    self.assertEqual((obj['version'], obj['device']), (5, host))
                    evidence = json.loads(_device.history(local).read_bytes().splitlines()[-1])
                    flags = ['--allow-plaintext'] if app == 'scriptcat' else []
                    remote = self.round_trip(run, app + '/' + run.name[7:], *flags)
                    if host == 'y7000p':
                        self.assertEqual(len(list(remote.parent.iterdir())), 2)
                        downloads[app] = (self.root / run.name, evidence['manifest_sha256'])
                plans.append(home / 'plan.json')
                apps._write(plans[-1], self.cli('app_retention.py', '--scope', 'cloud').encode())
        joint = json.loads(self.cli('app_retention.py', '--joint', *plans))
        self.assertEqual(len(joint['runs']), 6)
        for app, (run, digest) in downloads.items():
            dest = self.root / ('recovery-' + app)
            args = ['restore', run, dest, '--source-device', 'y7000p', '--manifest-sha256', digest]
            self.cli('apps.py', *args)
            self.assertFalse(dest.exists())
            self.cli('apps.py', *args, '--apply')
            expected = self.root / ('restored-' + run.name)
            self.assertEqual({p.relative_to(dest): p.read_bytes() for p in dest.rglob('*') if p.is_file()},
                             {p.relative_to(expected): p.read_bytes() for p in expected.rglob('*') if p.is_file()})
            self.cli('apps.py', *args, '--apply', fail=True)
        dest = self.root / 'rejected'
        for options in ([], ['--source-device', 'y7000p'], ['--manifest-sha256', digest],
                        ['--source-device', 'myarch', '--manifest-sha256', digest],
                        ['--source-device', 'y7000p', '--manifest-sha256', '0' * 64]):
            self.cli('apps.py', 'restore', run, dest, *options, '--apply', fail=True)
        self.cli('apps.py', 'restore', remote, dest, *args[3:], '--apply', fail=True)
        self.assertFalse(dest.exists())
        self.assertFalse(self.report.exists())
        self.assertFalse(_device.history(self.archive.parent).exists())

    @unittest.skipUnless(shutil.which('rclone', path=os.defpath), 'requires rclone alias backend')
    def test_laptop(self):
        installation(self.root, self.source, 'y7000p')
        (self.root / 'sitecustomize.py').write_text("import socket\nsocket.gethostname = lambda: 'y7000p'\n")
        output = self.cli('apps.py', 'create', 'keepass', 'rime', '--apply')
        vault, rime = map(Path, output.splitlines())
        with patch.dict(self.env, RCLONE_CONFIG_ALIST_URL=''):
            self.cli('app_cloud.py', 'upload', rime, '--apply', '--allow-plaintext', fail=True)
        self.round_trip(rime, 'rime/y7000p/' + rime.name[7:], '--allow-plaintext')
        restored = self.root / ('restored-' + rime.name) / 'apps/rime'
        self.assertEqual([p.name for p in restored.iterdir()], ['y7000p'])
        self.round_trip(vault, 'keepass/' + vault.name[7:])
        self.assertEqual(self.report.read_text().count('| 已完成 | 通过 |'), 2)

        # Consume the laptop's actual uploaded version in a fresh desktop home.
        desktop = self.root / 'receiving'
        source = desktop / 'source'
        (source / 'apps/rime').mkdir(parents=True)
        installation(desktop, source)
        (desktop / 'sitecustomize.py').write_text("import socket\nsocket.gethostname = lambda: 'myarch'\n")
        with patch.dict(self.env, HOME=str(desktop), PYTHONPATH=str(desktop),
                        BACKUP_SOURCE_ROOT=str(source), BACKUP_STATE_DIR=str(desktop / 'state')):
            self.cli('rime_pull.py', '--apply', '--trust-cloud')
        self.assertEqual((source / 'apps/rime/y7000p/dict.txt').read_bytes(), b'fixture')
        self.assertFalse((source / 'apps/rime/archlinux').exists())


if __name__ == '__main__':
    unittest.main()
