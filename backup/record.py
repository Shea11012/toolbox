#!/usr/bin/env python3
"""Refresh native app and shared-file evidence offline."""

import argparse
import fcntl
import os
import re
import stat
import sys
import tarfile
from datetime import datetime
from pathlib import Path

import _native
from _device import SOURCE, STATE_ROOT, atomic, check_paths, local_device, locked, now, openlist, preserve, scope, state_dir
from _pending import describe, refresh
from _app_batch import SINGLE, TREES

PENDING = "<!-- toolbox:pending -->"
PENDING_END = "<!-- /toolbox:pending -->"
MARK = "<!-- toolbox:watch -->"
END = "<!-- /toolbox:watch -->"
APP = "<!-- toolbox:apps -->"
APP_END = "<!-- /toolbox:apps -->"
FOOTER = "<!-- toolbox:ledger-sha256 "

APP_TITLE = '## 应用备份（最近一次操作）'
OLD_APP_TITLE = '## 应用备份（最近一次操作，独立于 restic）'
WATCH_NOTE = '- 仅比较本机扫描元数据，未实时核对云端或对端。'
OLD_WATCH_NOTE = '- 未对照快照或云端，需手动核对。'


def historical_header(text, device):
    # 60b7c31 labelled the old inventory. Its own rebuild omitted the earlier disclaimer.
    origin = 'myarch' if device == 'myarch' else '(?:y7000p|home-laptop)'
    totals = r'\d+ 个文件，\d+(?:\.\d)? (?:B|KiB|MiB|GiB|TiB)'
    cloud = r'- 云端 restic：(?:\d+ 对|查询失败或归档不完整)\n'
    if device == 'myarch':
        for group in ('resources', 'notes'):
            cloud += rf'- 云端 {group}：(?:{totals}|查询失败或归档不完整)\n'
    return re.fullmatch(
        r'\n## restic 历史记录（仅供恢复，不作为当前基线）\n\n'
        rf'- 快照来源（hostname）：{origin}（{device}）\n- 变更来源：未知\n- 本地快照：已存在\n'
        r'- 上传请求：(?:已完成 [0-9T:+.-]+|无记录)\n- 云端回读恢复验证：(?:已通过 [0-9T:+.-]+|未验证)\n'
        r'- 本地状态摘要，不代表恢复验证成功。\n\n## 核心配置与敏感数据（restic）\n\n'
        r'- 快照 ID：[a-f0-9]{8}\n- 创建时间：\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4}\n'
        rf'- 快照统计：{totals}\n(?:- 历史快照，不代表当前应用覆盖。\n)?\n## 本地与云端\n\n'
        r'- 本地导出归档(?:：\d+ 对|不完整或无法读取)\n'
        rf'- 本地 resources：(?:不可用|{totals})\n- 本地 notes：(?:不可用|{totals})\n'
        rf'(?:- 未查询云端（可用 --cloud 刷新）\n|{cloud})\n', text)


def validate_legacy(old):
    # Only replace complete, ordered sections from this device. Never discard free text.
    device = local_device()
    base, mark, tail = old.partition(MARK)
    base, pending, block = base.partition(PENDING)
    base, app, saved = base.partition(APP)
    markers = [token for pair in ((APP, APP_END), (PENDING, PENDING_END), (MARK, END))
               if pair[0] in old for token in pair]
    if ([line for line in old.splitlines() if 'toolbox:' in line] != markers
            or old.count('- 本机：') != 1 or old.count('# 备份记录\n') != 1
            or not (pending or app)):
        raise ValueError('Malformed report markers')
    title, blank, checked, host, extra = base.split('\n', 4)
    hosts = {f'- 本机：{device}（{device}）'}
    if extra not in ('\n', '- restic：未查询\n\n'):
        if not historical_header(extra, device):
            raise ValueError('Unrecognized historical inventory')
        # The old writer retained the original header across the laptop rename.
        if device == 'y7000p':
            hosts.add('- 本机：y7000p（home-laptop）')
    if (title != '# 备份记录' or blank or host not in hosts or not checked.startswith('- 检查时间：')
            or not datetime.fromisoformat(checked.removeprefix('- 检查时间：')).tzinfo):
        raise ValueError('Unrecognized record')
    if app:
        lines = saved.splitlines()
        if not (len(lines) == 9 and lines[0] == lines[2] == '' and lines[1] in (APP_TITLE, OLD_APP_TITLE)
                and lines[3].startswith('- 核对时间：') and datetime.fromisoformat(lines[3].removeprefix('- 核对时间：')).tzinfo
                and re.fullmatch(rf'- 归档设备：{device}；批次：{device}-\d{{8}}T\d{{6}}Z-[a-f0-9]{{16}}', lines[4])
                and lines[5].startswith('- 文件：')
                and set(lines[5].removeprefix('- 文件：').split(', ')) <= SINGLE.keys() | TREES.keys()
                and re.fullmatch(r'- 状态：.+；未验证应用导入或解锁。', lines[6]) and 'restic' not in lines[6]
                and saved.endswith('\n' + APP_END + '\n\n')):
            raise ValueError('Unrecognized app section')
    if pending and not re.fullmatch(
            r'\n## 本机待处理（应用原生备份）\n\n- 核对时间：[0-9T:+.-]+\n'
            r'- Rime：.+\n- ScriptCat：.+\n- KeePass \(KDBX\)：.+\n- Magpie：.+\n'
            r'- 其他未覆盖的核心普通文件：\d+\n- resources：.+\n(?:  - 课程包证据不全或已过期：.+\n)?'
            r'- notes：.+\n(?:- restic 历史对照（不计入原生待处理）：相对快照 .+\n)?'
            rf'- 仅据本机保存的证据，未实时验证云端或对端，需手动核对。\n{PENDING_END}\n\n', block):
        raise ValueError('Unrecognized pending section')
    if mark and not re.fullmatch(
            r'\n## 本机监听摘要\n\n- 扫描时间：[0-9T:+.-]+\n- 相对上次本机扫描的元数据差异：'
            rf'(?:首次扫描，无可比数据|新增 \d+，修改 \d+，删除 \d+)\n(?:{WATCH_NOTE}|{OLD_WATCH_NOTE})\n{END}\n', tail):
        raise ValueError('Unrecognized watch section')


def ledger(newest):
    host = local_device()
    lines = ['# 备份记录', '', f'- 台账更新时间：{now()}', f'- 本机：{host}（{host}）', '', APP,
             '## 应用备份台账', '',
             '| 应用 | 最近归档时间 | 归档设备 | 版本 / 批次 | 上传请求 | 历史回读与隔离文件恢复 | 回读时间 | 目标根（不代表已上传） |',
             '| --- | --- | --- | --- | --- | --- | --- | --- |']
    uploads = {'requested': '已完成', 'failed': '失败', 'unknown': '未知'}
    for key, label in _native.LABELS.items():
        run = (newest or {}).get(key)
        if not run:
            lines.append(f'| {label} | 未知 | 未知 | 未知 | 未知 | 未知 | 未知 | 未知 |')
            continue
        event = run['event']
        batch = event['run'] + ('（本地已删除）' if run.get('deleted') else '')
        result = '未知'
        if 'readback' in run:
            result = '通过' if run['cloud'] == 'verified' else '失败'
        lines.append(f"| {label} | {run['created'].isoformat()} | {event['device']} | {batch} | "
                     f"{uploads[run['upload']]} | {result} | {run.get('readback', '未知')} | "
                     f"{run['remote'] or '仅本地'} |")
    if newest is None:
        lines.extend(['', '设备历史不可用或格式异常，无法确定最近批次。'])
    lines.extend(['', '仅据本机历史，Rime 不证明双端已汇集或合并；不证明文件仍在、云端当前可恢复或应用可用。Magpie 配置新鲜度未知。',
                  APP_END, ''])
    return '\n'.join(lines) + '\n'


def footer(source, body):
    # Detect edits and reports copied from another source, not an authenticity proof.
    digest = scope(f'{local_device()}\0{source}\0{body}')
    return f'{FOOTER}{digest} -->\n'


def write_root(source, state, *, check=False, url=None, output=None):
    # Lock the directory, not the inode replaced by atomic().
    fd = os.open(source, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        path = output or source / 'backup-record.md'
        pending = '## 上次手动离线检查\n\n- 检查时间及结果：未知\n'
        try:
            info = path.lstat()
        except FileNotFoundError:
            info = None
        else:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
                raise ValueError('Unsafe record')
            old = path.read_bytes().decode()
            body, marker, digest = old.rpartition(FOOTER)
            if marker:
                if marker + digest != footer(source, body):
                    raise ValueError('Foreign or modified ledger')
                pending = body.split(PENDING + '\n', 1)[1].removesuffix(PENDING_END + '\n\n')
            else:
                validate_legacy(old)
                preserve(state, 'backup-record.md', old)
        try:
            newest = _native.latest(state, source, url)
        except _native.ERRORS:
            newest = None
        if check:
            pending = describe(refresh(state, source, newest, url=url))
        body = ledger(newest) + PENDING + '\n' + pending + PENDING_END + '\n\n'
        current = path.lstat() if os.path.lexists(path) else None
        if (info is None and current is not None) or (info is not None and (current is None or
                current.st_ino != info.st_ino or current.st_ctime_ns != info.st_ctime_ns)):
            raise ValueError('Record changed concurrently')
        atomic(path, body + footer(source, body))
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--state-dir", type=Path, default=STATE_ROOT)
    parser.add_argument("--openlist-url", default=openlist(), help="Match historical readbacks only; no network access")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--history-only", action="store_true",
                        help="Rebuild the ledger from device history without scanning sources or checking archives")
    args = parser.parse_args()
    state = state_dir(args.state_dir)
    source = args.source.expanduser().resolve(strict=True)
    check_paths(source, state)
    output = args.output.expanduser() if args.output else source / "backup-record.md"
    parent = output.parent.resolve()
    if (source in parent.parents or output.is_symlink() or (parent == source and output.name != "backup-record.md")
            or parent.is_relative_to(state.resolve())):
        raise ValueError("Unsafe output")
    with locked(state, "pending.lock"):
        write_root(source, state, check=not args.history_only, url=args.openlist_url, output=output)
    print("Backup record updated offline")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError, tarfile.TarError):
        sys.exit("Backup record not updated; check inputs, permissions and local state.")
