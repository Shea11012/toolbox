"""Private snapshot and verified-file baselines. Callers serialize updates with pending.lock."""

import hashlib
import json
import os
import re
import stat
import subprocess
import tarfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from _device import (DATA, HOST, HOSTS, atomic, configure_auth, event, local_device, locked, now, scope,
                     state_dir, target_id)
from _scan import ROOTS, ignored, scan
from retention import restic

CORE = ROOTS[:3]
REMOTE = "alist:/baidu/backup"


def repository():
    return Path(os.getenv("BACKUP_REPOSITORY") or DATA / "restic" / local_device()).expanduser().resolve()


def load(path, **identity):
    if path.is_symlink():
        raise ValueError("Unsafe state file")
    identity.update(device=local_device(), version=1)
    if path.exists():
        data = json.loads(path.read_bytes())
        if all(data.get(k) == v for k, v in identity.items()):
            return data
    return identity


def path_id(rel):
    return hashlib.sha256(os.fsencode(rel)).hexdigest()


def verified_manifest(state, source):
    token = scope(str(source))
    target = target_id(REMOTE)
    path = state / f"verified-{token[:16]}-{target[:16]}.json"
    return path, load(path, source=token, target=target)


def verification(state, source, rel, digest, packaged=False):
    with locked(state, "pending.lock"):
        path, data = verified_manifest(state, source)
        files = data.setdefault("files", {})
        key = path_id(rel)
        if digest is None:
            files.pop(key, None)
        else:
            files[key] = dict(group=rel.parts[0], digest=digest, packaged=packaged, checked_at=now())
        atomic(path, json.dumps(data))
        event(state, "file_verified" if digest else "file_verification_invalidated",
              group=rel.parts[0], target=data["target"], item=key)


def timestamp_ns(value):
    # fromisoformat truncates fractional seconds beyond microseconds.
    stamp = datetime.fromisoformat(value)
    fraction = value.partition(".")[2].split("+")[0].split("-")[0].rstrip("Z")
    return int(stamp.replace(microsecond=0).timestamp()) * 10**9 + int(fraction.ljust(9, "0"))


@contextmanager
def dump(repo, snapshot, name):
    args = ["restic", "--no-cache", "--repo", repo, "dump", snapshot, name]
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        with proc.stdout as stream:
            yield stream
            while stream.read(1024 * 1024):  # tar padding
                pass
        if proc.wait():
            raise ValueError("Snapshot dump failed")


def sha(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()


def archive_hashes(repo, snapshot):
    hashes = {}
    with dump(repo, snapshot, "/") as stream, tarfile.open(fileobj=stream, mode="r|") as archive:
        for item in archive:
            key = path_id(Path(item.name.lstrip("/")))
            if item.isfile():
                with archive.extractfile(item) as member:
                    hashes[key] = sha(member)
            elif item.issym():
                hashes[key] = "link:" + path_id(item.linkname)
            elif item.islnk():
                hashes[key] = hashes[path_id(Path(item.linkname.lstrip("/")))]
    return hashes


def changed_paths(repo, previous, current):
    # Only reuse bytes when restic confirms unchanged content, never on mtime alone.
    try:
        lines = restic(repo, "diff", "--json", "--metadata", previous, current, quiet=True).splitlines()
    except subprocess.CalledProcessError:
        return None  # old snapshot pruned: rebuild from the new dump
    changes = [json.loads(line) for line in lines]
    if not changes or changes[-1].get("target_snapshot") != current or changes[-1].get("source_snapshot") != previous:
        return None
    return {path_id(Path(item["path"].lstrip("/"))) for item in changes[:-1]
            if item.get("modifier") != "U"}


def snapshot_files(repo, snap, data):
    ident = snap["id"]
    previous = data.get("snapshot")
    if previous == ident:
        return data["baseline"]
    old = data.get("baseline", {})
    changed = changed_paths(repo, previous, ident) if previous else None
    result, missing = {}, {}
    for line in restic(repo, "ls", "--json", ident, quiet=True).splitlines():
        node = json.loads(line)
        if node.get("type") not in ("file", "symlink"):
            continue
        rel = Path(node["path"].lstrip("/"))
        if rel.parts[0] not in CORE or any(ignored(p) for p in (rel, *rel.parents[:-1])):
            continue
        key = path_id(rel)
        if key in result:
            raise ValueError("Duplicate snapshot entry")
        result[key] = dict(times=[timestamp_ns(node[k]) for k in ("mtime", "ctime")])
        if (changed is not None and key in old and key not in changed and
                old[key]["digest"].startswith("link:") == (node["type"] == "symlink")):
            result[key]["digest"] = old[key]["digest"]
        elif node["type"] == "symlink" and "linktarget" in node:
            result[key]["digest"] = "link:" + path_id(node["linktarget"])
        else:
            missing[key] = node
    if missing and (changed is None or any(n["type"] != "file" for n in missing.values())):
        hashes = archive_hashes(repo, ident)
        for key in missing:
            result[key]["digest"] = hashes[key]
    else:
        for key, node in missing.items():
            with dump(repo, ident, node["path"]) as stream:
                result[key]["digest"] = sha(stream)
    return result


def local_digest(fd, name, info):
    if stat.S_ISLNK(info.st_mode):
        digest = "link:" + path_id(os.readlink(name, dir_fd=fd))
    elif stat.S_ISREG(info.st_mode):
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                raise FileNotFoundError("Replaced during scan")
            digest = sha(stream)
    else:
        return None
    after = os.stat(name, dir_fd=fd, follow_symlinks=False)
    if not os.path.samestat(info, after) or info.st_ctime_ns != after.st_ctime_ns:
        raise FileNotFoundError("Changed during scan")
    return digest


def refresh(state, source, repo, *, snap=None, watch=None):
    path = state / "pending.json"
    data = load(path, source=scope(str(source)), repository=scope(str(repo)))
    if snap is not None:
        if (HOSTS.get(snap.get("hostname")) != local_device() or
                set(snap.get("paths", [])) != {str(source / name) for name in CORE}):
            # A foreign snapshot may be described, never promoted as this source's baseline.
            data = {k: data[k] for k in ("source", "repository", "device", "version")}
        else:
            data.update(baseline=snapshot_files(repo, snap, data), snapshot=snap["id"])
    baseline = data.get("baseline", {})
    _, manifest = verified_manifest(state, source)
    verified = manifest.get("files", {})
    cache = {}

    def observe(key, meta, fd, name, info):
        if key not in baseline and key not in verified:
            return
        cached = data.get("cache", {}).get(key)
        digest = cached[1] if cached and cached[0] == meta else local_digest(fd, name, info)
        if digest is not None:
            cache[key] = [meta, digest]

    current = scan(source, watch=watch, observe=observe)
    core = {k for k, v in current.items() if v[0] in CORE and
            (stat.S_ISREG(v[-1]) or stat.S_ISLNK(v[-1]))}
    summary = {"core": None}
    if "snapshot" in data:
        common = core & baseline.keys()
        modified = {k for k in common if cache[k][1] != baseline[k]["digest"]}
        summary["core"] = dict(added=len(core - baseline.keys()), removed=len(baseline.keys() - core),
                               modified=len(modified), metadata_only=sum(
                                   current[k][2:4] != baseline[k]["times"] for k in common - modified))
    for group in ROOTS[3:]:
        local = {k for k, v in current.items() if v[0] == group}
        known = {k for k, v in verified.items() if v["group"] == group and not v["packaged"]}
        common = known & local & cache.keys()
        summary[group] = dict(status="partial" if known else "unknown", unknown=len(local - common),
                              compared=len(common), removed=len(known - local),
                              modified=sum(cache[k][1] != verified[k]["digest"] for k in common))
    data.update(checked_at=now(), summary=summary, cache=cache, target=manifest["target"])
    atomic(path, json.dumps(data))
    return current, data


def describe(data):
    summary = data["summary"]
    core = summary["core"]
    text = "未知（缺少本机快照基线）" if core is None else (
        f"相对快照 {data['snapshot'][:8]}：新增 {core['added']}，修改 {core['modified']}，删除 {core['removed']}，"
        f"仅元数据变化 {core['metadata_only']}（不计入内容修改）")
    lines = ["## 本机待处理", "", f"- 核对时间：{data['checked_at']}", "- 核心配置与敏感数据：" + text]
    for group in ROOTS[3:]:
        info = summary[group]
        status = "未知（无可比回读清单）" if info["status"] == "unknown" else (
            f"部分（历史回读清单）：可比 {info['compared']}，内容修改 {info['modified']}，本地缺失 {info['removed']}")
        lines.append(f"- {group}：{status}，未核对 {info['unknown']}")
    return "\n".join(lines + ["- 仅据本机保存的证据，未实时验证云端或对端，需手动核对。", ""])


def create_snapshot(source, repo, *tags):
    # Use restic's own summary, not a second unpinned lookup of latest.
    configure_auth()
    args = ["restic", "--repo", repo, "backup", "--json", "--host", HOST,
            "--exclude", "backup-record.md", "--tag", "toolkit-backup"]
    for tag in tags:
        args.extend(["--tag", tag])
    ident = None
    with subprocess.Popen([*args, "--", *CORE], cwd=source, stdout=subprocess.PIPE) as proc:
        for line in proc.stdout:
            item = json.loads(line)
            if item.get("message_type") == "summary":
                ident = item.get("snapshot_id")
    if not ident or not re.fullmatch("[a-f0-9]{64}", ident):
        raise SystemExit("No complete snapshot ID reported by restic")
    event(state_dir(), "snapshot_failed" if proc.returncode else "snapshot",
          hostname=HOST, snapshot=ident)
    if proc.returncode:
        raise SystemExit(proc.returncode)
    print(ident)


if __name__ == "__main__":
    import sys

    with locked(state_dir(), "snapshot.lock"):
        create_snapshot(*sys.argv[1:])
