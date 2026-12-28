"""Synthetic native batches and local evidence only; no personal source, keys or network."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import _app_record
import _device as device
import app_retention as retention
import apps
from test_rime import installation
import record


class Retention(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = self.root / 'state'
        self.source = self.root / 'source'
        installation(self.root, self.source)
        self.source.mkdir()
        self.parent = self.state / 'apps'
        self.enterContext(patch.dict(os.environ, {
            'HOME': str(self.root), 'TMPDIR': str(self.root), 'PATH': os.defpath,
            'RCLONE_CONFIG': os.devnull, 'RCLONE_CONFIG_ALIST_TYPE': 'alias',
            'RCLONE_CONFIG_ALIST_REMOTE': str(self.root / 'alias'),
            'RCLONE_CONFIG_ALIST_URL': 'http://127.0.0.1:1/dav',
        }, clear=True))
        self.enterContext(patch.multiple(device, DEVICE='myarch', HOST='myarch', SOURCE=self.source,
                                         STATE_ROOT=self.state))
        self.enterContext(patch.object(device, 'state_dir', return_value=self.state))
        self.enterContext(patch.object(_app_record, 'write_root'))
        self.enterContext(patch('subprocess.Popen', side_effect=AssertionError('external command')))
        self.enterContext(patch('socket.socket', side_effect=AssertionError('network')))
        self.history = device.history(self.state)
        self.target = device.target_id('alist:/baidu/backup/apps/myarch', device.openlist())
        with device.locked(self.state, 'operation.lock'):
            self.parent.mkdir(mode=0o700)
        self.serial = 0
        mask = os.umask(0o077)
        self.addCleanup(os.umask, mask)

    def batch(self, day, *choices, legacy=False):
        self.serial += 1
        created = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
        name = f'myarch-{created:%Y%m%dT%H%M%SZ}-{self.serial:016x}'
        run = self.parent / name
        run.mkdir(mode=0o700)
        payload = {}
        for app in choices:
            filename = apps.PAYLOAD[app]
            content = f'fixture-{self.serial}'.encode()
            if filename in apps.TREES:
                content = apps.pack({apps.TREES[filename] + '/fixture': content})
            payload[filename] = content
        if 'magpie' in choices and not legacy:
            payload[apps.PASSWORD] = b'synthetic ciphertext'
        for filename, data in payload.items():
            apps._write(run / filename, data)
        manifest = dict(version=2 if apps.PASSWORD in payload else 1, device='myarch', run=name,
                        created_at=created.isoformat(), files=apps.hashes(payload))
        apps._write(run / apps.MANIFEST, json.dumps(manifest).encode())
        _app_record.record_run(run, apps.verify(run))
        return name

    def cloud(self, name, *stages, target=None):
        run = self.parent / name
        for stage in stages:
            _app_record.record_run(run, apps.verify(run), stage, target or self.target)

    def three(self):
        return [self.batch(f'2023-01-0{day}', 'rime') for day in (1, 2, 3)]

    def snapshot(self):
        return {p: (p.stat().st_ctime_ns, p.read_bytes() if p.is_file() else None)
                for p in self.root.rglob('*')}

    def cli(self, *args):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            retention.main(args)
        return out.getvalue()

    def options(self, name):
        token = retention.preview()['runs'][name]['preview_id']
        return ['--scope', 'local', '--apply', name, '--preview-id', token,
                '--confirm-independent-recovery', '--confirm-local-only']

    def test_offline_no_writes_even_without_locks(self):
        first, _, _ = self.three()
        (self.state / 'history.lock').unlink()
        (self.state / 'operation.lock').unlink()
        before = self.snapshot()
        plan = json.loads(self.cli())
        self.assertTrue(plan['offline'])
        self.assertEqual(plan['scope'], 'local')
        self.assertEqual(plan['runs'][first]['status'], 'eligible')
        self.assertNotIn('preview_id', self.cli('--scope', 'cloud'))
        with self.assertRaises(FileNotFoundError):
            self.cli(*self.options(first))
        self.assertEqual(before, self.snapshot())

    def test_union_and_pair(self):
        old = self.batch('2023-01-01', 'magpie', 'rime', 'scriptcat', legacy=True)
        mixed = self.batch('2023-02-01', 'magpie', 'keepass', 'rime')
        pair = self.batch('2023-03-01', 'magpie', 'rime', 'scriptcat')
        latest = self.batch('2023-04-01', 'magpie', 'rime', 'scriptcat')
        os.utime(self.parent / old, None)
        rows = retention.preview()['runs']
        self.assertIn('protected', rows[old]['status'])
        self.assertNotIn('preview_id', rows[old])
        self.assertEqual(rows[mixed]['status'], 'keep')
        self.assertEqual(rows[mixed]['reasons'], ['keepass:latest-10', 'keepass:monthly-2023-02'])
        for name in (pair, latest):
            self.assertEqual(rows[name]['apps'], ['magpie', 'rime', 'scriptcat'])
            self.assertEqual(len(rows[name]['reasons']), 3)
        with self.assertRaises(ValueError):
            retention.remove_local(mixed, '0' * 64)
        with self.assertRaises(ValueError):
            retention.remove_local(old, '0' * 64)
        self.assertTrue((self.parent / mixed / apps.PASSWORD).is_file())

    def test_keepass_last_ten_and_six_distinct_utc_months(self):
        months = [self.batch(f'2022-{month:02d}-01', 'keepass') for month in range(1, 7)]
        representative = self.batch('2022-06-30T23:59:59', 'keepass')
        recent = [self.batch(f'2023-01-{day:02d}', 'keepass') for day in range(1, 13)]
        rows = retention.preview()['runs']
        self.assertEqual({name for name, row in rows.items() if row['status'] == 'keep'},
                         set(months[1:5] + [representative] + recent[-10:]))
        self.assertEqual(rows[representative]['reasons'], ['keepass:monthly-2022-06'])

    def test_tied_cutoff_keeps_all(self):
        older = [self.batch('2023-01-01', 'scriptcat') for _ in range(3)]
        self.batch('2023-01-02', 'scriptcat')
        rows = retention.preview()['runs']
        self.assertTrue(all(rows[name]['status'] == 'keep' for name in older))

    def test_target_specific_cloud_history_and_reset(self):
        names = self.three()
        for name in names:
            self.cloud(name, 'upload_requested', 'readback_verified')
        first, second, last = names
        self.assertTrue(retention.preview()['runs'][first]['status'].startswith('protected'))
        plan = retention.preview('cloud')
        self.assertEqual(plan['target'], self.target)
        self.assertIn('outside policy', plan['runs'][first]['status'])
        self.cloud(last, 'upload_requested')
        rows = retention.preview('cloud')['runs']
        self.assertEqual(rows[first]['status'], 'keep')
        self.assertFalse(rows[last]['recorded_readback'])
        self.cloud(last, 'readback_verified', target='a' * 64)
        self.cloud(second, 'readback_failed')
        rows = retention.preview('cloud')['runs']
        self.assertFalse(rows[last]['recorded_readback'])
        self.assertFalse(rows[second]['recorded_readback'])
        os.environ['RCLONE_CONFIG_ALIST_URL'] = 'http://127.0.0.1:2/dav'
        self.assertFalse(any(row['recorded_readback'] for row in retention.preview('cloud')['runs'].values()))

    def test_layout_targets_are_not_interchangeable(self):
        _app_record.write_root.side_effect = record.write_root
        old = self.batch('2023-01-01', 'rime')
        tree = device.SOURCE / 'apps/rime/archlinux'
        tree.mkdir(parents=True)
        (tree / 'fixture').write_bytes(b'snapshot')
        new = apps.create(['rime']).name
        shared = device.target_id('alist:/baidu/backup/apps/rime')
        current = device.target_id('alist:/baidu/backup/apps/rime/myarch')
        for name, wrong in ((old, current), (new, shared), (new, self.target)):
            self.cloud(name, 'upload_requested', 'readback_verified', target=wrong)
        rows = retention.preview('cloud')['runs']
        self.assertFalse(any(row['recorded_readback'] for row in rows.values()))
        self.assertNotIn('| 通过 |', (device.SOURCE / 'backup-record.md').read_text())
        self.cloud(old, 'upload_requested', 'readback_verified')
        self.cloud(new, 'upload_requested', 'readback_verified', target=current)
        rows = retention.preview('cloud')['runs']
        self.assertTrue(all(row['recorded_readback'] for row in rows.values()))
        self.assertEqual(rows[old]['target'], self.target)
        self.assertEqual(rows[new]['target'], current)
        self.assertIn('| 已完成 | 通过 |', (device.SOURCE / 'backup-record.md').read_text())

    def test_joint_windows_and_protected_branches(self):
        paths = []
        for host in device.DEVICES:
            # Produce private synthetic previews with disjoint devices and months.
            rows = {}

            def add(day, app, verified=True):
                stamp = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
                name = f'{host}-{stamp:%Y%m%dT%H%M%SZ}-{len(rows):016x}'
                files = sorted(apps.PAIR) if app == 'magpie' else [apps.PAYLOAD[app]]
                version = 4 if app == 'rime' else 5
                root, directory = apps.cloud_path(host, name, files, version)
                rows[name] = dict(created_at=stamp.isoformat(), apps=[app], files=files, manifest_version=version,
                                  manifest_sha256='a' * 64, remote=f'{root}/{directory}', target=device.target_id(root),
                                  recorded_readback=verified, cloud_activity=True)
                return name

            for day in range(1, 4):
                add(f'2023-01-0{day}', 'rime')
            for app in ('magpie', 'scriptcat'):
                if host == 'myarch':
                    add('2023-01-01', app)
                else:
                    add('2023-01-02', app)
                    add('2023-01-03', app)
                    add('2023-01-04', app, False)
            if host == 'myarch':
                for month in range(1, 8):
                    add(f'2022-0{month}-01', 'keepass')
            else:
                for day in range(1, 13):
                    add(f'2023-01-{day:02d}', 'keepass')
            plan = dict(device=host, offline=True, scope='cloud', runs=rows)
            plan['summary_sha256'] = device.scope(json.dumps(plan, sort_keys=True))
            paths.append(self.root / (host + '.json'))
            apps._write(paths[-1], json.dumps(plan).encode())
        with patch.object(retention, 'roots', side_effect=AssertionError):
            result = json.loads(self.cli('--joint', *map(str, paths)))['runs']
        kept = [row for row in result.values() if row['status'] == 'keep']
        for app, count in [('magpie', 2), ('scriptcat', 2), ('keepass', 15), ('rime', 4)]:
            self.assertEqual(sum(app in row['apps'] for row in kept), count)
        for row in result.values():
            self.assertNotIn('preview_id', row)
            if row['status'] != 'keep':
                self.assertIn('protected', row['status'])
            if not row['recorded_readback'] or (row['device'] == 'myarch' and row['apps'][0] in ('magpie', 'scriptcat')):
                self.assertIn('protected', row['status'])
        with self.assertRaises(ValueError):
            retention.joint(paths[:1] * 2)
        with self.assertRaises(SystemExit):
            self.cli('--joint', *map(str, paths), '--apply', 'anything')
        paths[0].write_text(paths[0].read_text().replace('myarch', 'y7000p'))
        with self.assertRaises(ValueError):
            retention.joint(paths)

    def test_any_cloud_attempt_protects_local_original(self):
        first, _, _ = self.three()
        args = self.options(first)
        self.cloud(first, 'upload_failed', target='b' * 64)
        with self.assertRaises(ValueError):
            self.cli(*args)
        self.assertNotIn('preview_id', retention.preview()['runs'][first])
        self.assertTrue((self.parent / first).exists())

    def test_reject_missing_or_conflicting_creation_evidence(self):
        first, _, _ = self.three()
        self.cloud(first, 'upload_requested', 'readback_verified')
        lines = self.history.read_bytes().splitlines(keepends=True)
        for replacement in (b'', lines[0] * 2, b'{}\n', b'not-json\n'):
            self.history.write_bytes(replacement + b''.join(lines[1:]))
            with self.assertRaises((KeyError, ValueError)):
                retention.preview('cloud')
        for key, value in [('device', 'y7000p'), ('source', '0' * 64), ('files', []),
                           ('manifest_sha256', '0' * 64), ('target', self.target)]:
            entry = json.loads(lines[0])
            entry[key] = value
            self.history.write_bytes(json.dumps(entry).encode() + b'\n' + b''.join(lines[1:]))
            with self.assertRaises(ValueError):
                retention.preview()

    def test_reject_unknown_links_and_broken_pair(self):
        name = self.batch('2023-01-01', 'magpie')
        run = self.parent / name
        extra = run / 'unexpected'
        extra.touch()
        with self.assertRaises(ValueError):
            retention.preview()
        extra.unlink()
        unknown = self.parent / 'unrecorded'
        unknown.mkdir()
        with self.assertRaises(ValueError):
            retention.preview()
        unknown.rmdir()
        password = run / apps.PASSWORD
        password.rename(self.root / 'outside')
        with self.assertRaises(ValueError):
            retention.preview()
        password.symlink_to(self.root / 'outside')
        with self.assertRaises(ValueError):
            retention.preview()
        password.unlink()
        password.hardlink_to(self.root / 'outside')
        with self.assertRaises(ValueError):
            retention.preview()

    def test_source_device_and_lock_guards(self):
        first, _, _ = self.three()
        args = self.options(first)
        with patch.object(device, 'SOURCE', self.parent):
            with self.assertRaises(ValueError):
                self.cli(*args)
        with patch.dict(os.environ, BACKUP_DEVICE='y7000p'):
            with self.assertRaises(SystemExit):
                self.cli(*args)
        with device.locked(self.state, 'operation.lock'):
            with self.assertRaises(BlockingIOError):
                self.cli(*args)
        self.assertTrue((self.parent / first).is_dir())

    def test_apply_gates_and_stale_plan(self):
        first, second, _ = self.three()
        args = self.options(first)
        before = self.snapshot()
        for bad in (args[2:], args[:-1], args[:-2] + args[-1:], args[:4] + args[6:],
                    ['--scope', 'cloud'] + args[2:], args + ['--apply', second],
                    args + ['--scope', 'local'], args + ['--preview-id', 'other']):
            with self.assertRaises(SystemExit):
                self.cli(*bad)
        self.assertEqual(before, self.snapshot())
        self.batch('2023-01-04', 'rime')
        with self.assertRaises(ValueError):
            self.cli(*args)
        with self.assertRaises(ValueError):
            self.cli(*args[:3], second, *args[4:])
        with self.assertRaises(KeyError):
            self.cli(*args[:3], '../' + first, *args[4:])
        self.assertTrue((self.parent / first).is_dir())

    def test_change_during_isolated_restore_stops_before_removal(self):
        first, second, last = self.three()
        args = self.options(first)
        recover = apps._recover

        def change(run, manifest, dest=None):
            result = recover(run, manifest, dest)
            if dest and run.name == second:
                (self.parent / last / apps.PAYLOAD['rime']).write_bytes(b'changed')
            return result

        with patch.object(apps, '_recover', side_effect=change):
            with self.assertRaises(ValueError):
                self.cli(*args)
        self.assertTrue((self.parent / first).is_dir())
        self.assertFalse((self.state / '.app-retiring').exists())

    def test_reject_history_link_or_changed_evidence(self):
        first, _, last = self.three()
        self.cloud(last, 'upload_requested', 'readback_verified')
        args = self.options(first)
        self.cloud(last, 'readback_verified')  # Same status but different evidence.
        with self.assertRaises(ValueError):
            self.cli(*args)
        linked = self.root / 'history-copy'
        linked.hardlink_to(self.history)
        with self.assertRaises(ValueError):
            retention.preview()
        self.assertTrue((self.parent / first).is_dir())

    def test_interrupt_after_detach_blocks_retry(self):
        first, second, last = self.three()
        args = self.options(first)
        publish = apps._publish

        def interrupt(source, destination):
            publish(source, destination)
            raise OSError('interrupted')

        with patch.object(apps, '_publish', side_effect=interrupt):
            with self.assertRaises(OSError):
                self.cli(*args)
        apps.verify(self.state / '.app-retiring' / first)
        self.assertEqual(set(self.parent.iterdir()), {self.parent / second, self.parent / last})
        with self.assertRaises(ValueError):
            self.cli(*args)

    def test_one_named_local_removal_and_replay(self):
        first = self.batch('2022-01-01', 'rime')
        others = [self.batch(f'2023-01-0{day}', 'rime') for day in range(1, 4)]
        args = self.options(first)
        history = self.history.read_bytes()
        with patch.object(apps, '_recover', wraps=apps._recover) as recovery:
            self.cli(*args)
        restored = [call.args[0].name for call in recovery.call_args_list if len(call.args) == 3]
        self.assertCountEqual(restored, others[-2:])
        self.assertEqual(set(self.parent.iterdir()), {self.parent / n for n in others})
        self.assertEqual(set(retention.preview()['runs']), set(others))
        self.assertFalse((self.state / '.app-retiring').exists())
        self.assertTrue(self.history.read_bytes().startswith(history))
        self.assertEqual(json.loads(self.history.read_bytes().splitlines()[-1])['stage'], 'apps_local_deleted')
        with self.assertRaises(KeyError):
            self.cli(*args)


if __name__ == '__main__':
    unittest.main()
