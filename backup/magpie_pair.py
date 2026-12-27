#!/usr/bin/env python3
"""Pin the two devices' public age recipients, or send one ephemeral native export via hc."""

import argparse
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess as sp
import sys
import tempfile
from pathlib import Path

import _device as device
from _app_pack import read, require, safe

HERE = Path(__file__).resolve().parent
MAX = 1024 ** 3
RECIPIENT = re.compile('age1(?:[a-z0-9]{58}|pq1[a-z0-9]{1952})')
PINS = Path.home() / '.config/toolbox/magpie-recipients.json'
# Also works before the peer has the new Toolbox checkout. Only public output,
# captured privately by the caller. No private identity crosses machines.
PROBE = '''set -eu
[ "$(uname -n)" = "$1" ] && [ "$(id -un)" = "$2" ] && [ "$HOME" = "$3" ] || exit 1
k="$HOME/.envs/fnox-age.key"
[ "$(realpath -e "$k")" = "$k" ] && [ -f "$k" ] && [ "$(stat -c '%a:%u:%h' "$k")" = "600:$(id -u):1" ] || exit 1
exec /usr/bin/age-keygen -y "$k"'''


def capture(args, data=b''):
    return sp.run(args, input=data, stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=610,
                  check=True, start_new_session=True).stdout.strip()


def hc(peer):
    require(peer in device.DEVICES and peer != device.local_device())
    return ['hc', 'exec', '--on', peer, '--timeout', '600', '-i', '--']


def public(host):
    command = ['/usr/bin/bash', '-c', PROBE, 'probe', host, Path.home().owner(), str(Path.home())]
    value = capture(([] if host == device.local_device() else hc(host)) + command).decode('ascii')
    require(RECIPIENT.fullmatch(value))
    return value


def pins_for(peer):
    local = device.local_device()
    require(peer in device.DEVICES and peer != local)
    pins = {local: public(local), peer: public(peer)}
    require(pins[local] != pins[peer])
    return pins


def pin(pins):
    local = device.local_device()
    require(set(pins) == set(device.DEVICES) and len(set(pins.values())) == 2)
    require(all(RECIPIENT.fullmatch(p) for p in pins.values()))
    require(pins[local] == public(local))
    path = safe(PINS)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(path.parent.stat().st_uid == os.getuid() and not path.parent.stat().st_mode & 0o022)
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=path.parent) as temp:
            temp.write(json.dumps(pins, sort_keys=True).encode() + b'\n')
            temp.flush()
            os.link(temp.name, path)
    check_pins(pins)


def check_pins(pins):
    s = safe(PINS).lstat()
    require(s.st_uid == os.getuid() and stat.S_IMODE(s.st_mode) == 0o600)
    require(json.loads(read(PINS, 8192)) == pins)


def remote(peer, action, data):
    args = ['/usr/bin/python3', '-B', str(HERE / 'magpie_pair.py'), action, '--to', peer, '--apply']
    if action == 'receive-and-replace':
        args.extend(['--confirm-replace', peer])
    result = capture(hc(peer) + args, data)
    require(result == b'OK')


def send(peer, pins):
    from _magpie_backup import native_export
    check_pins(pins)
    remote(peer, 'check-peer', json.dumps(pins).encode())
    state = safe(device.state_dir())
    with device.locked(state, 'operation.lock'), tempfile.TemporaryDirectory(dir=state) as tmp:
        line = secrets.token_urlsafe(32).encode() + b'\n'
        path = Path(tmp) / 'once.magpie-backup'
        native_export(path, line)
        blob = read(path, MAX)
        require(blob)
    # A non-PTY stdin pipe, never command arguments, environment, or a terminal log.
    remote(peer, 'receive-and-replace', line + hashlib.sha256(blob).digest() + blob)


def receive(stream):
    from _magpie_backup import native_restore
    line = stream.readline(45)
    require(re.fullmatch(rb'[A-Za-z0-9_-]{43}\n', line))
    digest = stream.read(32)
    blob = stream.read(MAX + 1)
    require(0 < len(blob) <= MAX and hashlib.sha256(blob).digest() == digest)
    state = safe(device.state_dir())
    with device.locked(state, 'operation.lock'), tempfile.TemporaryDirectory(dir=state) as tmp:
        path = Path(tmp) / 'once.magpie-backup'
        with path.open('xb') as out:
            out.write(blob)
        require(read(path, MAX) == blob)
        native_restore(path, line)
        capture(['/usr/bin/magpie', 'library', 'sync'])
        capture(['/usr/bin/magpie', 'ls'])


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('action', choices=('pin', 'pin-both', 'sync', 'pin-peer', 'check-peer', 'receive-and-replace'))
    parser.add_argument('--to', choices=device.DEVICES, required=True)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--confirm-replace', choices=device.DEVICES)
    args = parser.parse_args()
    if not args.apply:
        print('Offline preview:', args.action, device.local_device(), '->', args.to)
        return
    if args.action in ('pin-peer', 'check-peer', 'receive-and-replace'):
        require(device.local_device() == args.to and not sys.stdin.isatty())
        if args.action == 'receive-and-replace':
            require(args.confirm_replace == args.to)
            receive(sys.stdin.buffer)
        else:
            pins = json.loads(sys.stdin.buffer.read(8193))
            if args.action == 'pin-peer':
                pin(pins)
            else:
                check_pins(pins)
                require(pins[args.to] == public(args.to))
        print('OK')
        return
    if args.action == 'sync' and args.confirm_replace != args.to:
        parser.error('A sync changes live Magpie settings. Confirm the destination separately.')
    pins = pins_for(args.to)
    if args.action == 'sync':
        send(args.to, pins)
        print('Receiver returned success for native restore, Library sync and agent listing.')
    else:
        pin(pins)
        if args.action == 'pin-both':
            remote(args.to, 'pin-peer', json.dumps(pins).encode())
        print('Two distinct recipients checked; configuration confirmed:', args.action)


if __name__ == '__main__':
    try:
        main()
    except Exception:
        raise SystemExit('Magpie operation not confirmed. Check host, pinned identities and state before retrying.') from None
