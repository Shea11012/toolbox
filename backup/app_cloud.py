#!/usr/bin/env python3
"""Publish one explicit native app run, or separately read it back. Offline by default."""

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

import _device as device
from _app_batch import MANIFEST, MANIFEST_LIMIT, PAYLOAD, TREES, cloud_path, event_version, unique
from _app_pack import read, require, safe
from _app_record import record_run
from apps import _recover, verify


def copy(source, destination, url):
    subprocess.run(['rclone', 'copyto', '--immutable', '--no-traverse', '--copy-links=false',
                    '--links=false', '--', source, destination], env={**os.environ, 'RCLONE_CONFIG_ALIST_URL': url},
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=900, check=True)


def trusted_run(run, state, manifest):
    # Compare against original local evidence, not just the adjacent checksum file.
    digest = hashlib.sha256(read(run / MANIFEST, MANIFEST_LIMIT)).hexdigest()
    source = device.scope(str(device.SOURCE.resolve(strict=True)))
    with device.locked(state, 'history.lock'), safe(device.history(state)).open() as history:
        found = False
        for line in history:
            item = json.loads(line, object_pairs_hook=unique)
            if (item.get('stage') == 'apps_created' and item.get('run') == run.name and
                    item.get('device') == manifest['device'] and item.get('source') == source):
                require(not found and item.get('manifest_sha256') == digest and
                        item.get('files') == sorted(manifest['files']) and event_version(item) == manifest['version'])
                found = True
    require(found)


def destination(manifest, action):
    root, directory = cloud_path(manifest['device'], manifest['run'], manifest['files'], manifest['version'])
    if manifest['version'] == 3 and PAYLOAD['rime'] in manifest['files'] and action == 'upload':
        print('Legacy whole-tree Rime upload disabled; create a device snapshot instead.')
        return None, None
    if not root:
        print('Local only: legacy laptop Rime snapshot.')
    return root, directory


def transfer(run, action, plaintext):
    state = safe(device.state_dir())
    require(run.parent == state / 'apps' and not state.is_relative_to(device.SOURCE.resolve()))
    url = device.openlist()
    with device.locked(state, 'operation.lock'):
        manifest = verify(run)
        remote, directory = destination(manifest, action)
        require(remote and action in ('upload', 'readback'))
        names = sorted(manifest['files']) + [MANIFEST]
        clear = bool(TREES.keys() & manifest['files'].keys())
        print(f'{action}: {remote}/{directory}  files:', ', '.join(names))
        if clear:
            print('Rime/ScriptCat archives are compressed, NOT encrypted.')
        if not url or (clear and action == 'upload' and not plaintext):
            raise ValueError('Check OpenList URL and plaintext approval')
        trusted_run(run, state, manifest)
        target = device.target_id(remote, url)
        try:
            if action == 'upload':
                # Only the exact whitelist; upload manifest last. Never sync or delete.
                for name in names:
                    copy(run / name, f'{remote}/{directory}/{name}', url)
                stage = 'upload_requested'
            else:
                with tempfile.TemporaryDirectory(dir=state) as tmp:
                    fetched = Path(tmp) / run.name
                    fetched.mkdir(mode=0o700)
                    for name in names:
                        copy(f'{remote}/{directory}/{name}', fetched / name, url)
                    require(read(fetched / MANIFEST, MANIFEST_LIMIT) == read(run / MANIFEST, MANIFEST_LIMIT))
                    require(verify(fetched) == manifest)
                    _recover(fetched, manifest, Path(tmp) / 'isolated')
                stage = 'readback_verified'
        except Exception:
            record_run(run, manifest, action + '_failed', target)
            raise
        record_run(run, manifest, stage, target)
        print(stage)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('action', choices=('upload', 'readback'))
    parser.add_argument('run', type=Path)
    parser.add_argument('--apply', action='store_true', help='Allow the selected network operation')
    parser.add_argument('--allow-plaintext', action='store_true', help='Approve unencrypted Rime/ScriptCat upload')
    args = parser.parse_args()
    run = safe(args.run)
    if not args.apply:
        require(run.parent == safe(device.state_dir()) / 'apps')
        manifest = verify(run)
        remote, directory = destination(manifest, args.action)
        if not remote:
            return
        print('Offline preview:', args.action, f'{remote}/{directory}',
              *sorted(manifest['files']), MANIFEST)
        if TREES.keys() & manifest['files'].keys():
            print('Rime/ScriptCat archives are compressed, NOT encrypted.')
        return
    os.umask(0o077)
    transfer(run, args.action, args.allow_plaintext)


if __name__ == '__main__':
    try:
        main()
    except Exception:
        raise SystemExit('App transfer not confirmed; check the run, local evidence, URL, plaintext approval and transport.') from None
