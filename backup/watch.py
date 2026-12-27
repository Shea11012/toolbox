"""Foreground Linux inotify monitor. Offline; no restic, cloud or peer calls."""

import argparse
import ctypes
import json
import math
import os
import select
import struct
import sys
import time
from collections import Counter
from pathlib import Path

from _device import atomic, event, local_device, locked, now, scope
from _pending import ARCHIVES, SUFFIXES, refresh, repository
from record import write_root
from _scan import ROOTS, ignored, paths, scan

EVENT = struct.Struct("iIII")
# ATTRIB, CLOSE_WRITE, MOVED_FROM/TO, CREATE, DELETE, DELETE_SELF, MOVE_SELF
MASK = 0x00000FCC
OVERFLOW, IGNORED, ISDIR = 0x4000, 0x8000, 0x40000000
LIBC = ctypes.CDLL(None, use_errno=True)


def report(source, state, current, previous, reason, data):
    counts = Counter(info[0] for info in current.values())
    delta = None if previous is None else dict(
        added=len(current.keys() - previous.keys()), removed=len(previous.keys() - current.keys()),
        modified=sum(current[k] != previous[k] for k in current.keys() & previous.keys()))
    result = dict(device=local_device(), checked_at=now(), change_source="unknown", reason=reason,
                  counts={name: counts[name] for name in ROOTS}, changes=delta, pending=data["summary"])
    write_root(source, state, data, result=result)
    if delta is None or any(delta.values()):
        event(state, "watch", reason=reason, changes=delta, counts=result["counts"])
    print(json.dumps(result), flush=True)


def monitor(source, state, debounce, duration, max_wait=600, legacy_restic=False):
    cache = state / ("watch-" + scope(str(source))[:16] + ".json")
    repo = repository() if legacy_restic else None
    end = time.monotonic() + duration if duration else math.inf
    pending = deadline = math.inf
    retries = 0
    reason = "startup"
    while True:
        fd = LIBC.inotify_init1(os.O_CLOEXEC | os.O_NONBLOCK)
        if fd < 0:
            raise OSError(ctypes.get_errno())
        watched = {}

        def add(rel):
            # IN_ONLYDIR | IN_DONT_FOLLOW
            wd = LIBC.inotify_add_watch(fd, os.fsencode(source / rel), MASK | 0x03000000)
            if wd < 0:
                raise OSError(ctypes.get_errno())
            watched[wd] = rel

        try:
            try:
                # These files live outside the source. Watch directories to catch atomic replacements.
                if local_device() == "myarch":
                    state.mkdir(mode=0o700, parents=True, exist_ok=True)
                    add(state.absolute())
                    if ARCHIVES.is_dir() and ARCHIVES.resolve() == ARCHIVES:
                        for folder, _, _, _ in os.fwalk(ARCHIVES):
                            add(Path(folder))
                if reason == "rearm":
                    scan(source, watch=add)
                else:
                    with locked(state, "pending.lock"):
                        if cache.is_symlink():
                            raise ValueError("Unsafe watch cache")
                        previous = json.loads(cache.read_bytes()) if cache.exists() else None
                        current, data = refresh(state, source, repo, watch=add)
                        report(source, state, current, previous, reason, data)
                        atomic(cache, json.dumps(current))
                    pending = deadline = math.inf
            except FileNotFoundError:
                # A concurrent rename/unlink can invalidate fwalk's directory listing.
                retries += 1
                if retries > 5 or not source.is_dir():
                    raise
                continue
            retries = 0
            while True:
                now_time = time.monotonic()
                if now_time >= end:
                    return
                if now_time >= pending:
                    reason = "change"
                    break
                delay = min(end, pending) - now_time
                if not select.select([fd], [], [], None if math.isinf(delay) else max(0, delay))[0]:
                    if end <= pending:
                        return
                    reason = "change"
                    break
                buffer = os.read(fd, 65536)
                pos = 0
                rearm = False
                while pos < len(buffer):
                    wd, mask, _, length = EVENT.unpack_from(buffer, pos)
                    pos += EVENT.size
                    name = os.fsdecode(buffer[pos:pos + length].rstrip(b"\0"))
                    pos += length
                    if mask & OVERFLOW:
                        reason = "overflow"
                        break
                    if mask & IGNORED or wd not in watched:
                        continue
                    parent = watched[wd]
                    if parent.is_absolute():
                        if parent == state.absolute():
                            if not (name.startswith("verified-") and name.endswith(".json")):
                                continue  # ignore our own status, locks and history
                        elif name and not (mask & ISDIR or name.endswith(SUFFIXES)):
                            continue
                    elif (parent / name) != Path(".") and ignored(parent / name):
                        continue
                    received = time.monotonic()
                    deadline = min(deadline, received + max_wait)
                    pending = min(deadline, received + debounce)
                    rearm |= bool(mask & (ISDIR | 0xC00))
                else:
                    if not rearm:
                        continue
                    reason = "rearm"
                break
        finally:
            os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--debounce", type=float, default=120, help="quiet period in seconds")
    parser.add_argument("--max-wait", type=float, default=600, help="maximum batch delay in seconds")
    parser.add_argument("--duration", type=float, default=0, help="seconds, 0 until interrupted")
    parser.add_argument("--legacy-restic", action="store_true", help="Also compare cached historical snapshot offline")
    args = parser.parse_args()
    if not (0 < args.debounce < math.inf and 0 < args.max_wait < math.inf and 0 <= args.duration < math.inf):
        parser.error("Invalid duration or debounce")
    monitor(*paths(), args.debounce, args.duration, args.max_wait, args.legacy_restic)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, AttributeError):
        sys.exit("Local watch failed; check source, state and Linux inotify limits")
