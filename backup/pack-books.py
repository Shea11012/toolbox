#!/usr/bin/env python3
"""Package selected book/course directories as ZIP files with manifests."""

import argparse
import os
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path

from _books import build_manifest, compress_type, fail, sha256_file, verify_archive


def pack_target(source: Path, output: Path, relative_target: Path, force: bool, dry_run: bool) -> None:
    if relative_target.is_absolute() or ".." in relative_target.parts or relative_target in (Path(""), Path(".")):
        fail(f"Target must be a relative directory under source: {relative_target}")
    raw = source / relative_target
    if raw.is_symlink():
        fail(f"Refusing symlink target: {raw}")
    target = raw.resolve()
    if target == source or source not in target.parents or not target.is_dir():
        fail(f"Target is not a directory under {source}: {relative_target}")

    files: list[tuple[Path, str]] = []
    for path in sorted(target.rglob("*")):
        if path.is_symlink():
            fail(f"Refusing symlink in package: {path}")
        if not path.is_file():
            continue
        relative = path.relative_to(target).as_posix()
        if any(ch in relative for ch in "\t\r\n"):
            fail(f"Unsupported control character in filename: {path!r}")
        files.append((path, relative))
    if not files:
        fail(f"No regular files in {target}")

    total = sum(path.stat().st_size for path, _ in files)
    archive = output / relative_target.parent / f"{relative_target.name}.zip"
    manifest_path = Path(str(archive) + ".manifest.tsv")
    checksum_path = Path(str(archive) + ".sha256")
    print(f"Target: {relative_target} ({len(files)} files, {total / 1048576:.1f} MiB)")
    print(f"Archive: {archive}")
    if dry_run:
        print("Dry run: no files written")
        return
    if not force and (archive.exists() or manifest_path.exists() or checksum_path.exists()):
        fail(f"Output already exists; use --force to replace: {archive}")

    archive.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".pack-books.", dir=archive.parent))
    try:
        temp_archive = work / archive.name
        manifest = build_manifest(target.name, files)
        with zipfile.ZipFile(temp_archive, "w", allowZip64=True) as bundle:
            for path, relative in files:
                arcname = f"{target.name}/{relative}"
                method, level = compress_type(path)
                if level is None:
                    bundle.write(path, arcname, compress_type=method)
                else:
                    bundle.write(path, arcname, compress_type=method, compresslevel=level)
            info = zipfile.ZipInfo("MANIFEST.tsv", date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            bundle.writestr(info, manifest)

        verify_archive(temp_archive, target.name, manifest, files)
        digest = sha256_file(temp_archive)
        temp_manifest = work / manifest_path.name
        temp_checksum = work / checksum_path.name
        temp_manifest.write_bytes(manifest)
        temp_checksum.write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
        for item in (temp_archive, temp_manifest, temp_checksum):
            os.chmod(item, 0o644)
        os.replace(temp_archive, archive)
        os.replace(temp_manifest, manifest_path)
        os.replace(temp_checksum, checksum_path)
        print(f"Created {archive.stat().st_size / 1048576:.1f} MiB; SHA256 {digest}")
        print(f"Manifest: {manifest_path}")
        print(f"Checksum: {checksum_path}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> None:
    home = Path.home()
    parser = argparse.ArgumentParser(description="Package selected book/course directories as ZIP files.")
    parser.add_argument("target", nargs="+", help="Directory relative to source")
    parser.add_argument("--source", type=Path, default=home / "Documents/backup/resources/books")
    parser.add_argument("--output", type=Path, default=home / "Documents/backup-archives/books")
    parser.add_argument("--force", action="store_true", help="Replace an existing archive atomically")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    source = args.source.expanduser().resolve(strict=True)
    if not source.is_dir():
        fail(f"Source is not a directory: {source}")
    output = args.output.expanduser().resolve()
    for target in args.target:
        pack_target(source, output, Path(target), args.force, args.dry_run)


if __name__ == "__main__":
    main()
