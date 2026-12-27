"""Native Magpie pipes and the two-device age envelope. No rolling export lookup."""

import hashlib
import json
import os
import re
import secrets
import stat
import subprocess as sp
from pathlib import Path

import _device
from _app_pack import read, require, safe


MAGPIE = '/usr/bin/magpie'
AGE = '/usr/bin/age'
IDENTITY = '.envs/fnox-age.key'
PINS = '.config/toolbox/magpie-recipients.json'


def _private(path):
    require(path.is_absolute())
    info = safe(path).lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
            and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size > 0)
    return path


def _run(argv, data=b''):
    native = argv[0] == MAGPIE
    env = dict(PATH='/usr/bin', HOME=str(Path.home()), LANG='C.UTF-8')
    if native:
        for key in ('XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS'):
            if key in os.environ:
                env[key] = os.environ[key]
    try:
        result = sp.run(argv, cwd='/', env=env, input=data, stderr=sp.DEVNULL,
                        stdout=sp.DEVNULL if native else sp.PIPE, timeout=300 if native else 30,
                        start_new_session=True, umask=0o077)
    except (OSError, sp.SubprocessError):
        raise ValueError('Magpie or age command failed') from None
    require(result.returncode == 0)
    return result.stdout


def _native(action, path, line):
    require(isinstance(line, bytes) and re.fullmatch(rb'[^\x00\r\n]+\n', line))
    _run([MAGPIE, action, path], line * 2 if action == 'backup' else line)


def native_export(path: Path, line: bytes):
    """Send one caller-supplied LF-terminated passphrase twice, without consulting pins."""
    path = safe(path)
    require(not os.path.lexists(path))
    _native('backup', path, line)
    _private(path)


def native_restore(path: Path, line: bytes):
    """Import an explicitly selected private file with one passphrase line."""
    _native('restore', _private(path.absolute()), line)


def _recipients(identity):
    def unique(pairs):
        require(len(pairs) == len(dict(pairs)))
        return dict(pairs)

    config = _private(Path.home() / PINS)
    pins = json.loads(read(config, 8192), object_pairs_hook=unique)
    require(isinstance(pins, dict) and pins.keys() == {'myarch', 'y7000p'})
    for value in pins.values():
        # Native X25519 or age 1.4 hybrid only. age validates the Bech32 checksum.
        require(isinstance(value, str) and re.fullmatch(r'age1(?:[a-z0-9]{58}|pq1[a-z0-9]{1952})', value))
    require(pins['myarch'] != pins['y7000p'])
    local = _run(['/usr/bin/age-keygen', '-y', identity])
    require(local == pins[_device.local_device()].encode() + b'\n')
    return pins['myarch'], pins['y7000p']


def _header(run_name, digest):
    return f'toolbox-magpie-v1\n{run_name}\n{digest}\n'.encode()


def decrypt_line(envelope, run_name, digest):
    """Recovery uses only the local identity, including when the source is the peer."""
    identity = _private(Path.home() / IDENTITY)
    body = _run([AGE, '-d', '-i', identity], envelope)
    header = _header(run_name, digest)
    require(body.startswith(header))
    line = body[len(header):]
    require(re.fullmatch(rb'[A-Za-z0-9_-]{43}\n', line))
    return line


def export_magpie(output, limit):
    """Return the fresh file's digest and its locally tested encrypted envelope."""
    first, second = _recipients(_private(Path.home() / IDENTITY))
    encrypt = [AGE, '-e', '-r', first, '-r', second]
    # Reject an invalid peer checksum or unsupported combination before export.
    _run(encrypt, b'')
    line = secrets.token_urlsafe(32).encode('ascii') + b'\n'
    native_export(output, line)
    digest = hashlib.sha256(read(output, limit)).hexdigest()
    run_name = output.parent.name
    envelope = _run(encrypt, _header(run_name, digest) + line)
    require(secrets.compare_digest(decrypt_line(envelope, run_name, digest), line))
    return digest, envelope
