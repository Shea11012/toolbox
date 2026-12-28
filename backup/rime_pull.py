#!/usr/bin/env python3
"""Gather verified v4 snapshots. Pause Rime and other writers before applying."""

import argparse
import json
import os
import re
import resource
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import _app_batch as spec
import _device as device
import apps
from _app_pack import LIMIT, hashes, private, read, require, safe, tree

ARCHIVE = spec.PAYLOAD['rime']


def fetch(url, output, limit, *args):
    # Bound actual output, even if the server lied about the size. No recursive copy.
    def bound():
        resource.setrlimit(resource.RLIMIT_FSIZE, (limit + 1, limit + 1))

    with output.open('xb') as stream:
        subprocess.run(['rclone', '--copy-links=false', '--links=false', '--retries=1', *args],
                       env={**os.environ, 'RCLONE_CONFIG_ALIST_URL': url}, preexec_fn=bound,
                       stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.DEVNULL,
                       timeout=900, check=True)
    require(0 < output.stat().st_size <= limit)


def listing(url, remote, scratch):
    path = scratch / 'listing.json'
    limit = 1024 * 1024
    fetch(url, path, limit, 'lsjson', '--no-modtime', '--no-mimetype', '--', remote)
    rows = json.loads(read(path, limit), object_pairs_hook=spec.unique)
    require(isinstance(rows, list))
    entries = {}
    for row in rows:
        name = row['Name']
        require(row['Path'] == name and name not in entries)
        entries[name] = row
    return entries


def candidate(url, host, version, scratch):
    remote = f'{spec.rime_root(host)}/{version}'
    entries = listing(url, remote, scratch)
    require(set(entries) == {spec.MANIFEST, ARCHIVE})
    run = scratch / f'{host}-{version}'
    run.mkdir(mode=0o700)

    def download(name, limit):
        size = entries[name]['Size']
        require(entries[name]['IsDir'] is False and type(size) is int and 0 < size <= limit)
        fetch(url, run / name, size, 'cat', '--count', str(size + 1), '--', remote + '/' + name)
        if (run / name).stat().st_size != size:
            raise OSError('Incomplete or changed transfer')

    download(spec.MANIFEST, spec.MANIFEST_LIMIT)
    manifest = spec.decode_manifest(run, read(run / spec.MANIFEST, spec.MANIFEST_LIMIT), host)
    require(manifest['version'] == 4 and manifest['size_bytes'] == entries[ARCHIVE]['Size'])
    download(ARCHIVE, 2 * LIMIT)
    restored = scratch / 'isolated'
    apps._recover(run, manifest, restored)
    return restored / spec.TREES[ARCHIVE] / manifest['installation_id'], manifest['files'][ARCHIVE]


def latest(url, host, stage):
    with tempfile.TemporaryDirectory(dir=stage.parent) as tmp:
        entries = listing(url, spec.rime_root(host), Path(tmp))
    fallback = False
    for version in sorted(entries, reverse=True):
        if not spec.VERSION.fullmatch(version) or entries[version]['IsDir'] is not True:
            print(f'{host}: ignored non-version entry', file=sys.stderr)
            continue
        with tempfile.TemporaryDirectory(dir=stage.parent) as tmp:
            try:
                folder, digest = candidate(url, host, version, Path(tmp))
            except (ValueError, KeyError, TypeError, OverflowError, RuntimeError, tarfile.TarError):
                print(f'{host}: rejected or unreadable {version}', file=sys.stderr)
                fallback = True
                continue
            apps._publish(folder, stage / folder.name)
            print(host, 'fallback' if fallback else 'selected', version, folder.name)
            return version, digest
    raise SystemExit(f'{host}: no valid Rime snapshot; nothing published')


def fingerprint(folder):
    info = private(folder, directory=True)
    files = tree(folder.parent, folder.name, reject_empty_dirs=True)
    return [info.st_dev, info.st_ino, device.scope(json.dumps(hashes(files), sort_keys=True))]


def install(state, sync, host, url, peer, version, digest):
    root, own = apps.rime_sync()
    local = device.local_device()
    require(root == sync and host != local and peer.name == spec.RIME_IDS[host] != own)
    target = sync / peer.name
    receipt = state / 'rime-pull.json'
    origin = device.target_id(spec.rime_root(host), url)

    def evidence(batch, archive, snapshot):
        binding = [local, own, str(target), host, peer.name, origin, batch, archive, snapshot]
        return dict(version=batch, archive=archive, proof=device.scope(json.dumps(binding)))

    incoming = fingerprint(peer)
    previous = None
    if os.path.lexists(target) or os.path.lexists(receipt):
        try:
            private(receipt)
            saved = read(receipt, 1024)
            old = json.loads(saved, object_pairs_hook=spec.unique)
            batch = old['version']
            require(spec.VERSION.fullmatch(batch) and re.fullmatch('[a-f0-9]{64}', old['archive']))
            previous = fingerprint(target)
            require(old == evidence(batch, old['archive'], previous))
            if version == batch:
                require(digest == old['archive'] and incoming[-1] == previous[-1])
                print('Already present:', peer.name)
                return
            if version[:16] <= batch[:16]:
                raise SystemExit(f'Conflict: rollback or ambiguous same-second version; kept {target}')
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            raise SystemExit(f'Conflict: kept {target}; check local evidence or use --restore') from None

    # Prepare the complete receipt before touching sync. The exchange slot must
    # NEVER be under TemporaryDirectory: even a failed rollback must keep both.
    pending = peer.parent / 'receipt.json'
    data = json.dumps(evidence(version, digest, incoming)).encode()
    apps._write(pending, data)
    require(read(pending, 1024) == data)
    if previous:
        vault = Path(tempfile.mkdtemp(prefix=f'rime-{batch}-', dir=state))
        apps._write(vault / receipt.name, saved)
        require(read(vault / receipt.name, 1024) == saved)
        slot = vault / peer.name
        apps._publish(peer, slot)
        require(fingerprint(target) == previous and read(receipt, 1024) == saved)
        apps._publish(slot, target, exchange=True)
    else:
        apps._publish(peer, target)
    try:
        if previous:
            require(fingerprint(slot) == previous)
        require(fingerprint(target) == incoming)
        if previous:
            os.replace(pending, receipt)
        else:
            apps._publish(pending, receipt)
    except BaseException:
        try:
            if previous:
                apps._publish(slot, target, exchange=True)
            else:
                apps._publish(target, state / ('rime-uncommitted-' + version))
        except BaseException:
            raise SystemExit(f'Rollback failed; pause writers and inspect {target} and {state}') from None
        raise
    if previous:
        print('Updated:', target, 'previous copy:', slot)
    else:
        print('Added:', target, '(native sync not run)')


def pull(hosts, dest, restore, url):
    state = apps._state()
    device.check_paths(device.SOURCE, state)
    with device.locked(state, 'operation.lock'):
        if not restore:
            private(state, directory=True)
            require(state.stat().st_dev == dest.stat().st_dev and len(hosts) == 1)
        with tempfile.TemporaryDirectory(dir=dest.parent if restore else state) as tmp:
            stage = Path(tmp) / 'gathered'
            stage.mkdir(mode=0o700)
            for host in hosts:
                try:
                    version, digest = latest(url, host, stage)
                except Exception:
                    raise SystemExit(f'{host}: transfer or staging failed; nothing published') from None
            if restore:
                apps._publish(stage, safe(dest))
                print('Isolated recovery:', dest)
            else:
                peer, = stage.iterdir()
                install(state, dest, host, url, peer, version, digest)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--restore', type=Path, help='Gather both IDs into a NEW independent directory')
    parser.add_argument('--apply', action='store_true', help='Authorize listing, downloading and publishing')
    parser.add_argument('--trust-cloud', action='store_true', help='Trust the endpoint and writers, not just hashes')
    args = parser.parse_args(argv)
    local = device.local_device()
    hosts = [host for host in device.DEVICES if args.restore or host != local]
    require(len(set(spec.RIME_IDS.values())) == len(device.DEVICES))
    if args.restore:
        dest = apps._destination(Path.home() / '.local/share/fcitx5/rime', args.restore)
    else:
        dest, _ = apps.rime_sync()
    if not args.apply:
        print('Offline preview:', *(f'{spec.rime_root(host)}/' for host in hosts), '->', dest)
        return
    if not args.trust_cloud or not device.openlist():
        parser.error('Explicit --trust-cloud and an OpenList endpoint are required')
    os.umask(0o077)
    pull(hosts, dest, bool(args.restore), device.openlist())


if __name__ == '__main__':
    try:
        main()
    except Exception:
        raise SystemExit('Rime pull failed; check identity, installation.yaml, private state, paths and filesystem') from None
