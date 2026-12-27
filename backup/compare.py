"""Compare hashed inventories via hc. Never transfer file contents or modify either tree."""

import argparse
import json
import os
import re
import stat
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from _device import atomic, local_device, now, scope
from _scan import paths, scan


def changes(base, left, right):
    counts = Counter()
    for key in left.keys() | right.keys() | (base or {}).keys():
        a, b = left.get(key), right.get(key)
        if base is None:
            if a != b:
                counts["仅对端" if a is None else "仅本机" if b is None else "双端不同"] += 1
            continue
        old = base.get(key)
        if old == a == b:
            continue
        for side, value in (("本机", a), ("对端", b)):
            if value != old:
                counts[side + ("新增" if old is None else "删除" if value is None else "修改")] += 1
        if old != a and old != b:
            counts["双端同变" if a == b else "冲突"] += 1
    return dict(counts)


def validate(data, device, keepass):
    if (data["device"] != device or data["keepass"] is not keepass or data["version"] != 1
            or not isinstance(data["files"], dict)):
        raise ValueError("Unexpected inventory")
    for k, v in data["files"].items():
        if not all(re.fullmatch("[0-9a-f]{64}", p) for p in (k, v)):
            raise ValueError("Invalid digest")
    return data["files"]


def baseline(state, source, device, peer, keepass):
    key = scope("\0".join((device, peer, str(source), str(keepass))))
    return state / f"baseline-{peer}-{key}.json"


def read_baseline(path, device, keepass):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Unsafe baseline")
        raw = stream.read()
    data = json.loads(raw)
    files = validate(data, device, keepass)
    if not files or not datetime.fromisoformat(data["checked_at"]).tzinfo:
        raise ValueError("Invalid baseline")
    return raw, files


def migrate(state, source, device, peer, old_dir):
    if device != "myarch" or not Path(old_dir).is_absolute():
        sys.exit("\u4EC5\u5728 myarch \u6307\u5B9A\u65E7 --peer-dir \u7EDD\u5BF9\u8DEF\u5F84\u8FC1\u79FB")
    # Preflight both scopes before publishing either. Never derive history from a scan.
    copies = {}
    for keepass in (False, True):
        key = scope(str(source) + "\0" + old_dir + str(keepass))[:16]
        old = state / f"baseline-{peer}-{key}.json"
        raw, _ = read_baseline(old, device, keepass)
        dest = baseline(state, source, device, peer, keepass)
        try:
            existing, _ = read_baseline(dest, device, keepass)
        except FileNotFoundError:
            copies[dest] = raw
        else:
            if existing != raw:
                sys.exit("\u76EE\u6807\u57FA\u7EBF\u51B2\u7A81\uFF1B\u62D2\u7EDD\u8986\u76D6")
    for dest, raw in copies.items():
        with NamedTemporaryFile(dir=state) as tmp:
            tmp.write(raw)
            tmp.flush()
            os.link(tmp.name, dest)  # Atomic create, never replace a concurrent save.
    print(f"\u4E24\u4EFD\u57FA\u7EBF\u5DF2\u6838\u5BF9\uFF0C\u65B0\u589E {len(copies)}\uFF1B\u65E7\u6587\u4EF6\u4FDD\u7559")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--save-baseline", action="store_true")
    mode.add_argument("--migrate-baselines-from", metavar="OLD_PEER_DIR", help="Copy both legacy baselines offline")
    mode.add_argument("--manifest", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--keepass", action="store_true", help="Include only the authorized encrypted vault")
    parser.add_argument("--peer-dir", default=str(Path(__file__).resolve().parent))
    args = parser.parse_args()
    device = local_device()
    peer = "y7000p" if device == "myarch" else "myarch"
    source, state = paths()
    if args.migrate_baselines_from is not None:
        if args.keepass:
            parser.error("迁移已包含两种范围，无需 --keepass")
        return migrate(state, source, device, peer, args.migrate_baselines_from)
    left = scan(source, compare=True, keepass=args.keepass)
    data = dict(version=1, device=device, keepass=args.keepass, files=left)
    if args.manifest:
        print(json.dumps(data))
        return
    path = baseline(state, source, device, peer, args.keepass)
    try:
        _, base = read_baseline(path, device, args.keepass)
    except FileNotFoundError:
        base = None
    cmd = ["hc", "exec", "--on", peer, "--cwd", args.peer_dir, "python3", "-B", "compare.py", "--manifest"]
    if args.keepass:
        cmd.append("--keepass")
    try:
        payload = subprocess.check_output(cmd, timeout=120, stderr=subprocess.DEVNULL)
        right = validate(json.loads(payload), peer, args.keepass)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        sys.exit("对端离线、身份不符或清单不可用；未更新基线")
    print(json.dumps(dict(device=device, peer=peer, first=base is None, equal=left == right,
                          checked_at=now(), changes=changes(base, left, right)), ensure_ascii=False))
    if args.save_baseline:
        if not left or left != right or scan(source, compare=True, keepass=args.keepass) != right:
            sys.exit("空清单、两端不一致或本机变化；未更新基线")
        atomic(path, json.dumps(dict(data, checked_at=now())))
        print("本机基线已更新")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (OSError, KeyError, TypeError, ValueError):
        sys.exit("本机清单或基线不可用；请检查目录和权限")
