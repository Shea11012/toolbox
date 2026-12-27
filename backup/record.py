#!/usr/bin/env python3
"""Refresh native app and shared-file evidence offline. Explicit restic options open the historical repository."""

import argparse
import fcntl
import json
import os
import stat
import subprocess
import sys
import tarfile
from datetime import datetime
from pathlib import Path

from _device import (DATA, HOST, HOSTS, STATE_ROOT, atomic, check_paths, check_remote, configure_auth, event,
                     history, local_device, locked, now, openlist, remote_dir, scope, state_dir, target_id)
from _pending import describe, refresh
from retention import inventory, latest

QUERY_ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError, subprocess.SubprocessError, tarfile.TarError)


def human_bytes(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if amount < 1024 or unit == "TiB":
            return f"{amount:.1f} {unit}" if unit != "B" else f"{int(amount)} B"
        amount /= 1024
    return f"{value} B"


def files(root):
    for path in root.iterdir():
        info = path.lstat()
        if path.name == "backup-record.md":
            continue
        if stat.S_ISDIR(info.st_mode):
            yield from files(path)
        elif stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
            yield path, info


def totals(count, size):
    return f"{int(count)} 个文件，{human_bytes(int(size))}"


PENDING = "<!-- toolbox:pending -->"
PENDING_END = "<!-- /toolbox:pending -->"
MARK = "<!-- toolbox:watch -->"
END = "<!-- /toolbox:watch -->"


APP = "<!-- toolbox:apps -->"
APP_END = "<!-- /toolbox:apps -->"


RESTIC = '## 核心配置与敏感数据（restic）'
HISTORY = '## restic 历史记录（仅供恢复，不作为当前基线）'


def header():
    return (f"# 备份记录\n\n- 检查时间：{now()}\n- 本机：{local_device()}（{HOST}）\n"
            "- restic：未查询\n")


def historical(body):
    if RESTIC in body and HISTORY not in body:
        lines = body.splitlines()
        lines.insert(4, '\n' + HISTORY + '\n')
        body = '\n'.join(lines)
    return body.replace('- 内容差异见本机待处理（改名计为删除和新增）。', '- 历史快照，不代表当前应用覆盖。')


def split_record(old):
    # Sections are optional but ordered, unique and closed on their own lines.
    base, mark, tail = old.partition(MARK)
    saved = {}
    for start, finish in ((PENDING, PENDING_END), (APP, APP_END)):
        base, found, block = base.partition(start)
        if found and not (base.endswith('\n\n') and block.startswith('\n')
                          and block.endswith('\n' + finish + '\n\n')):
            raise ValueError('Unrecognized record section')
        saved[start] = found + block
    markers = [token for pair in ((APP, APP_END), (PENDING, PENDING_END), (MARK, END))
               if pair[0] in old for token in pair]
    if ([line for line in old.splitlines() if 'toolbox:' in line] != markers
            or (saved[APP] and not saved[APP].startswith(APP + '\n## 应用备份（'))
            or (mark and not (tail.startswith('\n## 本机监听摘要\n') and tail.endswith('\n' + END + '\n')))
            or (APP in old and not saved[APP])
            or (PENDING in old and not saved[PENDING])):
        raise ValueError('Malformed report markers')
    lines = base.splitlines()
    if not (len(lines) >= 5 and lines[:2] == ['# 备份记录', ''] and lines[2].startswith('- 检查时间：')
            and lines[3].startswith(f'- 本机：{local_device()}（') and lines[3].endswith('）')
            and old.count('- 本机：') == 1 and old.count('# 备份记录\n') == 1
            and ((lines.count(RESTIC) == 1 and '\n- 快照 ID：' in base and '## 本地与云端' in lines)
                 or (lines[4:] == ['- restic：未查询', ''] and any(saved.values())))):
        raise ValueError('Unrecognized record')
    return base, saved, mark + tail


def write_root(source, state, pending, *, body=None, result=None, app=None, output=None):
    # Lock the directory, not the inode replaced by atomic().
    fd = os.open(source, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        path = output or source / "backup-record.md"
        report = state / "watch-report.json"
        if result is not None:
            result = dict(result, source=scope(str(source)))
            atomic(report, json.dumps(result) + "\n")
        try:
            info = path.lstat()
        except FileNotFoundError:
            if result is not None:
                return
            old = ""
        else:
            try:
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
                    raise ValueError("Unsafe record")
                old = path.read_bytes().decode()
                base, saved, section = split_record(old)
            except ValueError:
                if result is not None:
                    return  # Never overwrite an unrecognized report from the monitor.
                raise
        if not old:
            base, saved, section = '', {APP: '', PENDING: ''}, ''
        if body is None:
            body = base if RESTIC in base else header()
        body = historical(body).rstrip("\n") + "\n\n"
        body += saved[APP] if app is None else f"{APP}\n{app}\n{APP_END}\n\n"
        body += saved[PENDING] if pending is None else PENDING + "\n" + describe(pending) + PENDING_END + "\n\n"
        if result is None and report.is_file() and not report.is_symlink():
            result = json.loads(report.read_text())
        if result and result.get("device") == local_device() and result.get("source") == scope(str(source)):
            stamp = datetime.fromisoformat(result["checked_at"]).isoformat()
            diff = result["changes"]
            summary = "首次扫描，无可比数据" if diff is None else (
                f"新增 {diff['added']:d}，修改 {diff['modified']:d}，删除 {diff['removed']:d}")
            section = (f"{MARK}\n## 本机监听摘要\n\n- 扫描时间：{stamp}\n"
                       f"- 相对上次本机扫描的元数据差异：{summary}\n"
                       f"- 未对照快照或云端，需手动核对。\n{END}\n")
        current = path.lstat() if os.path.lexists(path) else None
        if (not old and current is not None) or (old and (current is None or
                current.st_ino != info.st_ino or current.st_ctime_ns != info.st_ctime_ns)):
            raise ValueError("Record changed concurrently")
        atomic(path, body + section)
    finally:
        os.close(fd)


def main():
    home = Path.home()
    device = local_device()
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", type=Path, default=os.getenv("BACKUP_SOURCE_ROOT") or home / "Documents/backup")
    parser.add_argument("--legacy-restic", action="store_true", help="Refresh historical restic evidence")
    parser.add_argument("--repo", type=Path, help="Historical repository (implies --legacy-restic)")
    parser.add_argument("--password-file", type=Path, help="Implies --legacy-restic")
    parser.add_argument("--state-dir", type=Path, default=STATE_ROOT)
    parser.add_argument("--cloud", action="store_true", help="Query remote inventory (implies --legacy-restic)")
    parser.add_argument("--cloud-restic-dir", default=remote_dir())
    parser.add_argument("--cloud-resources-dir", default="alist:/baidu/backup/resources")
    parser.add_argument("--cloud-notes-dir", default="alist:/baidu/backup/notes")
    parser.add_argument("--openlist-url", default=openlist())
    parser.add_argument("--output", type=Path)
    parser.add_argument("--snapshot-complete", help=argparse.SUPPRESS)
    args = parser.parse_args()
    state = state_dir(args.state_dir.expanduser())
    source = args.source.expanduser().resolve(strict=True)
    legacy = any((args.legacy_restic, args.repo, args.password_file, args.cloud, args.snapshot_complete is not None))
    repo = args.repo or Path(os.getenv("BACKUP_REPOSITORY") or DATA / "restic" / device)
    repo = repo.expanduser().resolve(strict=legacy)
    check_paths(source, repo, state)
    output = args.output.expanduser() if args.output else source / "backup-record.md"
    parent = output.parent.resolve()
    if (source in parent.parents or parent == repo or repo in parent.parents
            or output.is_symlink() or (parent == source and output.name != "backup-record.md")):
        raise ValueError("Unsafe output")
    if parent == state.resolve() or state.resolve() in parent.parents:
        raise ValueError("Unsafe output")
    if not legacy:
        with locked(state, "pending.lock"):
            _, pending = refresh(state, source, url=args.openlist_url)
            write_root(source, state, pending, output=output)
        print("Backup record updated offline")
        return
    password = configure_auth(args.password_file)
    if password and password.resolve() == output.resolve():
        raise ValueError("Unsafe output")
    with locked(state, "snapshot.lock"), locked(state, "pending.lock"):
        rebuild(args, source, repo, state, output, parent, device)


def rebuild(args, source, repo, state, output, parent, device):
    snap = latest(repo, quiet=True)
    if args.snapshot_complete and args.snapshot_complete != snap["id"]:
        raise ValueError("Snapshot head changed during backup")
    summary = snap.get("summary", {})
    host = snap.get("hostname") if snap.get("hostname") in HOSTS else "未知"
    request = verified = None
    target = target_id(args.cloud_restic_dir, args.openlist_url)
    with locked(state, "history.lock"):
        entries = []
        if history(state).is_file():
            with history(state).open() as stream:
                for line in stream:
                    item = json.loads(line)
                    if item.get("stage") != "watch":
                        entries.append(item)
    for item in entries:
        if item.get("stage") == "snapshot_failed" and item.get("snapshot") == snap["id"]:
            raise ValueError("Incomplete snapshot")
        if item.get("device") != device or item.get("target") != target:
            continue
        if item["stage"] == "readback_failed" and verified and verified["archive"] == item["archive"]:
            verified = None
        if item.get("snapshot") != snap["id"]:
            continue
        if item["stage"] == "upload_requested":
            request, verified = item, None
        elif item["stage"] == "readback_verified" and (not request or request["archive"] == item["archive"]):
            verified = item
    _, pending = refresh(state, source, repo, snap=snap, url=args.openlist_url)
    delta = pending["summary"].get("core")
    lines = ["# 备份记录", "", f"- 检查时间：{now()}", f"- 本机：{device}（{HOST}）",
             f"- 快照来源（hostname）：{host}（{HOSTS.get(host, '未知')}）", "- 变更来源：未知",
             "- 本地快照：已存在",
             "- 上传请求：" + ("已完成 " + request["checked_at"] if request else "无记录"),
             "- 云端回读恢复验证：" + ("已通过 " + verified["checked_at"] if verified else "未验证"),
             "- 本地状态摘要，不代表恢复验证成功。", "", RESTIC, "",
             f"- 快照 ID：{snap['id'][:8]}", f"- 创建时间：{datetime.fromisoformat(snap['time']):%F %T %z}",
             "- 快照统计：" + totals(summary.get("total_files_processed", 0), summary.get("total_bytes_processed", 0)),
             "", "## 本地与云端", ""]
    exports = state / "exports"
    try:
        lines.append(f"- 本地导出归档：{len(inventory(exports)) if exports.exists() else 0} 对")
    except (ValueError, OSError):
        lines.append("- 本地导出归档不完整或无法读取")
    for name in ("resources", "notes"):
        root = source / name
        if not root.is_dir() or root.is_symlink():
            lines.append(f"- 本地 {name}：不可用")
            continue
        sizes = [s.st_size for _, s in files(root) if stat.S_ISREG(s.st_mode)]
        lines.append(f"- 本地 {name}：" + totals(len(sizes), sum(sizes)))
    if args.cloud:
        if not args.openlist_url and args.cloud_restic_dir.startswith("alist:"):
            raise ValueError("Explicit OpenList URL required")
        os.environ["RCLONE_CONFIG_ALIST_URL"] = args.openlist_url
        for name, remote in (("restic", args.cloud_restic_dir), ("resources", args.cloud_resources_dir), ("notes", args.cloud_notes_dir)):
            if name != "restic" and device != "myarch":
                continue
            try:
                if name == "restic":
                    check_remote(remote)
                    status = f"{len(inventory(remote, quiet=True))} 对"
                else:
                    result = subprocess.check_output(["rclone", "size", "--json", "--retries", "1", "--", remote], timeout=90, stderr=subprocess.DEVNULL)
                    info = json.loads(result)
                    status = totals(info["count"], info["bytes"])
            except QUERY_ERRORS:
                status = "查询失败或归档不完整"
            lines.append(f"- 云端 {name}：{status}")
    else:
        lines.append("- 未查询云端（可用 --cloud 刷新）")
    event(state, "check", snapshot=snap["id"],
          hostname=host, changes=delta)
    body = "\n".join(lines) + "\n"
    if parent == source:
        write_root(source, state, pending, body=body)
    else:
        atomic(output, historical(body) + "\n\n" + describe(pending))
    print("Backup record updated")


if __name__ == "__main__":
    try:
        main()
    except QUERY_ERRORS:
        sys.exit("Backup record not updated; check inputs, permissions and repository.")
