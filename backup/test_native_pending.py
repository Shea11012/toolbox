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
from test_rime import installation
import record

HERE = Path(__file__).resolve().parent


class Native(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / 'source'
        self.state = self.root / 'state'
        self.report = self.source / 'backup-record.md'
        self.rime = self.file('apps/rime/archlinux/private-dict')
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

    def check(self):
        self.cli('record.py')
        return self.pending()

    def test_offline(self):
        self.cli('record.py')
        self.assertEqual(self.pending()['apps']['rime']['local'], 'untracked')
        self.assertIn('\u65B0\u9C9C\u5EA6\u672A\u77E5', self.report.read_text())
        self.assertEqual(self.report.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.check()['uncovered'], 0)
        self.file('apps/alma/private-file')
        self.file('secrets/new-private-file')
        self.assertEqual(self.check()['uncovered'], 2)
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
        installation(self.root, self.source)
        apps.create(['rime'])
        apps.create(['scriptcat'])
        apps.create(['keepass'])
        self.assertFalse((self.state / 'pending.json').exists())
        self.assertEqual(self.check()['apps']['keepass']['local'], 'verified')
        old = self.cat.stat()
        self.cat.write_bytes(b'changed')
        os.utime(self.cat, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.rime.rename(self.rime.with_name('another'))
        self.vault.unlink()
        by_app = self.check()['apps']
        self.assertEqual(by_app['rime']['local'], 'archive_only')
        self.assertNotIn('added', by_app['rime'])
        self.assertNotIn('修改', next(line for line in self.report.read_text().splitlines() if line.startswith('- Rime')))
        self.assertEqual(by_app['scriptcat']['modified'], 1)
        self.assertEqual(by_app['keepass']['local'], 'missing')
        self.vault.write_bytes(b'changed')
        apps.create(['scriptcat'])
        by_app = self.check()['apps']
        self.assertEqual(by_app['rime']['local'], 'archive_only')
        self.assertEqual(by_app['scriptcat']['local'], 'verified')
        self.assertEqual(by_app['keepass']['modified'], 1)
        self.cat.unlink()
        self.assertEqual(self.check()['apps']['scriptcat']['local'], 'missing')

    def test_no_fallback(self):
        installation(self.root, self.source)
        apps.create(['rime'])
        latest = apps.create(['rime'])
        manifest = latest / apps.MANIFEST
        raw = manifest.read_bytes()
        manifest.write_bytes(raw + b' ')
        self.assertEqual(self.check()['apps']['rime']['local'], 'invalid')
        manifest.write_bytes(raw)
        payload = latest / apps.PAYLOAD['rime']
        payload.write_bytes(bytes(payload.stat().st_size))
        self.assertEqual(self.check()['apps']['rime']['local'], 'invalid')
        latest.rename(self.root / 'missing')
        self.assertEqual(self.check()['apps']['rime']['local'], 'invalid')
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
            target = device.target_id('alist:/baidu/backup/apps/keepass', self.env['RCLONE_CONFIG_ALIST_URL'])
            for stage in ('upload_requested', 'readback_verified'):
                _app_record.record_run(run, manifest, stage, target)
        self.assertEqual(self.check()['apps']['keepass']['cloud'], 'verified')
        endpoint = self.env.pop('RCLONE_CONFIG_ALIST_URL')
        self.assertEqual(self.check()['apps']['keepass']['cloud'], 'unknown')
        self.assertNotIn('| 通过 |', self.report.read_text())
        self.cli('record.py', '--history-only', '--openlist-url', endpoint)
        self.assertIn('| 已完成 | 通过 |', self.report.read_text())
        self.assertEqual(self.pending()['apps']['keepass']['local'], 'verified')
        self.assertNotIn('fixture.invalid', self.report.read_text())

    def test_cloud(self):
        run = apps.create(['keepass'])
        manifest = apps.verify(run)
        target = device.target_id('alist:/baidu/backup/apps/keepass')

        def event(stage, upload, result, destination=target):
            with patch('_pending.scan', side_effect=AssertionError), patch('_native.recover', side_effect=AssertionError):
                _app_record.record_run(run, manifest, stage, destination)
            line, = [s for s in self.report.read_text().splitlines() if s.startswith('| KeePass')]
            self.assertIn(f"| {manifest['created_at']} | myarch | {run.name} | {upload} | {result} |", line)
            self.assertTrue(line.endswith('| alist:/baidu/backup/apps/keepass |'))
            line = line.rsplit(' | ', 1)[0] + ' |'
            if result == '未知':
                self.assertTrue(line.endswith('| 未知 |'))
            else:
                events = map(json.loads, reversed(device.history(self.state).read_bytes().splitlines()))
                stamp = next(e['checked_at'] for e in events if e['target'] == target)
                self.assertTrue(line.endswith(f'| {stamp} |'))

        old = device.target_id('alist:/baidu/backup/apps/myarch/keepass')
        event('upload_requested', '未知', '未知', old)
        event('readback_verified', '未知', '未知', old)
        for stage in ('apps_upload_requested', 'apps_readback_verified'):
            entry = json.loads(device.history(self.state).read_bytes().splitlines()[-1])
            entry.update(device='y7000p', stage=stage, target=target)
            with device.history(self.state).open('a') as history:
                history.write(json.dumps(entry) + '\n')
        event('readback_verified', '未知', '未知')
        event('upload_requested', '已完成', '未知')
        event('readback_verified', '已完成', '未知', 'a' * 64)
        event('readback_verified', '已完成', '通过')
        event('upload_requested', '已完成', '通过', 'a' * 64)
        event('upload_requested', '已完成', '未知')
        event('readback_verified', '已完成', '通过')
        event('readback_failed', '已完成', '失败')
        event('readback_verified', '已完成', '通过')
        event('upload_failed', '失败', '未知')
        event('readback_verified', '失败', '未知')
        event('upload_requested', '已完成', '未知')
        event('readback_verified', '已完成', '通过')
        self.vault.write_bytes(b'changed')
        info = self.check()['apps']['keepass']
        self.assertEqual((info['local'], info['cloud']), ('changed', 'verified'))
        latest = apps.create(['keepass'])
        _app_record.record_run(run, manifest, 'readback_verified', target)
        self.assertNotIn('| 通过 |', self.report.read_text())
        self.assertIn(latest.name, self.report.read_text())
        self.assertNotIn(run.name, self.report.read_text())
        self.assertEqual(self.check()['apps']['keepass']['cloud'], 'unknown')

    def test_magpie(self):
        def export(path, limit):
            apps._write(path, b'export')
            return hashlib.sha256(b'export').hexdigest(), b'fixture envelope'

        with patch('_magpie_backup.export_magpie', export):
            run = apps.create(['magpie'])
        summary = self.check()
        self.assertEqual(summary['apps']['magpie']['local'], 'export_only')
        self.file('apps/magpie/usage/extra.magpie-agents')
        self.file('apps/magpie/magpie-20260102-030405-auto.json')
        (self.source / 'apps/magpie/magpie-20261227-160031-auto.json').unlink()
        self.assertEqual(self.check(), summary)
        for name in ('auto.json', 'magpie-20261227-16003-auto.json', 'other.magpie-backup',
                     'usage/other', 'usage/sub/file.magpie-agents'):
            self.file('apps/magpie/' + name)
        self.assertEqual(self.check()['uncovered'], 5)
        (run / apps.PASSWORD).write_bytes(b'damaged')
        self.assertEqual(self.check()['apps']['magpie']['local'], 'invalid')

    def test_state_transition(self):
        self.env.pop('BACKUP_STATE_DIR')
        for host in ('myarch', 'y7000p'):
            self.env['FIXTURE_HOST'] = host
            installation(self.root, self.source, host)
            self.file(f'apps/rime/{apps.RIME_IDS[host]}/private-dict')
            home = self.root / '.local/state' if host == 'myarch' else self.root / 'xdg'
            if host == 'y7000p':
                self.env['XDG_STATE_HOME'] = str(home)
            old, new = home / 'restic-backup', home / 'personal-backup'
            self.env['RCLONE_CONFIG_ALIST_URL'] = 'https://fixture.invalid/dav'
            staging = home / 'fixture'
            with patch.dict(self.env, BACKUP_STATE_DIR=str(staging)):
                run = Path(self.cli('apps.py', 'create', 'rime', '--apply').strip())
            history = run.parent.parent / f'history-{host}.jsonl'
            event = json.loads(history.read_bytes())
            # Reproduce pre-layout history, including a device-local laptop Rime batch.
            manifest = json.loads((run / apps.MANIFEST).read_bytes())
            manifest.pop('size_bytes')
            manifest.pop('installation_id')
            manifest['version'] = 1
            raw = json.dumps(manifest).encode()
            (run / apps.MANIFEST).write_bytes(raw)
            event.pop('manifest_version')
            event['manifest_sha256'] = hashlib.sha256(raw).hexdigest()
            history.write_text(json.dumps(event) + '\n')
            event['target'] = device.target_id(f'alist:/baidu/backup/apps/{host}', self.env['RCLONE_CONFIG_ALIST_URL'])
            with history.open('a') as stream:
                for stage in ('apps_upload_requested', 'apps_readback_verified'):
                    stream.write(json.dumps(dict(event, stage=stage)) + '\n')
            original = history.read_bytes()
            staging.rename(old)
            for cmd in (('record.py',), ('record.py', '--history-only'),
                        ('apps.py', 'create', 'rime', '--apply'), ('compare.py', '--manifest')):
                self.cli(*cmd, fail=True)
            self.assertFalse(new.exists())
            new.mkdir(mode=0o700)  # Also refuse a split root, even if a service created it.
            self.cli('record.py', fail=True)
            self.assertEqual(list(new.iterdir()), [])
            new.rmdir()
            old.rename(new)
            old.symlink_to(new)
            self.cli('record.py', fail=True)
            old.unlink()
            self.state = new if host == 'myarch' else new / host
            self.assertTrue((self.state / 'apps' / run.name).is_dir())
            self.cli('record.py')
            self.assertEqual((self.state / history.name).read_bytes(), original)
            info = self.pending()['apps']['rime']
            self.assertEqual((info['local'], info['cloud']), ('archive_only', 'verified'))
            self.assertEqual(new.stat().st_mode & 0o777, 0o700)
            self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)
            for name in ('operation.lock', 'pending.lock', 'history.lock', 'pending.json'):
                self.assertEqual((self.state / name).stat().st_mode & 0o777, 0o600)
            self.report.unlink()
        override = self.root / 'override'
        self.cli('record.py', '--state-dir', override)
        self.assertTrue((override / 'y7000p/pending.json').is_file())

    def historical(self, host):
        origin = 'home-laptop' if host == 'y7000p' else host
        extra = ('- \u4E91\u7AEF resources\uFF1A2 \u4E2A\u6587\u4EF6\uFF0C1.0 MiB\n- \u4E91\u7AEF notes\uFF1A\u67E5\u8BE2\u5931\u8D25\u6216\u5F52\u6863\u4E0D\u5B8C\u6574\n'
                 if host == 'myarch' else '')
        return (f'# \u5907\u4EFD\u8BB0\u5F55\n\n- \u68C0\u67E5\u65F6\u95F4\uFF1A2026-01-01T11:00:00+08:00\n- \u672C\u673A\uFF1A{host}\uFF08{host}\uFF09\n\n'
                '## restic \u5386\u53F2\u8BB0\u5F55\uFF08\u4EC5\u4F9B\u6062\u590D\uFF0C\u4E0D\u4F5C\u4E3A\u5F53\u524D\u57FA\u7EBF\uFF09\n\n'
                f'- \u5FEB\u7167\u6765\u6E90\uFF08hostname\uFF09\uFF1A{origin}\uFF08{host}\uFF09\n- \u53D8\u66F4\u6765\u6E90\uFF1A\u672A\u77E5\n- \u672C\u5730\u5FEB\u7167\uFF1A\u5DF2\u5B58\u5728\n'
                '- \u4E0A\u4F20\u8BF7\u6C42\uFF1A\u5DF2\u5B8C\u6210 2026-01-01T10:00:00+08:00\n- \u4E91\u7AEF\u56DE\u8BFB\u6062\u590D\u9A8C\u8BC1\uFF1A\u672A\u9A8C\u8BC1\n'
                '- \u672C\u5730\u72B6\u6001\u6458\u8981\uFF0C\u4E0D\u4EE3\u8868\u6062\u590D\u9A8C\u8BC1\u6210\u529F\u3002\n\n## \u6838\u5FC3\u914D\u7F6E\u4E0E\u654F\u611F\u6570\u636E\uFF08restic\uFF09\n\n'
                '- \u5FEB\u7167 ID\uFF1Aaaaaaaaa\n- \u521B\u5EFA\u65F6\u95F4\uFF1A2026-01-01 09:00:00 +0800\n- \u5FEB\u7167\u7EDF\u8BA1\uFF1A991 \u4E2A\u6587\u4EF6\uFF0C2.0 MiB\n'
                '- \u5386\u53F2\u5FEB\u7167\uFF0C\u4E0D\u4EE3\u8868\u5F53\u524D\u5E94\u7528\u8986\u76D6\u3002\n\n## \u672C\u5730\u4E0E\u4E91\u7AEF\n\n- \u672C\u5730\u5BFC\u51FA\u5F52\u6863\uFF1A2 \u5BF9\n'
                '- \u672C\u5730 resources\uFF1A0 \u4E2A\u6587\u4EF6\uFF0C0 B\n- \u672C\u5730 notes\uFF1A\u4E0D\u53EF\u7528\n- \u4E91\u7AEF restic\uFF1A13 \u5BF9\n' + extra + '\n')

    def legacy_sections(self, host, run):
        stamp = '2026-01-01T11:00:00+08:00'
        return (f'{record.APP}\n{record.APP_TITLE}\n\n- 核对时间：{stamp}\n- 归档设备：{host}；批次：{run.name}\n'
                f'- 文件：rime.tar.zst\n- 状态：本地文件恢复校验通过；未上传；未验证应用导入或解锁。\n{record.APP_END}\n\n'
                f'{record.PENDING}\n## 本机待处理（应用原生备份）\n\n- 核对时间：{stamp}\n'
                '- Rime：源已变化\n- ScriptCat：未知\n- KeePass (KDBX)：未知\n- Magpie：未知\n'
                '- 其他未覆盖的核心普通文件：0\n- resources：未知\n- notes：未知\n'
                f'- 仅据本机保存的证据，未实时验证云端或对端，需手动核对。\n{record.PENDING_END}\n\n'
                f'{record.MARK}\n## 本机监听摘要\n\n- 扫描时间：{stamp}\n- 相对上次本机扫描的元数据差异：'
                f'新增 0，修改 1，删除 0\n{record.WATCH_NOTE}\n{record.END}\n')

    def test_ledger_without_history(self):
        self.cli('record.py', '--history-only')
        text = self.report.read_text()
        for label in ('Rime', 'ScriptCat', 'KeePass (KDBX)', 'Magpie'):
            self.assertIn(f'| {label} |' + ' 未知 |' * 6, text)
        self.assertFalse((self.state / 'pending.json').exists())
        self.assertFalse(device.history(self.state).exists())
        original = self.root / 'original'
        self.report.rename(original)
        self.report.symlink_to(original)
        self.cli('record.py', '--history-only', fail=True)
        self.report.unlink()
        self.report.hardlink_to(original)
        self.cli('record.py', '--history-only', fail=True)
        self.assertEqual(original.read_text(), text)
        self.assertTrue(self.report.samefile(original))

    def test_history_only(self):
        installation(self.root, self.source)
        with patch('_pending.scan', side_effect=AssertionError):
            run = apps.create(['rime'])
            other = apps.create(['scriptcat'])
        header = self.historical('myarch').partition('## restic')[0]
        old = header + self.legacy_sections('myarch', run)
        self.report.write_text(old)
        history = device.history(self.state)
        original = history.read_bytes()
        run.rename(self.root / 'away')
        pending = self.state / 'pending.json'
        pending.write_text('do not read')
        with (self.root / 'sitecustomize.py').open('a') as stream:
            stream.write('os.fwalk = forbidden\n')
        for _ in range(2):
            self.cli('record.py', '--history-only')
            text = self.report.read_text()
            self.assertEqual(text.count(run.name), 1)
            self.assertIn(other.name, text)
            self.assertNotIn(record.MARK, text)
            self.assertNotIn('监听', text)
            self.assertNotIn('源已变化', text)
            self.assertIn('检查时间及结果：未知', text)
            self.assertEqual(history.read_bytes(), original)
            self.assertEqual(pending.read_text(), 'do not read')
        saved, = self.state.glob('historical-*-backup-record.md')
        self.assertEqual(saved.read_text(), old)
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.report.write_text(old)
        saved.write_text('conflict')
        self.cli('record.py', '--history-only', fail=True)
        self.assertEqual(self.report.read_text(), old)
        self.assertEqual(saved.read_text(), 'conflict')

    def test_preserve_history(self):
        for host in ('myarch', 'y7000p'):
            self.env['FIXTURE_HOST'] = host
            installation(self.root, self.source, host)
            self.file(f'apps/rime/{apps.RIME_IDS[host]}/private-dict')
            if host == 'y7000p':
                self.state /= host
            run = Path(self.cli('apps.py', 'create', 'rime', '--apply').strip())
            self.check()
            section = self.legacy_sections(host, run)
            section = section.replace(record.APP_TITLE, record.OLD_APP_TITLE).replace(record.WATCH_NOTE, record.OLD_WATCH_NOTE)
            section = section.replace('- \u4EC5\u636E\u672C\u673A', '- restic \u5386\u53F2\u5BF9\u7167\uFF08\u4E0D\u8BA1\u5165\u539F\u751F\u5F85\u5904\u7406\uFF09\uFF1A\u76F8\u5BF9\u5FEB\u7167 aaaaaaaa\uFF1A\u65B0\u589E 91\n- \u4EC5\u636E\u672C\u673A')
            path = self.state / 'pending.json'
            data = json.loads(path.read_bytes())
            data.update(snapshot='a' * 64, repository='b' * 64, baseline={'c' * 64: {}})
            data['summary']['core'] = {'added': 91}
            path.write_text(json.dumps(data))
            history = self.state / f'history-{host}.jsonl'
            evidence = history.read_bytes()
            old = self.historical(host)
            for prefix in (old, old.replace('- \u5386\u53F2\u5FEB\u7167\uFF0C\u4E0D\u4EE3\u8868\u5F53\u524D\u5E94\u7528\u8986\u76D6\u3002\n', ''),
                           old.partition('\n\n## restic')[0] + '\n- restic\uFF1A\u672A\u67E5\u8BE2\n\n'):
                original = prefix + section
                if host == 'y7000p' and prefix == old:
                    original = original.replace('y7000p（y7000p）', 'y7000p（home-laptop）')
                self.report.write_text(original)
                self.cli('record.py')
                current = self.report.read_text()
                self.assertIn(f'- 本机：{host}（{host}）', current)
                for token in ('restic', '\u5FEB\u7167', '\u65B0\u589E 91', '991 \u4E2A\u6587\u4EF6', '\u4E91\u7AEF notes\uFF1A'):
                    self.assertNotIn(token, current)
                self.assertNotIn(record.MARK, current)
                for token in (run.name, record.APP, record.PENDING):
                    self.assertEqual(current.count(token), 1)
                self.assertIn(original, [p.read_text() for p in self.state.glob('historical-*-backup-record.md')])
                self.assertEqual(history.read_bytes(), evidence)
                self.assertEqual(self.pending()['apps']['rime']['local'], 'archive_only')
            self.assertNotIn('core', self.pending())
            self.assertFalse(json.loads(path.read_bytes()).keys() & {'baseline', 'snapshot', 'repository'})
            copy, = self.state.glob('historical-*-pending.json')
            self.assertEqual(json.loads(copy.read_bytes()), data)
            self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
            self.report.unlink()

    def test_reject_bad_reports(self):
        installation(self.root, self.source)
        run = apps.create(['rime'])
        ledger = self.report.read_text()
        header = self.historical('myarch')
        section = self.legacy_sections('myarch', run)
        old = header + section
        good = header.partition('## restic')[0] + section
        for bad in (ledger + 'extra', ledger.replace(run.name, 'other'), ledger.replace(record.PENDING, ''),
                    good.replace(record.APP_END, ''), good.replace(record.PENDING, record.PENDING * 2),
                    good + 'extra', good.replace(record.END, record.PENDING + '\n' + record.END),
                    good.replace('- Rime', 'unexpected content\n- Rime'), good.replace('rime.tar.zst', 'other'),
                    good.replace('\uFF08myarch\uFF09', '\uFF08y7000p\uFF09'), good.replace('\u5F52\u6863\u8BBE\u5907\uFF1Amyarch', '\u5F52\u6863\u8BBE\u5907\uFF1Ay7000p'),
                    good.replace('## \u672C\u673A\u5F85\u5904\u7406', '## \u5916\u6765\u8BB0\u5F55'), old.replace('\u5FEB\u7167 ID', '\u5176\u4ED6\u5185\u5BB9'),
                    old.replace('## \u672C\u5730\u4E0E\u4E91\u7AEF', '\u6211\u7684\u7B14\u8BB0\n## \u672C\u5730\u4E0E\u4E91\u7AEF'), old.replace('## restic \u5386\u53F2\u8BB0\u5F55', '## \u5176\u4ED6')):
            self.report.write_text(bad)
            self.cli('record.py', fail=True)
            self.cli('record.py', '--history-only', fail=True)
            self.assertEqual(self.report.read_text(), bad)

    def test_retired_options(self):
        self.assertNotIn('restic', self.cli('record.py', '--help'))
        self.cli('record.py', '--legacy-restic', fail=True)
        for flag in ('--repo', '--password-file', '--cloud-restic-dir', '--snapshot-complete',
                     '--cloud-resources-dir', '--cloud-notes-dir'):
            self.cli('record.py', flag, 'fixture', fail=True)
        self.cli('record.py', '--cloud', fail=True)
        self.assertFalse(self.state.exists())


if __name__ == '__main__':
    unittest.main()
