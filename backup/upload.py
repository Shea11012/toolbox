#!/usr/bin/env python3
"""Preview, upload or read back selected unencrypted backup files."""

import argparse
import os
import stat
import subprocess
import tempfile
from pathlib import Path

from _device import check_paths, local_device, openlist, state_dir
from _pending import REMOTE, repository, verification
from _books import build_manifest, fail, sha256_file, verify_archive

BOOKS = Path("resources/books")
ROOTS = (BOOKS, Path("resources/pictures"), Path("resources/audios"), Path("notes"))
BLOCKED = {"backup-record.md", "secrets", "credentials", "rclone.conf", "restic-password.txt",
           "backup-archives", "cold", "cold-archive", "冷归档", "id_rsa", "id_ed25519",
           "passwords", "password", "tokens", "token", "secret", "credentials.json", "credentials.txt", "cold-archives"}


def blocked(path):
    name = path.name.casefold()
    return (name.startswith((".", "password.", "token.", "secret.", "credentials.")) or name in BLOCKED or name.endswith((
        ".key", ".kdb", ".pem", ".kdbx", ".p12", ".pfx", ".tar", ".tar.gz", ".tar.zst", ".tar.sha256", ".zip", ".sha256", ".7z", ".rar")))


def credential(path):
    return any(os.getenv(key) and path == Path(os.environ[key]).expanduser().absolute()
               for key in ("BACKUP_PASSWORD_FILE", "RESTIC_PASSWORD_FILE", "RCLONE_CONFIG"))


def walk(root, packaged=False, skip=()):
    for path in root.iterdir():
        if path in skip:
            continue
        info = path.lstat()
        mode = info.st_mode
        if blocked(path) or credential(path) or stat.S_ISLNK(mode) or (stat.S_ISREG(mode) and info.st_nlink != 1):
            if packaged:
                fail("Excluded file in course; cannot upload package")
            continue
        if any(ch in path.name for ch in "\r\n\t\\"):
            fail("Unsupported filename")
        if stat.S_ISDIR(mode):
            yield from walk(path, packaged, skip)
        elif stat.S_ISREG(mode):
            yield path
        else:
            fail("Unexpected file type")


def check_course(folder, archives, rel):
    archive = archives / (str(rel) + ".zip")
    parts = [archive, Path(str(archive) + ".manifest.tsv"), Path(str(archive) + ".sha256")]
    for part in parts:
        if credential(part) or part.resolve() != part or not part.is_file() or part.stat().st_nlink != 1:
            fail("Missing or unsafe course package; run pack-books.py")
    files = [(p, p.relative_to(folder).as_posix()) for p in sorted(walk(folder, True))]
    if not files or parts[2].read_bytes() != f"{sha256_file(archive)}  {archive.name}\n".encode():
        fail("Empty course or bad ZIP checksum")
    manifest = build_manifest(folder.name, files)
    if parts[1].read_bytes() != manifest:
        fail("Outdated course package; rerun pack-books.py")
    verify_archive(archive, folder.name, manifest, files)
    return parts


def course_dirs(root, archives, requested):
    for item in root.iterdir():
        if blocked(item) or item.is_symlink() or not item.is_dir():
            continue
        if any(ch in item.name for ch in "\r\n\t\\"):
            fail("Unsupported directory name")
        package = archives / (item.name + ".zip")
        if (item in requested or "课程" in root.name or root.name.casefold() == "courses"
                or any(Path(str(package) + suffix).exists() for suffix in ("", ".manifest.tsv", ".sha256"))):
            yield item
        else:
            yield from course_dirs(item, archives / item.name, requested)


def plan(source, archives, scope, courses):
    result = {}
    for root in ROOTS:
        if scope not in ("all", root.parts[0]):
            continue
        base = source / root
        if base.resolve() != base:
            fail("Unsafe source directory")
        if not base.exists():
            if root == BOOKS and courses:
                fail("Course source unavailable")
            continue
        if root != BOOKS:
            for path in walk(base):
                if root.name == "audios" and path.suffix.casefold() != ".age":
                    continue
                if root.name == "pictures" and path.suffix.casefold() not in (
                    ".png", ".jpeg", ".jpg", ".webp", ".gif", ".avif", ".mp4", ".webm", ".mov",
                ):
                    continue
                result[path.relative_to(source)] = path
            continue
        requested = {base / rel for rel in courses}
        selected = set(course_dirs(base, archives, requested))
        if not requested <= selected:
            fail("Course source unavailable or nested inside another course")
        for path in walk(base, skip=selected):
            if path.suffix.casefold() in (".pdf", ".epub", ".mobi", ".azw3", ".djvu", ".azw", ".txt"):
                result[path.relative_to(source)] = path
        for folder in sorted(selected):
            rel = folder.relative_to(base)
            for part in check_course(folder, archives, rel):
                result[root / part.relative_to(archives)] = part
    if not result:
        fail("No eligible files")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("scope", choices=("all", "resources", "notes"), nargs="?", default="all")
    parser.add_argument("--source", type=Path, default=os.getenv("BACKUP_SOURCE_ROOT") or Path.home() / "Documents/backup")
    parser.add_argument("--archives", type=Path, default=Path.home() / "Documents/backup-archives/books")
    parser.add_argument("--course", type=Path, action="append", default=[], help="Additional course relative to books/")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--verify", type=Path, help="Read back one remote path relative to backup/")
    args = parser.parse_args()
    if local_device() != "myarch" and (args.apply or args.verify):
        parser.error("Shared cloud operations require myarch")
    for course in args.course:
        if not course.parts or course.is_absolute() or any(blocked(Path(p)) for p in course.parts):
            parser.error("Invalid course path")
    source = args.source.expanduser().resolve(strict=True)
    archives = args.archives.expanduser().absolute()
    if source in archives.parents or archives in source.parents or source == archives:
        fail("Keep course packages outside the source")
    files = plan(source, archives, args.scope, args.course)
    os.environ["RCLONE_CONFIG_ALIST_URL"] = openlist()
    if args.verify:
        state = state_dir()
        check_paths(source, repository(), state)
        if args.verify not in files:
            fail("Not in upload plan")
        verification(state, source, args.verify, None)
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "sample"
            subprocess.run(["rclone", "copyto", "--", f"{REMOTE}/{args.verify}", sample], check=True)
            digest = sha256_file(sample)
            if digest != sha256_file(files[args.verify]):
                fail("Remote SHA256 mismatch")
        verification(state, source, args.verify, digest, archives in files[args.verify].parents)
        print("Remote SHA256 verified")
        return
    for root in ROOTS:
        for local in ([source / root, archives] if root == BOOKS else [source / root]):
            names = sorted(str(path.relative_to(local)) for key, path in files.items()
                           if root in key.parents and local in path.parents)
            if not names:
                continue
            print(f"{len(names)} files -> {REMOTE}/{root}")
            if args.apply:
                subprocess.run(["rclone", "copy", "--files-from-raw", "-", "--no-traverse", "--copy-links=false", "--links=false",
                                "--", local, f"{REMOTE}/{root}"], input="\n".join(names) + "\n", text=True, check=True)
            else:
                for name in names:
                    print("Would copy:", root / name)


if __name__ == "__main__":
    main()
