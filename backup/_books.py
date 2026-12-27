"""Shared ZIP manifest and integrity checks."""

import hashlib
import stat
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


def matches_archive(archive, manifest, members):
    with zipfile.ZipFile(archive) as bundle:
        expected = set(members) | {"MANIFEST.tsv"}
        if len(bundle.namelist()) != len(expected) or set(bundle.namelist()) != expected:
            return False
        for entry in bundle.infolist():
            mode = entry.external_attr >> 16
            if stat.S_IFMT(mode) and not stat.S_ISREG(mode):
                return False
            if entry.filename == "MANIFEST.tsv":
                if entry.file_size != len(manifest) or bundle.read(entry) != manifest:
                    return False
            else:
                size, digest = members[entry.filename]
                with bundle.open(entry) as packed:
                    if size != entry.file_size or hashlib.file_digest(packed, "sha256").hexdigest() != digest:
                        return False
        return True


def verify_archive(archive: Path, root_name: str, manifest: bytes, files: list[tuple[Path, str]]) -> None:
    members = {f"{root_name}/{rel}": (path.stat().st_size, sha256_file(path)) for path, rel in files}
    if not matches_archive(archive, manifest, members):
        fail("Unexpected ZIP members, manifest or content")
