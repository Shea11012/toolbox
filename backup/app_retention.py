#!/usr/bin/env python3
"""Offline native app retention. Only a named, never-transferred local run can be removed.

Pause writers. Review the per-run preview ID before authorizing a deletion.
Cloud scope models recorded readbacks only, not a live inventory. No cloud apply:
app_cloud needs the local original for readback and its transport provides no
conditional whole-batch delete. Unrecorded objects are never cleanup candidates.
"""

import argparse
import fcntl
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

if __name__ == '__main__':
    sys.dont_write_bytecode = True

import _app_batch as batch
import _device as device
import apps
from _device import CLOUD_EVENTS
from _app_pack import private, read, require, safe

LIMITS = {'magpie': 2, 'rime': 2, 'scriptcat': 2, 'keepass': 10}


def applications(files):
    names = {batch.PAYLOAD[key]: key for key in LIMITS}
    # apps.verify enforces the v2/v3/v5 pair and permits the older v1 export.
    return sorted(names[name] for name in files if name != batch.PASSWORD)


def policy(runs, limits=LIMITS):
    """Newest first by verified UTC creation time, never mtime or random suffix."""
    keep = {name: [] for name in runs}
    ordered = sorted(runs, key=lambda name: runs[name]['created_at'], reverse=True)
    for app, limit in limits.items():
        versions = [name for name in ordered if app in runs[name]['apps']]
        cutoff = runs[versions[limit - 1]]['created_at'] if len(versions) >= limit else None
        months = {}
        for name in versions:
            stamp = runs[name]['created_at']
            # A second-resolution tie at a cutoff has no trustworthy winner.
            if cutoff is None or stamp >= cutoff:
                keep[name].append(f'{app}:latest-{limit}')
            if app == 'keepass':
                month = stamp[:7]
                if len(months) < 6:
                    months.setdefault(month, stamp)
                if months.get(month) == stamp:
                    keep[name].append(f'keepass:monthly-{month}')
    return keep


def roots():
    host = device.local_device()
    source, state = safe(device.SOURCE), safe(device.state_dir())
    require(host == device.HOST and source.is_dir() and not source.is_relative_to(state))
    device.check_paths(source, state)
    for path in (source, state):
        require(not any(part in device.HOSTS and part != host for part in path.parts))
    private(state, directory=True)
    private(state / 'apps', directory=True)
    require(not os.path.lexists(state / '.app-retiring'))
    return host, device.scope(str(source)), state


@contextmanager
def existing_lock(path):
    # device.locked would create missing paths. Never create or replace lock files.
    info = private(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as handle:
        require(os.path.samestat(info, os.fstat(handle.fileno())))
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        require(os.path.samestat(info, path.lstat()))
        yield


def evidence(state, host, source):
    path = device.history(state)
    private(path)
    data = read(path, 64 * 1024 * 1024)
    require(data.endswith(b'\n'))
    records = {}
    fingerprint = hashlib.sha256()
    for line in data.splitlines():
        event = json.loads(line, object_pairs_hook=batch.unique)
        stage = event['stage']
        if not stage.startswith('apps_'):
            require('run' not in event and 'manifest_sha256' not in event)
            continue
        fingerprint.update(line + b'\n')
        name = event['run']
        require(event['device'] == host and event['source'] == source)
        batch.check_run(host, name)
        checked = datetime.fromisoformat(event['checked_at'])
        require(checked.utcoffset() is not None and checked <= datetime.now(timezone.utc))
        require(re.fullmatch('[0-9a-f]{64}', event['manifest_sha256']))
        identity = (event['manifest_sha256'], event['files'], batch.event_version(event))
        if stage == 'apps_created':
            require(name not in records and event['target'] is None)
            records[name] = {'identity': identity, 'targets': {}, 'deleted': False, 'checked': checked}
            continue
        record = records[name]
        require(not record['deleted'] and identity == record['identity'] and checked >= record['checked'])
        record['checked'] = checked
        target = event['target']
        if stage == 'apps_local_deleted':
            require(target is None and not record['targets'])
            record['deleted'] = True
            continue
        require(stage in CLOUD_EVENTS and re.fullmatch('[a-f0-9]{64}', target))
        # A new upload or failure invalidates earlier success for that target.
        targets = record['targets']
        requested, _ = targets.get(target, (False, False))
        if stage.startswith('apps_upload_'):
            requested = stage == 'apps_upload_requested'
        targets[target] = (requested, requested and stage == 'apps_readback_verified')
    return records, fingerprint.hexdigest()


def verified(run):
    private(run, directory=True)
    raw = read(run / batch.MANIFEST, batch.MANIFEST_LIMIT)
    manifest = apps.verify(run)
    for path in run.iterdir():
        private(path)
    require(raw == read(run / batch.MANIFEST, batch.MANIFEST_LIMIT))
    digest = hashlib.sha256(raw).hexdigest()
    return manifest, (digest, sorted(manifest['files']))


def preview(scope='local'):
    require(scope in ('local', 'cloud'))
    host, source, state = roots()
    url = device.openlist()
    require(scope != 'cloud' or url)
    records, history_id = evidence(state, host, source)
    parent = state / 'apps'
    names = {name for name, record in records.items() if not record['deleted']}
    require(names == {path.name for path in parent.iterdir()})
    runs = {}
    for name in sorted(names, reverse=True):
        manifest, identity = verified(parent / name)
        record = records[name]
        require((*identity, manifest['version']) == record['identity'])
        root, directory = batch.cloud_path(host, name, manifest['files'], manifest['version'])
        target = device.target_id(root, url) if root and url else None
        require(datetime.fromisoformat(manifest['created_at']) <= datetime.now(timezone.utc))
        targets = record['targets']
        matched = targets.get(target, (False, False))[1]
        runs[name] = dict(created_at=manifest['created_at'], apps=applications(identity[1]),
                          manifest_sha256=identity[0], manifest_version=manifest['version'],
                          files=identity[1], cloud_activity=bool(targets),
                          remote=f'{root}/{directory}' if root else None, target=target, recorded_readback=matched)

    eligible = {name: row for name, row in runs.items() if scope == 'local' or row['recorded_readback']}
    keep = policy(eligible)
    for name, row in runs.items():
        if name not in keep:
            row['status'] = 'protected: no current target readback evidence'
        elif keep[name]:
            row['status'] = 'keep'
            row['reasons'] = keep[name]
        elif row['apps'] != ['rime']:
            row['status'] = 'protected: shared data; reconciliation unknown'
        elif scope == 'cloud':
            row['status'] = 'outside policy (history only; no cloud apply)'
        elif row['cloud_activity']:
            row['status'] = 'protected: original needed for cloud readback'
        else:
            row['status'] = 'eligible'
    targets = {row['target'] for row in runs.values()}
    plan = dict(offline=True, device=host, source=source, state=device.scope(str(state)),
                scope=scope, target=targets.pop() if len(targets) == 1 else None, history_id=history_id, runs=runs)
    fingerprint = device.scope(json.dumps(plan, sort_keys=True))
    if scope == 'cloud':
        plan['summary_sha256'] = fingerprint
    for name, row in runs.items():
        if row['status'] == 'eligible':
            row['preview_id'] = device.scope(f'{fingerprint}:{name}')
    return plan


def joint(paths):
    """Combine two explicitly supplied, trusted cloud previews, never live state."""
    runs, hosts, locations = {}, set(), set()
    for path in paths:
        private(safe(path))
        plan = json.loads(read(path, 64 * 1024 * 1024), object_pairs_hook=batch.unique)
        digest = plan.pop('summary_sha256')  # Integrity only, not authentication.
        require(device.scope(json.dumps(plan, sort_keys=True)) == digest)
        host = plan['device']
        require(host in device.DEVICES and host not in hosts and plan['scope'] == 'cloud' and plan['offline'] is True)
        hosts.add(host)
        for name, row in plan['runs'].items():
            stamp = datetime.fromisoformat(row['created_at'])
            require(stamp.tzinfo == timezone.utc and not stamp.microsecond and stamp <= datetime.now(timezone.utc))
            require(stamp.isoformat() == row['created_at'])
            batch.check_run(host, name, stamp)
            files = row['files']
            require(files == sorted(set(files)) and applications(files) == row['apps'] and row['apps'])
            root, directory = batch.cloud_path(host, name, files, batch.event_version(row))
            require(row['remote'] == (f'{root}/{directory}' if root else None))
            require(re.fullmatch('[0-9a-f]{64}', row['manifest_sha256']) and type(row['recorded_readback']) is bool)
            if root:
                require(re.fullmatch('[0-9a-f]{64}', row['target']) and row['remote'] not in locations)
                locations.add(row['remote'])
            runs[name] = dict(device=host, apps=row['apps'], created_at=row['created_at'], remote=row['remote'],
                              recorded_readback=row['recorded_readback'])
            if row['recorded_readback']:
                require(root and row['cloud_activity'] is True)
            else:
                runs[name]['status'] = 'protected: no current target readback evidence'
    require(hosts == set(device.DEVICES))
    verified = {n: r for n, r in runs.items() if r['recorded_readback']}
    keep = policy(verified, {a: count for a, count in LIMITS.items() if a != 'rime'})
    for host in hosts:
        local = {n: r for n, r in verified.items() if r['device'] == host}
        for name, reasons in policy(local, {'rime': LIMITS['rime']}).items():
            keep[name].extend(reasons)
    for name, reasons in keep.items():
        # Even an older, read-back export can contain unique, unmerged changes.
        verified[name].update(reasons=reasons, status='keep' if reasons else 'protected: review; no deletion')
    return dict(offline=True, scope='joint', runs=runs)


def remove_local(name, preview_id):
    host, source, state = roots()
    with existing_lock(state / 'operation.lock'), existing_lock(state / 'history.lock'):
        plan = preview('local')
        row = plan['runs'][name]
        require(row['status'] == 'eligible' and row['preview_id'] == preview_id)
        parent = state / 'apps'
        require(private(device.history(state)).st_mode & stat.S_IWUSR)
        require(private(parent / name, directory=True).st_mode & stat.S_IWUSR)
        for other, item in plan['runs'].items():
            if item['status'] == 'keep' or item['cloud_activity']:
                with tempfile.TemporaryDirectory(dir=state) as tmp:
                    run = parent / other
                    apps._recover(run, apps.verify(run), Path(tmp) / 'isolated')
        # Re-read every original and the evidence after the isolated restores.
        require(preview('local') == plan)
        staging = state / '.app-retiring'
        staging.mkdir(mode=0o700)
        # Detach the whole run atomically. An interrupted retirement blocks
        # subsequent operations for manual inspection. Never recurse or glob.
        run = staging / name
        apps._publish(parent / name, run)
        manifest, (digest, files) = verified(run)
        require(digest == row['manifest_sha256'])
        for filename in [*files, batch.MANIFEST]:
            (run / filename).unlink()
        run.rmdir()
        device.append_event(state, 'apps_local_deleted', run=name, source=source,
                            manifest_sha256=digest, files=files, manifest_version=manifest['version'], target=None)
        staging.rmdir()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--joint', nargs=2, type=Path, metavar=('A', 'B'),
                        help='Preview only: two trusted private --scope cloud JSON summaries')
    parser.add_argument('--scope', choices=('local', 'cloud'), action='append', help='Default: local preview')
    parser.add_argument('--apply', metavar='RUN', action='append', help='Delete exactly one eligible local batch ID')
    parser.add_argument('--preview-id', action='append', help='Exact per-run ID from the reviewed offline plan')
    parser.add_argument('--confirm-independent-recovery', action='store_true',
                        help='I verified independent recovery on BOTH devices, including unlocking the main vault')
    parser.add_argument('--confirm-local-only', action='store_true',
                        help='I confirmed no remote copy depends on this batch and paused concurrent writers')
    args = parser.parse_args(argv)
    if args.joint:
        if args.scope or args.apply or args.preview_id or args.confirm_independent_recovery or args.confirm_local_only:
            parser.error('--joint is a standalone offline preview')
        print(json.dumps(joint(args.joint), indent=2))
        return
    if args.apply:
        if not (args.scope == ['local'] and len(args.apply) == 1 and len(args.preview_id or []) == 1
                and args.confirm_independent_recovery and args.confirm_local_only):
            parser.error('Require --scope local, one --apply RUN, its --preview-id and both confirmations')
        os.umask(0o077)
        remove_local(args.apply[0], args.preview_id[0])
        print('Removed local batch:', args.apply[0])
    else:
        if len(args.scope or []) > 1 or args.preview_id or args.confirm_independent_recovery or args.confirm_local_only:
            parser.error('Select one preview scope without apply options')
        print(json.dumps(preview((args.scope or ['local'])[0]), indent=2))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        raise SystemExit('Retention stopped. Inspect device, private paths, history, run integrity, preview ID '
                         'and any interrupted .app-retiring operation before retrying.') from None
