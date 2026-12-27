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
import record

HERE = Path(__file__).resolve().parent


class Flow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / 'source'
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
        for path in ('apps/rime/here/dict.txt', 'extensions/ScriptCat/s.user.js',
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
        with patch.object(_device, 'SOURCE', self.source), patch.object(_device, 'STATE_ROOT', self.root / 'state'), \
                patch.object(_device, 'state_dir', return_value=self.root / 'state'), patch.object(record, 'describe', return_value='pending\n'):
            run = apps.create(['rime'])
            state = self.root / 'state'
            record.write_root(self.source, state, {}, body=(f'# 备份记录\n\n- 检查时间：test\n- 本机：{_device.local_device()}（test）\n'
                                                          '## 核心配置与敏感数据（restic）\n- 快照 ID：test\n## 本地与云端\n'))
            self.assertIn(run.name, self.report.read_text())
            record.write_root(self.source, state, {}, result=dict(device=_device.local_device(), checked_at=_device.now(), changes=None))
            new = apps.create(['scriptcat'])
            summary = self.report.read_text()
            for token in ('快照 ID：test', record.APP, record.PENDING, record.MARK, new.name):
                self.assertEqual(summary.count(token), 1)
            self.assertNotIn(run.name, summary)
            self.assertTrue(run.is_dir())

    @unittest.skipUnless(shutil.which('rclone', path=os.defpath), 'requires rclone alias backend')
    def test_transfer(self):
        def export(path, limit):
            apps._write(path, b'fresh')
            return hashlib.sha256(b'fresh').hexdigest(), b'encrypted envelope'

        with patch.object(_magpie_backup, 'export_magpie', export):
            run = apps.create(['rime', 'scriptcat', 'magpie'])
        self.cli('app_cloud.py', 'upload', run)
        self.cli('app_cloud.py', 'upload', run, '--apply', fail=True)
        self.assertFalse((self.root / 'alias').exists())
        self.cli('app_cloud.py', 'upload', run, '--apply', '--allow-plaintext')
        remote = self.root / 'alias/baidu/backup/apps' / _device.local_device() / run.name
        self.assertEqual({p.name for p in remote.iterdir()}, {'manifest.json', 'rime.tar.zst', 'scriptcat.tar.zst',
                                                               'magpie.magpie-backup', 'magpie.password.age'})
        self.assertIn('未验证云端', self.report.read_text())
        self.cli('app_cloud.py', 'readback', run, '--apply')
        self.assertIn('回读与隔离文件恢复校验通过', self.report.read_text())
        (remote / 'magpie.password.age').write_bytes(b'broken')
        self.cli('app_cloud.py', 'readback', run, '--apply', fail=True)
        self.assertIn('回读或文件恢复校验失败', self.report.read_text())
        self.assertNotIn('回读与隔离文件恢复校验通过', self.report.read_text())
        (run / 'manifest.json').write_text(json.dumps(json.loads((run / 'manifest.json').read_text())))
        self.cli('app_cloud.py', 'upload', run, '--apply', '--allow-plaintext', fail=True)


if __name__ == '__main__':
    unittest.main()
