"""Shared device policy and private local status files."""

import fcntl
import hashlib
import json
import os
import socket
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

DEVICES = ("myarch", "y7000p")
# Reserve the old laptop directory name; it is not a running identity.
HOSTS = {name: name for name in DEVICES}
HOSTS["home-laptop"] = "y7000p"
HOST = socket.gethostname()
DEVICE = HOST if HOST in DEVICES else None
HOME = Path.home()
SOURCE = Path(os.getenv("BACKUP_SOURCE_ROOT") or HOME / "Documents/backup")
STATE_HOME = Path(os.getenv("XDG_STATE_HOME") or HOME / ".local/state").expanduser()
STATE_ROOT = Path(os.getenv("BACKUP_STATE_DIR") or STATE_HOME / "personal-backup")


def local_device():
    if not DEVICE or os.getenv("BACKUP_DEVICE", DEVICE) != DEVICE:
        raise SystemExit("Unknown or mismatched backup device")
    return DEVICE


def state_dir(root=STATE_ROOT):
    device = local_device()
    root = root.expanduser()
    legacy = STATE_HOME / "restic-backup"
    # Check the whole old root, even if systemd already created the new one.
    try:
        legacy.lstat()
    except FileNotFoundError:
        pass
    else:
        raise SystemExit("Old backup state still present; stop writers and migrate the entire state root first")
    state = root if device == "myarch" else root / device
    if (root.resolve().is_relative_to(legacy.resolve()) or root.is_symlink() or state.is_symlink()
            or (root.name in HOSTS and root.name != device)):
        raise ValueError("Unsafe state directory")
    return state


def openlist():
    return os.getenv("RCLONE_CONFIG_ALIST_URL") or ("http://127.0.0.1:5244/dav" if local_device() == "myarch" else "")


def check_paths(source, state):
    source, state = (p.expanduser().resolve() for p in (source, state))
    if state.is_relative_to(source) or source.is_relative_to(state):
        raise ValueError("Unsafe backup paths")
    if state.name in HOSTS and state.name != local_device():
        raise ValueError("Foreign device directory")
    if history(state).is_symlink():
        raise ValueError("Unsafe state directory")


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def atomic(path, text):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        try:
            handle.write(text)
            handle.close()
            os.replace(handle.name, path)
        finally:
            Path(handle.name).unlink(missing_ok=True)


def history(state):
    return state / f"history-{local_device()}.jsonl"


@contextmanager
def locked(state, name):
    # Stable lock inode: data files are replaced, not locked in place.
    if state.name == "y7000p":
        state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(state / name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def expired_watch(line, cutoff):
    try:
        item = json.loads(line)
        return (isinstance(item, dict) and item.get("stage") == "watch" and
                datetime.fromisoformat(item["checked_at"]) < cutoff)
    except (ValueError, KeyError, TypeError, OverflowError):
        return False


def append_event(state, stage, **fields):
    entry = dict(device=local_device(), checked_at=now(), change_source="unknown", stage=stage, **fields)
    path = history(state)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as stream:
        if os.fstat(fd).st_nlink != 1:
            raise ValueError("Unsafe history")
        stream.write(json.dumps(entry) + "\n")
    if path.stat().st_size > 1024 * 1024:
        cutoff = datetime.now().astimezone() - timedelta(days=30)
        lines = path.read_bytes().splitlines(keepends=True)
        kept = [line for line in lines if not expired_watch(line, cutoff)]
        if len(kept) != len(lines):
            atomic(path, b"".join(kept).decode())


def event(state, stage, **fields):
    with locked(state, "history.lock"):
        append_event(state, stage, **fields)


def scope(value):
    return hashlib.sha256(value.encode()).hexdigest()


def target_id(remote, url=None):
    endpoint = (url or openlist()) if remote.startswith("alist:") else ""
    return scope(remote.rstrip("/") + "\0" + endpoint)


def preserve(state, name, text):
    # Callers hold pending.lock. A retry must never overwrite a different original.
    path = state / f"historical-{scope(text)}-{name}"
    with tempfile.NamedTemporaryFile(dir=state) as tmp:
        tmp.write(text.encode())
        tmp.flush()
        try:
            os.link(tmp.name, path)  # Atomic create; never replace an existing file.
        except FileExistsError:
            if path.is_symlink() or not path.is_file() or path.read_bytes() != text.encode():
                raise ValueError("Conflicting historical evidence") from None
