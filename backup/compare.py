"""Compare hashed inventories via hc. Never transfer file contents or modify either tree."""

import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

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


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--save-baseline", action="store_true")
    mode.add_argument("--manifest", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--keepass", action="store_true", help="Include only the authorized encrypted vault")
    parser.add_argument("--peer-dir", default=str(Path(__file__).resolve().parent))
    args = parser.parse_args()
    device = local_device()
    peer = "y7000p" if device == "myarch" else "myarch"
    source, state = paths()
    left = scan(source, compare=True, keepass=args.keepass)
    data = dict(version=1, device=device, keepass=args.keepass, files=left)
    if args.manifest:
        print(json.dumps(data))
        return
    key = scope(str(source) + "\0" + args.peer_dir + str(args.keepass))[:16]
    path = state / f"baseline-{peer}-{key}.json"
    base = validate(json.loads(path.read_text()), device, args.keepass) if path.exists() else None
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
