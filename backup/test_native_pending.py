"""Offline evidence with synthetic homes, native archives and no external commands."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _app_record
import _device as device
import apps
import record

HERE = Path(__file__).resolve().parent


class Native(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / 'source'
        self.state = self.root / 'state'
        self.report = self.source / 'backup-record.md'
        self.rime = self.file('apps/rime/private-dict')
        self.cat = self.file('extensions/ScriptCat/private-script')
        self.vault = self.file('secrets/keepassxc/Passwords.kdbx')
        self.file('apps/magpie/magpie-20261227-160031-auto.json')
        self.file('apps/magpie/usage/private-log.magpie-agents')
        self.file('apps/magpie/magpie.magpie-backup')
        (self.root / 'sitecustomize.py').write_text(
            "import os, socket, subprocess\nsocket.gethostname = lambda: os.environ['FIXTURE_HOST']\n"
            "def forbidden(*args, **kwargs): raise AssertionError('unexpected external access')\n"
            "socket.socket = subprocess.Popen = forbidden\n")
        self.env = dict(HOME=str(self.root), PATH='/nonexistent', TMPDIR=str(self.root),
                        BACKUP_SOURCE_ROOT=str(self.source), BACKUP_STATE_DIR=str(self.state),
                        PYTHONPATH=str(self.root), FIXTURE_HOST='myarch')
        self.enterContext(patch.dict(os.environ, self.env, clear=True))
        self.enterContext(patch.multiple(device, DEVICE='myarch', HOST='myarch', SOURCE=self.source,
                                         state_dir=lambda: self.state))

    def file(self, name):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'fixture')
        return path

    def cli(self, *args, fail=False):
        result = subprocess.run([sys.executable, '-B', *args], cwd=HERE, env=self.env,
                                text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode == 0, not fail, result.stderr)
        return result.stdout

    def pending(self):
        return json.loads((self.state / 'pending.json').read_bytes())['summary']

    def watch(self):
        result = json.loads(self.cli('watch.py', '--debounce', '0.01', '--duration', '0.15'))
        self.assertEqual(result['pending'], self.pending())
        return result['pending']

    def test_offline(self):
        self.cli('record.py')
        self.assertEqual(self.pending()['apps']['rime']['local'], 'untracked')
        self.assertIn('\u65B0\u9C9C\u5EA6\u672A\u77E5', self.report.read_text())
        self.assertEqual(self.report.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.watch()['uncovered'], 0)
        self.file('apps/alma/private-file')
        self.file('secrets/new-private-file')
        self.assertEqual(self.watch()['uncovered'], 2)
        self.assertNotIn('private', self.report.read_text())
        self.assertFalse((self.root / '.local').exists())
        output = self.root / 'offline.md'
        self.cli('record.py', '--output', output)
        self.assertIn('新鲜度未知', output.read_text())
        output.write_text('not a report')
        self.cli('record.py', '--output', output, fail=True)
        self.assertEqual(output.read_text(), 'not a report')
        self.env['FIXTURE_HOST'] = 'y7000p'
        before = self.report.read_bytes()
        self.cli('record.py', fail=True)
        self.assertEqual(before, self.report.read_bytes())
        self.report.unlink()
        self.cli('record.py')
        self.assertIn('\u672C\u673A\uFF1Ay7000p', self.report.read_text())
        self.assertTrue((self.state / 'y7000p/pending.json').is_file())

    def test_per_app(self):
        apps.create(['rime', 'scriptcat'])
        apps.create(['keepass'])
        self.assertEqual(self.pending()['apps']['keepass']['local'], 'verified')
        old = self.cat.stat()
        self.cat.write_bytes(b'changed')
        os.utime(self.cat, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.rime.rename(self.rime.with_name('another'))
        self.vault.unlink()
        by_app = self.watch()['apps']
        self.assertEqual(by_app['rime']['added'], 1)
        self.assertEqual(by_app['rime']['removed'], 1)
        self.assertEqual(by_app['scriptcat']['modified'], 1)
        self.assertEqual(by_app['keepass']['local'], 'missing')
        self.vault.write_bytes(b'changed')
        apps.create(['scriptcat'])
        by_app = self.pending()['apps']
        self.assertEqual(by_app['rime']['local'], 'changed')
        self.assertEqual(by_app['scriptcat']['local'], 'verified')
        self.assertEqual(by_app['keepass']['modified'], 1)
        self.cat.unlink()
        self.assertEqual(self.watch()['apps']['scriptcat']['local'], 'missing')

    def test_no_fallback(self):
        apps.create(['rime'])
        latest = apps.create(['rime'])
        manifest = latest / apps.MANIFEST
        raw = manifest.read_bytes()
        manifest.write_bytes(raw + b' ')
        self.assertEqual(self.watch()['apps']['rime']['local'], 'invalid')
        manifest.write_bytes(raw)
        payload = latest / apps.PAYLOAD['rime']
        payload.write_bytes(bytes(payload.stat().st_size))
        self.assertEqual(self.watch()['apps']['rime']['local'], 'invalid')
        latest.rename(self.root / 'missing')
        self.assertEqual(self.watch()['apps']['rime']['local'], 'invalid')
        self.env['BACKUP_SOURCE_ROOT'] = str(self.root / 'other')
        (self.root / 'other').mkdir()
        self.cli('record.py')
        self.assertEqual(self.pending()['apps']['rime']['local'], 'untracked')

    def test_device_and_target(self):
        self.env['FIXTURE_HOST'] = 'y7000p'
        self.env['RCLONE_CONFIG_ALIST_URL'] = 'https://fixture.invalid/dav'
        self.state /= 'y7000p'
        with patch.multiple(device, DEVICE='y7000p', HOST='y7000p'):
            run = apps.create(['keepass'])
            manifest = apps.verify(run)
            target = device.target_id('alist:/baidu/backup/apps/y7000p', self.env['RCLONE_CONFIG_ALIST_URL'])
            for stage in ('upload_requested', 'readback_verified'):
                _app_record.record_run(run, manifest, stage, target)
        self.assertEqual(self.watch()['apps']['keepass']['cloud'], 'verified')
        self.env.pop('RCLONE_CONFIG_ALIST_URL')
        self.assertEqual(self.watch()['apps']['keepass']['cloud'], 'unknown')
        self.assertEqual(self.pending()['apps']['keepass']['local'], 'verified')
        self.assertNotIn('fixture.invalid', self.report.read_text())

    def test_cloud(self):
        run = apps.create(['keepass'])
        manifest = apps.verify(run)
        target = device.target_id('alist:/baidu/backup/apps/myarch')

        def event(stage, expected, destination=target):
            _app_record.record_run(run, manifest, stage, destination)
            info = self.pending()['apps']['keepass']
            self.assertEqual(info['cloud'], expected)
            self.assertEqual(info['local'], 'verified')

        event('upload_requested', 'unverified')
        event('readback_verified', 'unverified', 'a' * 64)
        event('readback_verified', 'verified')
        event('upload_requested', 'verified', 'a' * 64)
        self.assertIn('\u4E91\u7AEF\u5386\u53F2\u56DE\u8BFB\uFF1A\u5DF2\u901A\u8FC7', self.report.read_text())
        event('upload_requested', 'unverified')
        self.assertNotIn('\u4E91\u7AEF\u5386\u53F2\u56DE\u8BFB\uFF1A\u5DF2\u901A\u8FC7', self.report.read_text())
        event('readback_verified', 'verified')
        event('readback_failed', 'unverified')
        event('readback_verified', 'verified')
        event('upload_failed', 'unverified')
        event('readback_verified', 'unverified')
        event('upload_requested', 'unverified')
        event('readback_verified', 'verified')
        self.vault.write_bytes(b'changed')
        info = self.watch()['apps']['keepass']
        self.assertEqual((info['local'], info['cloud']), ('changed', 'verified'))
        apps.create(['keepass'])
        self.assertEqual(self.pending()['apps']['keepass']['cloud'], 'unknown')

    def test_magpie(self):
        def export(path, limit):
            apps._write(path, b'export')
            return hashlib.sha256(b'export').hexdigest(), b'fixture envelope'

        with patch('_magpie_backup.export_magpie', export):
            run = apps.create(['magpie'])
        summary = self.pending()
        self.assertEqual(summary['apps']['magpie']['local'], 'export_only')
        self.file('apps/magpie/usage/extra.magpie-agents')
        self.file('apps/magpie/magpie-20260102-030405-auto.json')
        (self.source / 'apps/magpie/magpie-20261227-160031-auto.json').unlink()
        self.assertEqual(self.watch(), summary)
        for name in ('auto.json', 'magpie-20261227-16003-auto.json', 'other.magpie-backup',
                     'usage/other', 'usage/sub/file.magpie-agents'):
            self.file('apps/magpie/' + name)
        self.assertEqual(self.watch()['uncovered'], 5)
        (run / apps.PASSWORD).write_bytes(b'damaged')
        self.assertEqual(self.watch()['apps']['magpie']['local'], 'invalid')

    def test_preserve_history_and_reject_bad_reports(self):
        self.cli('record.py')
        path = self.state / 'pending.json'
        data = json.loads(path.read_bytes())
        repo = self.root / '.local/share/restic/myarch'
        data.update(snapshot='a' * 64, repository=device.scope(str(repo)), baseline={'c' * 64: {}})
        path.write_text(json.dumps(data))
        self.report.write_text(record.header().partition('- restic')[0] + record.RESTIC +
                               '\n- \u5FEB\u7167 ID\uFF1Aaaaaaaaa\n## \u672C\u5730\u4E0E\u4E91\u7AEF\n\n' + record.PENDING +
                               '\n- \u65E7\u5DEE\u5F02\uFF1A\u65B0\u589E 91\n' + record.PENDING_END + '\n\n')
        self.assertNotIn('core', self.watch())
        before = self.report.read_text()
        self.assertIn(record.HISTORY, before)
        self.assertNotIn('\u65B0\u589E 91', before)
        apps.create(['rime'])
        self.cli('record.py')
        good = self.report.read_text()
        self.assertIn('\u5FEB\u7167 ID\uFF1Aaaaaaaaa', good)
        self.assertEqual(json.loads(path.read_bytes())['baseline'], data['baseline'])
        self.assertEqual(before.partition(record.MARK)[2], good.partition(record.MARK)[2])
        legacy = json.loads(self.cli('watch.py', '--legacy-restic', '--duration', '0.01'))
        self.assertEqual(legacy['pending']['core']['removed'], 1)
        self.assertEqual(json.loads(path.read_bytes())['snapshot'], data['snapshot'])
        self.assertNotIn('core', self.watch())
        for bad in (good.replace(record.APP_END, ''), good.replace(record.PENDING, record.PENDING * 2),
                    good + 'extra', good.replace(record.END, record.PENDING + '\n' + record.END)):
            self.report.write_text(bad)
            self.cli('record.py', fail=True)
            self.watch()
            self.assertEqual(self.report.read_text(), bad)


if __name__ == '__main__':
    unittest.main()
