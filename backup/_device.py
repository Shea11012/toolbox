"""Shared device policy and private local status files."""

import fcntl
import hashlib
import json
import os
import re
import socket
import stat
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

DEVICES = ("myarch", "y7000p")
# Legacy hostnames identify stored snapshots, never a running machine.
HOSTS = {name: name for name in DEVICES}
HOSTS["home-laptop"] = "y7000p"
HOST = socket.gethostname()
DEVICE = HOST if HOST in DEVICES else None
HOME = Path.home()
SOURCE = Path(os.getenv("BACKUP_SOURCE_ROOT") or HOME / "Documents/backup")
DATA = Path(os.getenv("XDG_DATA_HOME") or HOME / ".local/share")
STATE_ROOT = Path(os.getenv("BACKUP_STATE_DIR") or
                  Path(os.getenv("XDG_STATE_HOME") or HOME / ".local/state") / "restic-backup")


def local_device():
    if not DEVICE or os.getenv("BACKUP_DEVICE", DEVICE) != DEVICE:
        raise SystemExit("Unknown or mismatched backup device")
    return DEVICE


def state_dir(root=STATE_ROOT):
    return root if local_device() == "myarch" else root / DEVICE


def remote_dir():
    return os.getenv("BACKUP_CLOUD_DIR") or f"alist:/baidu/backup/restic/{local_device()}"


def check_remote(remote):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+:/?(?:[A-Za-z0-9_-]+/)*" + local_device(), remote):
        raise ValueError("Expected remote path ending in this device")
    if any(part in HOSTS and part != DEVICE for part in remote.split(':')[1].split('/')):
        raise ValueError("Foreign device path")


def openlist():
    return os.getenv("RCLONE_CONFIG_ALIST_URL") or ("http://127.0.0.1:5244/dav" if local_device() == "myarch" else "")


def check_paths(source, repo, state):
    if state.is_symlink():
        raise ValueError("Unsafe state directory")
    source, repo, state = (p.expanduser().resolve() for p in (source, repo, state))
    if any(a.is_relative_to(b) for a, b in ((repo, source), (state, source), (state, repo), (repo, state))):
        raise ValueError("Unsafe backup paths")
    if any(p.name in HOSTS and p.name != DEVICE for p in (repo, state)):
        raise ValueError("Foreign device directory")
    if (state / "exports").is_symlink() or history(state).is_symlink():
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


def configure_auth(password_file=None):
    if password_file:
        os.environ.pop("RESTIC_PASSWORD", None)
        os.environ.pop("RESTIC_PASSWORD_COMMAND", None)
        os.environ["RESTIC_PASSWORD_FILE"] = str(password_file)
    explicit = os.getenv("RESTIC_PASSWORD_FILE")
    if not explicit and (os.getenv("RESTIC_PASSWORD") or os.getenv("RESTIC_PASSWORD_COMMAND")):
        return
    selected = explicit or os.getenv("BACKUP_PASSWORD_FILE")
    if not selected:
        config = HOME / ".config/fnox" / f"restic-{local_device()}" / "fnox.toml"
        try:
            config.lstat()
        except FileNotFoundError:
            pass
        else:
            command = Path(__file__).resolve().with_name("restic-fnox")
            if not command.is_file() or not os.access(command, os.X_OK):
                raise ValueError("Configured restic password command is not executable")
            os.environ["RESTIC_PASSWORD_COMMAND"] = str(command)
            return
    password = Path(selected or HOME / ".envs/restic-password.txt").expanduser().absolute()
    mode = password.stat().st_mode
    if not stat.S_ISREG(mode) or mode & 0o077 or not os.access(password, os.R_OK):
        raise ValueError("Unsafe restic password file or permissions")
    os.environ["RESTIC_PASSWORD_FILE"] = str(password)
    return password


def scope(value):
    return hashlib.sha256(value.encode()).hexdigest()


def target_id(remote, url=None):
    endpoint = (url or openlist()) if remote.startswith("alist:") else ""
    return scope(remote.rstrip("/") + "\0" + endpoint)


if __name__ == "__main__":
    import sys

    device = local_device()
    try:
        if len(sys.argv) == 1:
            print(device, HOST)
        elif sys.argv[1:] == ["--auth"]:
            # Only export a path, never a supplied secret or command.
            supplied = os.getenv("RESTIC_PASSWORD_COMMAND")
            password = configure_auth()
            if password:
                print("RESTIC_PASSWORD_FILE=" + str(password))
            elif not supplied and os.getenv("RESTIC_PASSWORD_COMMAND"):
                print("RESTIC_PASSWORD_COMMAND=" + os.environ["RESTIC_PASSWORD_COMMAND"])
        else:
            source, repo, state, *target = sys.argv[1:]
            check_paths(Path(source), Path(repo), Path(state))
            if target:
                check_remote(target[0])
    except OSError:
        sys.exit("Cannot inspect restic authentication or backup paths")
    except ValueError as error:
        sys.exit(str(error))
