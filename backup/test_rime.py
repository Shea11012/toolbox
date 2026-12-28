"""Offline Rime fixtures; use only temporary homes and a local rclone alias."""

import fcntl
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

import _device as device
import apps
import rime_pull


def installation(home, source, host='myarch'):
    path = home / '.local/share/fcitx5/rime/installation.yaml'
    path.parent.mkdir(parents=True, exist_ok=True)
    ident = 'archlinux' if host == 'myarch' else '"y7000p"'
    path.write_text(f'distribution_name: Rime\ninstallation_id: {ident}\nsync_dir: "{source}/apps/rime/"\n')
    return path


class Rime(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / 'source'
        self.sync = self.source / 'apps/rime'
        self.sync.mkdir(parents=True)
        self.config = installation(self.root, self.source)
        self.remote = self.root / 'alias/baidu/backup/apps/rime'
        self.dest = self.root / 'recovery'
        self.env = dict(HOME=str(self.root), TMPDIR=str(self.root), PATH=os.defpath, PYTHONPATH=str(self.root),
                        BACKUP_SOURCE_ROOT=str(self.source), BACKUP_STATE_DIR=str(self.root / 'state'),
                        RCLONE_CONFIG=os.devnull, RCLONE_CONFIG_ALIST_TYPE='alias',
                        RCLONE_CONFIG_ALIST_URL='http://127.0.0.1:1/dav',
                        RCLONE_CONFIG_ALIST_REMOTE=str(self.root / 'alias'), FIXTURE_HOST='myarch')
        (self.root / 'sitecustomize.py').write_text(
            "import os, socket\nsocket.gethostname = lambda: os.environ['FIXTURE_HOST']\n")
        self.enterContext(patch.dict(os.environ, self.env, clear=True))
        self.enterContext(patch.multiple(device, DEVICE='myarch', SOURCE=self.source))

    def test_strict_config_and_preview(self):
        before = set(self.root.rglob('*'))
        with patch('subprocess.Popen', side_effect=AssertionError), patch.object(device, 'locked', side_effect=AssertionError):
            rime_pull.main([])
            rime_pull.main(['--restore', str(self.dest)])
        self.assertEqual(before, set(self.root.rglob('*')))
        valid = self.config.read_text()
        for bad in ('', valid.split('sync_dir')[0], valid + 'installation_id: archlinux\n',
                    valid + 'sync_dir: /other\n', valid.replace('archlinux', '../y7000p'),
                    valid.replace('archlinux', 'y7000p'), valid.replace('archlinux', 'myarch'),
                    valid.replace('rime/', 'rime/../rime/'), valid.replace('rime/', 'other/'),
                    valid.replace('installation_id', '  installation_id')):
            self.config.write_text(bad)
            with self.assertRaises(ValueError):
                apps.rime_sync()
        self.config.unlink()
        with self.assertRaises(FileNotFoundError):
            apps.rime_sync()
        self.config.symlink_to(self.root / 'outside')
        with self.assertRaises(ValueError):
            apps.rime_sync()

    def snapshot(self, host, day, content, **changes):
        version = f'2025010{day}T000000Z-0123456789abcdef'
        folder = self.remote / host / version
        folder.mkdir(parents=True)
        ident = apps.RIME_IDS[host]
        raw = apps.pack({f'apps/rime/{ident}/dict.txt': content})
        obj = dict(version=4, device=host, installation_id=ident, run=f'{host}-{version}',
                   created_at=f'2025-01-0{day}T00:00:00+00:00', size_bytes=len(raw),
                   files={'rime.tar.zst': hashlib.sha256(raw).hexdigest()})
        obj.update(changes)
        (folder / apps.MANIFEST).write_text(json.dumps(obj))
        (folder / 'rime.tar.zst').write_bytes(raw)
        return folder

    @unittest.skipUnless(shutil.which('rclone', path=os.defpath), 'requires rclone alias backend')
    def test_continuous_updates(self):
        own = self.sync / 'archlinux'
        own.mkdir()
        (own / 'dict.txt').write_bytes(b'local')
        peer = self.sync / 'y7000p'
        receipt = self.root / 'state/rime-pull.json'
        self.snapshot('y7000p', 1, b'one')
        self.cli('--trust-cloud')
        self.snapshot('y7000p', 2, b'two')
        self.cli('--trust-cloud')
        self.assertEqual((peer / 'dict.txt').read_bytes(), b'two')
        newest = self.snapshot('y7000p', 3, b'three')
        self.cli('--trust-cloud')
        self.assertIn('Already present', self.cli('--trust-cloud'))
        self.assertEqual((peer / 'dict.txt').read_bytes(), b'three')
        self.assertEqual(receipt.stat().st_mode & 0o777, 0o600)
        saved = receipt.read_bytes()
        self.assertEqual({p.read_bytes() for p in receipt.parent.glob('rime-*/y7000p/dict.txt')},
                         {b'one', b'two'})
        # A corrupt latest version leaves only earlier valid snapshots.
        (newest / 'rime.tar.zst').write_bytes(b'truncated')
        self.assertIn('rollback', self.cli('--trust-cloud', fail=True))
        self.assertEqual((peer / 'dict.txt').read_bytes(), b'three')
        self.snapshot('y7000p', 4, b'four')
        with patch.dict(self.env, RCLONE_CONFIG_ALIST_URL='http://127.0.0.1:2/dav'):
            self.assertIn('Conflict', self.cli('--trust-cloud', fail=True))
        (peer / 'dict.txt').write_bytes(b'edited')
        self.assertIn('Conflict', self.cli('--trust-cloud', fail=True))
        self.assertEqual((peer / 'dict.txt').read_bytes(), b'edited')
        self.assertEqual(receipt.read_bytes(), saved)
        self.assertEqual((own / 'dict.txt').read_bytes(), b'local')

    @unittest.skipUnless(shutil.which('rclone', path=os.defpath), 'requires rclone alias backend')
    def test_never_adopt_identical_directory(self):
        self.snapshot('y7000p', 1, b'same')
        peer = self.sync / 'y7000p'
        peer.mkdir()
        (peer / 'dict.txt').write_bytes(b'same')
        self.assertIn('Conflict', self.cli('--trust-cloud', fail=True))
        self.assertFalse((self.root / 'state/rime-pull.json').exists())
        self.snapshot('y7000p', 2, b'new')
        self.cli('--trust-cloud', fail=True)
        self.assertEqual((peer / 'dict.txt').read_bytes(), b'same')

    def simulate(self):
        # Exercise the real pull, lock and tempdir lifetime, replacing only rclone.
        state = self.root / 'state'
        self.enterContext(patch.object(device, 'state_dir', return_value=state))

        def fetch(url, output, limit, *args):
            with (state / 'operation.lock').open() as lock, self.assertRaises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            path = self.remote / args[-1].removeprefix(apps.RIME_REMOTE + '/')
            if args[0] == 'cat':
                output.write_bytes(path.read_bytes())
            else:
                rows = [dict(Name=p.name, Path=p.name, Size=p.stat().st_size, IsDir=p.is_dir())
                        for p in path.iterdir()]
                output.write_text(json.dumps(rows))

        self.enterContext(patch.object(rime_pull, 'fetch', fetch))
        self.snapshot('y7000p', 1, b'old')
        self.pull()
        return self.sync / 'y7000p', state / 'rime-pull.json'

    def pull(self):
        rime_pull.pull(['y7000p'], self.sync, False, 'fixture')

    def test_conflicts_and_same_second(self):
        peer, receipt = self.simulate()
        saved = receipt.read_bytes()
        first, = (self.remote / 'y7000p').iterdir()
        shutil.rmtree(first)
        changed = self.snapshot('y7000p', 1, b'changed')
        with self.assertRaisesRegex(SystemExit, 'Conflict'):
            self.pull()
        other = changed.with_name(changed.name[:-16] + 'f' * 16)
        changed.rename(other)
        manifest = other / apps.MANIFEST
        manifest.write_text(json.dumps(dict(json.loads(manifest.read_bytes()), run='y7000p-' + other.name)))
        with self.assertRaisesRegex(SystemExit, 'same-second'):
            self.pull()
        self.snapshot('y7000p', 2, b'new')
        receipt.chmod(0o644)
        with self.assertRaisesRegex(SystemExit, 'Conflict'):
            self.pull()
        receipt.chmod(0o600)
        receipt.write_bytes(saved[:20])
        with self.assertRaisesRegex(SystemExit, 'Conflict'):
            self.pull()
        receipt.write_bytes(saved)
        receipt.rename(self.root / 'saved')
        receipt.symlink_to(self.root / 'saved')
        with self.assertRaisesRegex(SystemExit, 'Conflict'):
            self.pull()
        receipt.unlink()
        (self.root / 'saved').rename(receipt)
        extra = peer / 'extra'
        extra.mkdir()
        with self.assertRaisesRegex(SystemExit, 'Conflict'):
            self.pull()
        extra.rmdir()
        extra.symlink_to(self.sync / 'archlinux')
        with self.assertRaisesRegex(SystemExit, 'Conflict'):
            self.pull()
        extra.unlink()
        peer.rename(self.root / 'original')
        shutil.copytree(self.root / 'original', peer)
        with self.assertRaisesRegex(SystemExit, 'Conflict'):
            self.pull()
        self.assertEqual((peer / 'dict.txt').read_bytes(), b'old')
        self.assertEqual(receipt.read_bytes(), saved)

    def test_failed_transfer_write_and_exchange(self):
        peer, receipt = self.simulate()
        saved = receipt.read_bytes()
        self.snapshot('y7000p', 2, b'new')
        self.snapshot('y7000p', 3, b'newest')
        fetch, write, publish = rime_pull.fetch, apps._write, apps._publish

        def broken_transfer(url, output, limit, *args):
            if output.name == rime_pull.ARCHIVE and '20250103' in args[-1]:
                output.write_bytes(b'partial')
                if timeout:
                    raise subprocess.TimeoutExpired('rclone', 1)
                return
            fetch(url, output, limit, *args)

        def short_write(path, data):
            write(path, data[:8] if path.name == 'receipt.json' else data)

        def no_exchange(src, dst, *, exchange=False):
            if exchange:
                raise OSError('exchange failed')
            publish(src, dst)

        def unchanged():
            self.assertEqual(receipt.read_bytes(), saved)
            self.assertEqual((peer / 'dict.txt').read_bytes(), b'old')

        for timeout in (True, False):
            with patch.object(rime_pull, 'fetch', broken_transfer), self.assertRaisesRegex(SystemExit, 'transfer'):
                self.pull()
            unchanged()
        with patch.object(apps, '_write', short_write), self.assertRaises(ValueError):
            self.pull()
        unchanged()
        with patch.object(apps, '_publish', no_exchange), self.assertRaises(OSError):
            self.pull()
        unchanged()
        with patch.object(os, 'replace', side_effect=OSError('full')), self.assertRaises(OSError):
            self.pull()
        unchanged()
        self.pull()
        self.assertEqual((peer / 'dict.txt').read_bytes(), b'newest')

    def test_edit_at_exchange_restored(self):
        peer, receipt = self.simulate()
        saved = receipt.read_bytes()
        self.snapshot('y7000p', 2, b'new')
        publish = apps._publish
        edited = False

        def race(src, dst, *, exchange=False):
            nonlocal edited
            if exchange and not edited:
                (peer / 'dict.txt').write_bytes(b'last-minute change')
                edited = True
            publish(src, dst, exchange=exchange)

        with patch.object(apps, '_publish', race), self.assertRaises(ValueError):
            self.pull()
        self.assertEqual((peer / 'dict.txt').read_bytes(), b'last-minute change')
        self.assertEqual(receipt.read_bytes(), saved)

    def test_rollback_failure_keeps_original_outside_scratch(self):
        peer, receipt = self.simulate()
        saved = receipt.read_bytes()
        self.snapshot('y7000p', 2, b'new')
        publish = apps._publish
        exchanges = 0

        def fail_rollback(src, dst, *, exchange=False):
            nonlocal exchanges
            if exchange:
                exchanges += 1
                if exchanges == 2:
                    raise OSError('failed rollback')
            publish(src, dst, exchange=exchange)

        with (patch.object(apps, '_publish', fail_rollback), patch.object(os, 'replace', side_effect=OSError),
              self.assertRaisesRegex(SystemExit, 'Rollback failed')):
            self.pull()
        self.assertEqual((peer / 'dict.txt').read_bytes(), b'new')
        previous, = receipt.parent.glob('rime-*/y7000p')
        self.assertEqual((previous / 'dict.txt').read_bytes(), b'old')
        self.assertEqual((previous.parent / receipt.name).read_bytes(), saved)
        self.assertEqual(receipt.read_bytes(), saved)
        with self.assertRaisesRegex(SystemExit, 'Conflict'):
            self.pull()

    def test_bad_manifest_stops_before_payload(self):
        remote = self.snapshot('y7000p', 1, b'word')
        manifest = remote / apps.MANIFEST
        obj = json.loads(manifest.read_bytes())
        entries = {p.name: dict(Size=p.stat().st_size, IsDir=False) for p in remote.iterdir()}
        for change in (dict(version=3), dict(size_bytes=1), dict(installation_id='archlinux'),
                       dict(run='other'), dict(device='myarch'), dict(created_at='2025-01-02T00:00:00+00:00')):
            raw = json.dumps(dict(obj, **change)).encode()
            entries[apps.MANIFEST]['Size'] = len(raw)
            with (tempfile.TemporaryDirectory(dir=self.root) as tmp,
                  patch.object(rime_pull, 'listing', return_value=entries),
                  patch.object(rime_pull, 'fetch', side_effect=lambda url, p, *args: p.write_bytes(raw)) as fetch,
                  self.assertRaises(ValueError)):
                rime_pull.candidate('fixture', 'y7000p', remote.name, Path(tmp))
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(fetch.call_args.args[1].name, apps.MANIFEST)

    def cli(self, *args, fail=False):
        result = subprocess.run([sys.executable, '-B', rime_pull.__file__, '--apply', *args],
                                env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode == 0, not fail, result.stderr)
        return result.stdout + result.stderr

    @unittest.skipUnless(shutil.which('rclone', path=os.defpath), 'requires rclone alias backend')
    def test_gather(self):
        own = self.sync / 'archlinux'
        own.mkdir()
        (own / 'dict.txt').write_bytes(b'local')
        peer = self.sync / 'y7000p'
        self.snapshot('myarch', 1, b'old')
        self.snapshot('myarch', 2, b'desktop')
        self.snapshot('y7000p', 1, b'old')
        self.snapshot('y7000p', 3, b'laptop')
        broken = self.snapshot('y7000p', 4, b'broken') / 'rime.tar.zst'
        broken.write_bytes(bytes(broken.stat().st_size))
        self.snapshot('y7000p', 5, b'wrong', installation_id='archlinux')
        self.snapshot('y7000p', 6, b'wrong', device='myarch')
        self.snapshot('y7000p', 7, b'wrong', size_bytes=2**32)
        self.snapshot('y7000p', 8, b'wrong', run='y7000p-invalid')
        self.snapshot('y7000p', 9, b'incomplete').joinpath(apps.MANIFEST).unlink()
        self.cli(fail=True)
        self.assertFalse(peer.exists())
        output = self.cli('--trust-cloud')
        self.assertIn('fallback 20250103', output)
        self.assertEqual(output.count('rejected or unreadable'), 6)
        self.assertEqual((peer / 'dict.txt').read_bytes(), b'laptop')
        self.assertIn('Already present', self.cli('--trust-cloud'))
        (peer / 'dict.txt').write_bytes(b'private')
        self.assertIn('Conflict', self.cli('--trust-cloud', fail=True))
        self.assertEqual((peer / 'dict.txt').read_bytes(), b'private')
        self.cli('--trust-cloud', '--restore', self.dest)
        self.assertEqual((self.dest / 'archlinux/dict.txt').read_bytes(), b'desktop')
        self.assertEqual((self.dest / 'y7000p/dict.txt').read_bytes(), b'laptop')
        self.cli('--trust-cloud', '--restore', self.dest, fail=True)
        self.cli('--trust-cloud', '--restore', own / 'new', fail=True)
        self.assertEqual((own / 'dict.txt').read_bytes(), b'local')
        self.assertFalse((self.source / 'backup-record.md').exists())

    @unittest.skipUnless(shutil.which('rclone', path=os.defpath), 'requires rclone alias backend')
    def test_laptop_and_incomplete_recovery(self):
        self.env['FIXTURE_HOST'] = 'y7000p'
        installation(self.root, self.source, 'y7000p')
        folder = self.snapshot('myarch', 1, b'desktop')
        with patch.dict(self.env, RCLONE_CONFIG_ALIST_URL=''):
            self.assertIn('endpoint', self.cli('--trust-cloud', fail=True))
        self.assertIn('y7000p', self.cli('--trust-cloud', '--restore', self.dest, fail=True))
        self.assertFalse(self.dest.exists())
        link = self.sync / 'archlinux'
        link.symlink_to(self.root)
        self.assertIn('Conflict', self.cli('--trust-cloud', fail=True))
        link.unlink()
        self.cli('--trust-cloud')
        self.assertEqual((link / 'dict.txt').read_bytes(), b'desktop')
        bad = apps.pack({'apps/rime/y7000p/other': b'wrong'})
        (folder / 'rime.tar.zst').write_bytes(bad)
        path = folder / apps.MANIFEST
        obj = json.loads(path.read_text())
        obj.update(size_bytes=len(bad), files={'rime.tar.zst': hashlib.sha256(bad).hexdigest()})
        path.write_text(json.dumps(obj))
        self.assertIn('no valid', self.cli('--trust-cloud', fail=True))
        self.assertFalse((self.sync / 'y7000p').exists())
