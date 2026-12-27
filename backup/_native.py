"""Offline native evidence. Never infer a successful batch from directory contents."""

import hashlib
import json
import re
import tarfile
from datetime import datetime, timezone
from pathlib import Path

import _device as device
import apps
from _app_pack import hashes, read, require, safe, tree
from _scan import VAULT
from app_retention import CLOUD_EVENTS, private

LABELS = {'rime': 'Rime', 'scriptcat': 'ScriptCat', 'keepass': 'KeePass (KDBX)', 'magpie': 'Magpie'}
ERRORS = (OSError, ValueError, KeyError, TypeError, OverflowError, RuntimeError, tarfile.TarError)
TREES = tuple(Path(root) for root in apps.TREES.values())


def uncovered(rel):
    if rel == VAULT or any(root in rel.parents for root in TREES):
        return False
    # Only known export artifacts, not the entire Magpie or usage tree.
    return not re.fullmatch(r'apps/magpie/(magpie-[0-9]{8}-[0-9]{6}-auto\.json|'
                            r'usage/[^/]+\.magpie-agents|magpie\.magpie-backup)', rel.as_posix())


def latest(state, source, target):
    host = device.local_device()
    token = device.scope(str(source))
    path = device.history(state)
    with device.locked(state, 'history.lock'):
        if not path.exists():
            return {}
        private(path)
        raw = read(path, 64 * 1024 * 1024)
    require(not raw or raw.endswith(b'\n'))
    runs = {}
    newest = {}
    for line in raw.splitlines():
        item = json.loads(line, object_pairs_hook=apps._unique)
        require(isinstance(item, dict))
        stage = item.get('stage')
        if item.get('device') != host or item.get('source') != token or not str(stage).startswith('apps_'):
            continue
        name = item['run']
        if stage == 'apps_created':
            require(re.fullmatch(host + r'-[0-9]{8}T[0-9]{6}Z-[a-f0-9]{16}', name))
            stamp = name.split('-')[1]
            created = datetime.strptime(stamp, '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
            checked = datetime.fromisoformat(item['checked_at'])
            require(created <= checked <= datetime.now(timezone.utc))
            require(name not in runs and item['target'] is None and item['files']
                    and re.fullmatch('[0-9a-f]{64}', item['manifest_sha256'])
                    and item['files'] == sorted(set(item['files']))
                    and set(item['files']) <= apps.SINGLE.keys() | apps.TREES.keys()
                    and (apps.PASSWORD not in item['files'] or apps.MAGPIE in item['files']))
            run = runs[name] = dict(event=item, created=created, checked=checked, cloud='unknown', requested=False)
            for app, payload in apps.PAYLOAD.items():
                # Append order breaks same-second ties. Select BEFORE inspecting disk:
                # a missing, deleted or damaged latest run must never promote an older one.
                if payload in item['files'] and (app not in newest or created >= newest[app]['created']):
                    newest[app] = run
            continue
        if name not in runs:
            continue
        run = runs[name]
        if stage == 'apps_local_deleted':
            run['deleted'] = True
        if stage not in CLOUD_EVENTS or not target or item.get('target') != target:
            continue
        event = run['event']
        if stage.startswith('apps_upload_'):
            run['requested'] = False
        run['cloud'] = 'unverified'
        if any(item.get(k) != event.get(k) for k in ('manifest_sha256', 'files')):
            run['requested'] = False
            continue
        try:
            checked = datetime.fromisoformat(item['checked_at'])
            require(run['checked'] <= checked <= datetime.now(timezone.utc))
        except (KeyError, ValueError, TypeError, OverflowError):
            run['requested'] = False
            continue
        run['checked'] = checked
        if stage == 'apps_upload_requested':
            run['requested'] = True
        elif stage == 'apps_readback_verified' and run['requested']:
            run.update(cloud='verified', readback=checked.isoformat())
    return newest


def recover(state, run):
    item = run['event']
    path = safe(state / 'apps' / item['run'])
    private(path.parent, directory=True)
    private(path, directory=True)
    raw = read(path / apps.MANIFEST, 4096)
    require(hashlib.sha256(raw).hexdigest() == item['manifest_sha256'])
    manifest = apps._parse_manifest(path, raw, item['device'])
    require(sorted(manifest['files']) == item['files'] and not run.get('deleted'))
    for member in path.iterdir():
        private(member)
    return apps._recover(path, manifest)


def summary(state, source, url=None):
    remote = 'alist:/baidu/backup/apps/' + device.local_device()
    endpoint = url or device.openlist()
    target = device.target_id(remote, endpoint) if endpoint else None
    try:
        newest = latest(state, source, target)
    except ERRORS:
        return {key: dict(local='invalid', cloud='unknown') for key in LABELS}
    result = {}
    for app in LABELS:
        name = apps.PAYLOAD[app]
        info = result[app] = dict(local='untracked', cloud='unknown')
        run = newest.get(app)
        if run is None:
            continue
        info.update(created_at=run['created'].isoformat(), cloud=run['cloud'])
        if run['cloud'] == 'verified':
            info['readback_at'] = run['readback']
        if 'payloads' not in run:
            try:
                run['payloads'] = recover(state, run)
            except ERRORS:
                run['payloads'] = None
        if not run['payloads']:
            info['local'] = 'invalid'
            continue
        if name == apps.MAGPIE:
            info['local'] = 'export_only'
            continue
        expected = run['payloads'][name]
        try:
            if name in apps.TREES:
                actual = hashes(tree(source, apps.TREES[name], allow_empty=True))
            else:
                actual = {str(VAULT): hashlib.sha256(read(safe(source / VAULT), apps.SINGLE_LIMIT)).hexdigest()}
        except FileNotFoundError:
            actual = {}
        except ERRORS:
            info['local'] = 'unreadable'
            continue
        info.update(added=len(actual.keys() - expected.keys()), removed=len(expected.keys() - actual.keys()),
                    modified=sum(actual[k] != expected[k] for k in actual.keys() & expected.keys()))
        info['local'] = 'missing' if not actual else 'verified' if actual == expected else 'changed'
    return result


def describe(summary):
    local = {'verified': '本地校验通过，源内容一致', 'changed': '源已变化', 'missing': '源缺失',
             'untracked': '未覆盖（无创建证据）', 'invalid': '最近批次缺失、损坏或证据无效',
             'unreadable': '源无法核对', 'export_only': '仅最近导出文件校验通过'}
    cloud = {'unknown': '无匹配证据', 'unverified': '未验证', 'verified': '已通过'}
    for key, label in LABELS.items():
        info = summary['apps'][key]
        text = local[info['local']]
        if 'created_at' in info:
            text += '（' + info['created_at'] + '）'
        if key == 'magpie':
            text += '；源不可观测，新鲜度未知，未解锁'
        elif 'added' in info:
            text += f"；新增 {info['added']}，修改 {info['modified']}，删除 {info['removed']}"
        stamp = ' ' + info['readback_at'] if 'readback_at' in info else ''
        yield f"- {label}：{text}；该批次云端历史回读：{cloud[info['cloud']]}{stamp}"
    yield f"- 其他未覆盖的核心普通文件：{summary['uncovered']}"
