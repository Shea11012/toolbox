"""Append one app operation and update the ledger without scanning sources."""

import hashlib

import _device
from _app_batch import MANIFEST
from record import write_root


def record_run(run, manifest, stage='created', target=None):
    state = _device.state_dir()
    source = _device.SOURCE.resolve(strict=True)
    names = sorted(manifest['files'])
    digest = hashlib.sha256((run / MANIFEST).read_bytes()).hexdigest()
    _device.event(state, 'apps_' + stage, run=manifest['run'], source=_device.scope(str(source)),
                  files=names, manifest_version=manifest['version'], manifest_sha256=digest, target=target)
    with _device.locked(state, 'pending.lock'):
        write_root(source, state)
