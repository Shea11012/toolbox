"""Private app status and verified-file baselines. Callers serialize updates with pending.lock."""

import hashlib
import json
import os
import stat
import zipfile
import zlib
from pathlib import Path

import _native
from _books import matches_archive, sha256_file
from _device import atomic, event, local_device, locked, now, preserve, scope, target_id
from _scan import ROOTS, scan

CORE = ROOTS[:3]
REMOTE = "alist:/baidu/backup"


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


def verified_manifest(state, source, url=None):
    token = scope(str(source))
    target = target_id(REMOTE, url)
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


def local_digest(fd, name, info):
    if stat.S_ISLNK(info.st_mode):
        digest = "link:" + path_id(os.readlink(name, dir_fd=fd))
    elif stat.S_ISREG(info.st_mode):
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                raise FileNotFoundError("Replaced during scan")
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    else:
        return None
    after = os.stat(name, dir_fd=fd, follow_symlinks=False)
    if not os.path.samestat(info, after) or info.st_ctime_ns != after.st_ctime_ns:
        raise FileNotFoundError("Changed during scan")
    return digest


BOOKS = Path("resources/books")
ARCHIVES = Path.home() / "Documents/backup-archives/books"
SUFFIXES = (".zip", ".zip.manifest.tsv", ".zip.sha256")


def package_stamp(parts):
    stamps = []
    for path in parts:
        info = path.lstat()
        if path.resolve() != path or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Unsafe course package")
        stamps.append([info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns])
    return stamps


def package_proof(folder, files, cache, digests, previous):
    # Build names only from the local scan, never open paths supplied by a ZIP or TSV.
    if not files or any(k not in cache or not stat.S_ISREG(cache[k][0][-1]) for k in files.values()):
        return None
    members = {p.relative_to(folder.parent).as_posix(): (cache[k][0][1], cache[k][1])
               for p, k in sorted(files.items())}
    if any(any(c in name for c in "\r\n\t\\") for name in members):
        return None
    manifest = ("path\tbytes\tsha256\n" + "".join(
        f"{name}\t{size}\t{digest}\n" for name, (size, digest) in members.items())).encode()
    base = ARCHIVES / folder.relative_to(BOOKS)
    parts = [Path(str(base) + suffix) for suffix in SUFFIXES]
    archive, sidecar, checksum = parts
    expected = f"{digests[0]}  {archive.name}\n".encode()
    if hashlib.sha256(manifest).hexdigest() != digests[1] or hashlib.sha256(expected).hexdigest() != digests[2]:
        return None
    stamp = package_stamp(parts)
    proof = [digests, stamp]
    if proof == previous:
        return proof
    if (stamp[1][2] == len(manifest) and sidecar.read_bytes() == manifest and
            stamp[2][2] == len(expected) and checksum.read_bytes() == expected and
            sha256_file(archive) == digests[0] and matches_archive(archive, manifest, members) and
            package_stamp(parts) == stamp):
        return proof
    return None


def refresh(state, source, *, watch=None, url=None):
    path = state / "pending.json"
    if path.is_symlink():
        raise ValueError("Unsafe state file")
    data = dict(source=scope(str(source)), device=local_device(), version=1)
    previous = {}
    if path.exists():
        raw = path.read_bytes().decode()
        previous = json.loads(raw)
        if previous.keys() & {"repository", "snapshot", "baseline"} or "core" in previous.get("summary", {}):
            preserve(state, path.name, raw)
        if not all(previous.get(k) == v for k, v in data.items()):
            previous = {}
    uncovered = 0
    _, manifest = verified_manifest(state, source, url)
    verified = manifest.get("files", {})
    cache = {}
    packaged = {k: v["digest"] for k, v in verified.items() if v["group"] == "resources" and v["packaged"]}
    courses = {}

    def visit(folder):
        if watch:
            watch(folder)
        if packaged and BOOKS in folder.parents:
            keys = [path_id(str(folder) + suffix) for suffix in SUFFIXES]
            if all(k in packaged for k in keys):
                courses[folder] = (keys, {})

    def observe(key, meta, fd, rel, info):
        nonlocal uncovered
        if rel.parts[0] in CORE and stat.S_ISREG(info.st_mode) and _native.uncovered(rel):
            uncovered += 1
        member = False
        if courses and BOOKS in rel.parents:
            for parent in rel.parents:
                if parent in courses:
                    courses[parent][1][rel] = key
                    member = True
        if not member and key not in verified:
            return
        if member and info.st_nlink != 1:
            return
        cached = previous.get("cache", {}).get(key)
        digest = cached[1] if cached and cached[0] == meta else local_digest(fd, rel.name, info)
        if digest is not None:
            cache[key] = [meta, digest]

    current = scan(source, watch=visit, observe=observe)
    covered, matched, proofs = set(), set(), {}
    for folder, (keys, files) in courses.items():
        try:
            proof = package_proof(folder, files, cache, [packaged[k] for k in keys],
                                  previous.get("packages", {}).get(keys[0]))
        except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error):
            proof = None  # Missing, unsafe or corrupt packages must not stop the monitor.
        if proof:
            matched.update(keys)
            covered.update(files.values())
            proofs[keys[0]] = proof
    data["packages"] = proofs
    summary = dict(apps=_native.summary(state, source, url), uncovered=uncovered)
    for group in ROOTS[3:]:
        local = {k for k, v in current.items() if v[0] == group}
        known = {k for k, v in verified.items() if v["group"] == group and not v["packaged"]}
        direct = known & local & cache.keys()
        packed = covered if group == "resources" else set()
        stale = group == "resources" and matched != packaged.keys()
        common = direct | packed
        unknown = local - common
        removed = known - local
        status = "unknown"
        if known or packed or stale:
            status = "partial" if unknown or removed or stale else "complete"
        summary[group] = dict(status=status, unknown=len(unknown), compared=len(common), removed=len(removed),
                              modified=sum(cache[k][1] != verified[k]["digest"] for k in direct),
                              packaged=len(packed), package_stale=stale)
    data.update(checked_at=now(), summary=summary, cache=cache, target=manifest["target"])
    atomic(path, json.dumps(data))
    return current, data


def describe(data):
    summary = data["summary"]
    lines = ["## 本机待处理（应用原生备份）", "", f"- 核对时间：{data['checked_at']}", *_native.describe(summary)]
    for group in ROOTS[3:]:
        info = summary[group]
        status = {"unknown": "未知（无可比回读清单）", "partial": "部分", "complete": "完整"}[info["status"]]
        lines.append(f"- {group}：{status}（历史回读覆盖），可比 {info['compared']}，其中课程包覆盖 {info['packaged']}，"
                     f"内容修改 {info['modified']}，本地缺失 {info['removed']}，未核对 {info['unknown']}")
        if info["package_stale"]:
            lines.append("  - 课程包证据不全或已过期：核对源与包，必要时重新打包并逐件回读验证。")
    return "\n".join(lines + ["- 仅据本机保存的证据，未实时验证云端或对端，需手动核对。", ""])
