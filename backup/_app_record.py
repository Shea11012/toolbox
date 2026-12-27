"""Log one app operation independently of the restic and watcher evidence."""

import hashlib

import _device
from _pending import refresh
from record import write_root

STAGES = {
    'created': '本地文件恢复校验通过；未上传',
    'upload_requested': '上传请求已完成；未验证云端',
    'upload_failed': '上传未完成；未验证云端',
    'readback_verified': '本次云端回读与隔离文件恢复校验通过',
    'readback_failed': '回读或文件恢复校验失败',
}


def record_run(run, manifest, stage='created', target=None):
    state = _device.state_dir()
    source = _device.SOURCE.resolve(strict=True)
    names = sorted(manifest['files'])
    digest = hashlib.sha256((run / 'manifest.json').read_bytes()).hexdigest()
    _device.event(state, 'apps_' + stage, run=manifest['run'], source=_device.scope(str(source)),
                  files=names, manifest_sha256=digest, target=target)
    text = (f"## 应用备份（最近一次操作，独立于 restic）\n\n"
            f"- 核对时间：{_device.now()}\n- 归档设备：{manifest['device']}；批次：{run.name}\n"
            f"- 文件：{', '.join(names)}\n- 状态：{STAGES[stage]}；未验证应用导入或解锁。")
    with _device.locked(state, 'pending.lock'):
        _, pending = refresh(state, source)
        write_root(source, state, pending, app=text)
