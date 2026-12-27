"""Traversal shared by offline monitoring and two-host comparison."""

import hashlib
import os
import stat
from pathlib import Path

from _device import DATA, SOURCE, check_paths, local_device, state_dir

ROOTS = ("apps", "extensions", "secrets", "resources", "notes")
VAULT = Path("secrets/keepassxc/Passwords.kdbx")


def paths():
    source = SOURCE.expanduser().resolve(strict=True)
    state = state_dir()
    repo = Path(os.getenv("BACKUP_REPOSITORY") or DATA / "restic" / local_device())
    check_paths(source, repo, state)
    if not source.is_dir():
        raise ValueError("Missing source")
    return source, state


def ignored(rel):
    name = rel.name.casefold()
    return ((len(rel.parts) == 1 and rel.name not in ROOTS) or name == "backup-record.md"
            or name.startswith((".#", ".incoming.", ".~", ".tmp", ".goutputstream-", ".syncthing."))
            or name.endswith(("~", ".tmp", ".swp", ".swo", ".part", ".crdownload", ".temp", ".swx", ".kdbx.lock")))


def shared(rel, keepass):
    if rel.parts[0] == "secrets":
        return keepass and (rel == VAULT or rel in VAULT.parents)
    name = rel.name.casefold()
    if name in {"books", "rime", "fcitx5-rime", ".ssh", ".gnupg", "ssh", "secrets", "private",
                "credentials", "keys", "private-keys-v1.d", "identity", "identity.txt", "keys.txt", "rclone.conf", "restic-password.txt", "age", ".env"}:
        return False
    return not (name.startswith(("id_", ".env.", "private_key", "private-key", "age-key", "age_key")) or
                name.endswith((".key", ".pem", ".ppk", ".pfx", ".p12", ".kdbx", ".keyfile", ".gpg-key")))


def fail(error):
    raise error


def scan(source, *, compare=False, keepass=False, watch=None, observe=None):
    result = {}
    for folder, dirs, files, fd in os.fwalk(source, onerror=fail):
        parent = Path(folder).relative_to(source)
        if watch:
            watch(parent)
        for name in dirs.copy() + files:
            rel = parent / name
            if ignored(rel) or (compare and not shared(rel, keepass)):
                if name in dirs:
                    dirs.remove(name)
                continue
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                continue
            key = hashlib.sha256(os.fsencode(rel)).hexdigest()
            if not compare:
                result[key] = [rel.parts[0], info.st_size, info.st_mtime_ns, info.st_ctime_ns,
                               info.st_dev, info.st_ino, info.st_mode]
                if observe:
                    observe(key, result[key], fd, name, info)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                if rel.parts[0] == "secrets" and rel != VAULT:
                    continue
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as stream:
                    result[key] = hashlib.file_digest(stream, "sha256").hexdigest()
                    after = os.fstat(stream.fileno())
                    if not os.path.samestat(info, after) or info.st_ctime_ns != after.st_ctime_ns:
                        raise ValueError("File changed during scan")
    return result
