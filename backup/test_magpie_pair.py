"""No actual remote, application data, identity, or pin files."""

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _device
import _magpie_backup
import magpie_pair as pair


class Pair(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(root)
        self.enterContext(patch.object(pair, 'PINS', self.root / 'config/pins.json'))
        self.enterContext(patch.object(_device, 'state_dir', return_value=self.root / 'state'))
        self.enterContext(patch.object(_device, 'local_device', return_value='myarch'))
        self.pins = {'myarch': 'age1pq1' + 'a' * 1952, 'y7000p': 'age1pq1' + 'b' * 1952}
        self.enterContext(patch.object(pair, 'public', side_effect=self.pins.get))

    def test_pin(self):
        pair.pin(self.pins)
        pair.pin(self.pins)
        self.assertEqual(pair.PINS.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            pair.pin(dict(self.pins, y7000p='age1' + 'c' * 58))
        with self.assertRaises(ValueError):
            pair.pin(dict(self.pins, y7000p=self.pins['myarch']))
        pair.check_pins(self.pins)
        pair.PINS.chmod(0o644)
        with self.assertRaises(ValueError):
            pair.check_pins(self.pins)

    def test_preview_and_confirm(self):
        with patch.object(pair, 'pins_for', side_effect=AssertionError), patch('os.umask'):
            with patch('sys.argv', ['pair', 'sync', '--to', 'y7000p']), patch('sys.stdout', io.StringIO()):
                pair.main()
            with (patch('sys.argv', ['pair', 'sync', '--to', 'y7000p', '--apply']),
                  patch('sys.stderr', io.StringIO()), self.assertRaises(SystemExit) as rejected):
                pair.main()
            self.assertNotEqual(rejected.exception.code, 0)

    def test_roundtrip(self):
        pair.pin(self.pins)
        data = b'encrypted-test-data\0\xff'
        lines, received = [], []

        def export(path, line):
            path.write_bytes(data)
            lines.append(line)

        def restore(path, line):
            self.assertTrue(line == lines[-1])
            self.assertEqual(path.read_bytes(), data)
            received.append(True)

        def channel(args, frame=b''):
            if args[0] != 'hc':
                self.assertIn(args[1], ('ls', 'library'))
                return b''
            self.assertIn('-i', args)
            if 'receive-and-replace' in args:
                self.assertIn('--confirm-replace', args)
                self.assertTrue(all(lines[-1].strip() not in os.fsencode(a) for a in args))
                with self.assertRaises(ValueError):
                    pair.receive(io.BytesIO(frame[:-1]))
                pair.receive(io.BytesIO(frame))
            return b'OK'

        with (patch.object(_magpie_backup, 'native_export', export),
              patch.object(_magpie_backup, 'native_restore', restore), patch.object(pair, 'capture', channel)):
            pair.send('y7000p', self.pins)
            pair.send('y7000p', self.pins)
        self.assertEqual(len(received), 2)
        self.assertTrue(lines[0] != lines[1])
        self.assertEqual({p.name for p in (self.root / 'state').iterdir()}, {'operation.lock'})
        self.assertFalse(any(line.strip() in p.read_bytes() for p in self.root.rglob('*') if p.is_file() for line in lines))


if __name__ == '__main__':
    unittest.main()
