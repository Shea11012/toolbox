"""Shared ZIP manifest and integrity checks."""

import hashlib
import sys
import zipfile
from pathlib import Path

STORED_SUFFIXES = {
    ".pdf", ".epub", ".png", ".jpg", ".jpeg", ".webp", ".mp4", ".zip",
    ".gz", ".bz2", ".xz", ".7z", ".rar", ".zst", ".mp3", ".m4a", ".ogg", ".flac",
}


def fail(message: str) -> "None":
    print(f"Error: {message}", file=sys.stderr)
    raise SystemExit(1)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def build_manifest(root_name: str, files: list[tuple[Path, str]]) -> bytes:
    lines = ["path\tbytes\tsha256\n"]
    for path, relative in files:
        info = path.stat()
        lines.append(f"{root_name}/{relative}\t{info.st_size}\t{sha256_file(path)}\n")
    return "".join(lines).encode("utf-8")


def compress_type(path: Path) -> tuple[int, int | None]:
    if path.suffix.lower() in STORED_SUFFIXES:
        return zipfile.ZIP_STORED, None
    return zipfile.ZIP_DEFLATED, 6


def verify_archive(archive: Path, root_name: str, manifest: bytes, files: list[tuple[Path, str]]) -> None:
    with zipfile.ZipFile(archive) as bundle:
        expected = {f"{root_name}/{relative}" for _, relative in files} | {"MANIFEST.tsv"}
        if len(bundle.namelist()) != len(expected) or set(bundle.namelist()) != expected:
            fail("Unexpected ZIP members")
        if bundle.read("MANIFEST.tsv") != manifest:
            fail("Embedded manifest differs from sidecar manifest")
        for source, relative in files:
            name = f"{root_name}/{relative}"
            with bundle.open(name) as packed:
                digest = hashlib.sha256()
                for block in iter(lambda: packed.read(1024 * 1024), b""):
                    digest.update(block)
                if digest.hexdigest() != sha256_file(source):
                    fail(f"Packed content differs from source: {name}")
