"""Bounded, regular-file-only tar.zst for the two application trees."""

import ctypes as ct
import hashlib
import io
import json
import os
import stat
import tarfile

LIMIT = 128 * 1024 * 1024
MAX_FILES = 20000


def require(condition):
    if not condition:
        raise ValueError("Unsafe, inconsistent or oversized app backup")


def safe(path):
    path = path.absolute()
    require(".." not in path.parts and path.resolve() == path)
    return path


def private(path, directory=False):
    info = path.lstat()
    require(info.st_uid == os.getuid() and not info.st_mode & 0o077)
    if directory:
        require(stat.S_ISDIR(info.st_mode))
    else:
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    return info


def read(path, limit):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= limit)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        require(os.path.samestat(info, os.fstat(stream.fileno())))
        data = stream.read(info.st_size + 1)
    end = path.lstat()
    require(os.path.samestat(info, end) and info.st_ctime_ns == end.st_ctime_ns
            and len(data) == info.st_size)
    return data


def check_name(name):
    require(len(name.encode()) < 4096 and name.count("/") < 128
            and name.isprintable() and "\\" not in name and ":" not in name
            and all(part not in ("", ".", "..") and len(part.encode()) <= 255 for part in name.split("/")))


def name_parents(name):
    while "/" in name:
        name = name.rsplit("/", 1)[0]
        yield name


def tree(root, prefix, *, allow_empty=False, reject_empty_dirs=False):
    files = {}
    remaining = LIMIT

    def visit(folder):
        nonlocal remaining
        require(stat.S_ISDIR(folder.lstat().st_mode))
        for item in folder.iterdir():
            name = item.relative_to(root).as_posix()
            check_name(name)
            if stat.S_ISDIR(item.lstat().st_mode):
                before = len(files)
                visit(item)
                require(not reject_empty_dirs or len(files) > before)
            else:
                require(len(files) < MAX_FILES)
                files[name] = read(item, remaining)
                remaining -= len(files[name])

    visit(safe(root / prefix))
    require(files or allow_empty)
    return files


def hashes(files):
    return {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}


def _tar(files):
    # Commit to the complete path/hash inventory without adding a recovered file.
    inventory = json.dumps(hashes(files), sort_keys=True).encode()
    headers = {"toolbox.files": hashlib.sha256(inventory).hexdigest()}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT, pax_headers=headers) as archive:
        for name, data in sorted(files.items()):
            info = tarfile.TarInfo(name)
            info.mode, info.size = 0o600, len(data)
            archive.addfile(info, io.BytesIO(data))
            require(buf.tell() <= LIMIT)
    require(buf.tell() <= LIMIT)
    return buf.getvalue()


# Python 3.12 has no compression.zstd. Use libzstd's single-frame API so even
# read-only verification needs neither a subprocess nor a temporary tar file.
def _zstd():
    lib = ct.CDLL("libzstd.so.1")
    buffer = (ct.c_void_p, ct.c_size_t)
    lib.ZSTD_compressBound.argtypes = (ct.c_size_t,)
    lib.ZSTD_compressBound.restype = ct.c_size_t
    lib.ZSTD_compress.argtypes = (*buffer, *buffer, ct.c_int)
    lib.ZSTD_compress.restype = ct.c_size_t
    lib.ZSTD_findFrameCompressedSize.argtypes = buffer
    lib.ZSTD_findFrameCompressedSize.restype = ct.c_size_t
    lib.ZSTD_getFrameContentSize.argtypes = buffer
    lib.ZSTD_getFrameContentSize.restype = ct.c_ulonglong
    lib.ZSTD_decompress.argtypes = buffer * 2
    lib.ZSTD_decompress.restype = ct.c_size_t
    return lib


def pack(files):
    raw = _tar(files)
    lib = _zstd()
    out = ct.create_string_buffer(lib.ZSTD_compressBound(len(raw)))
    size = lib.ZSTD_compress(out, len(out), raw, len(raw), 3)
    require(0 < size <= len(out))
    return out[:size]


def unpack(data, prefix):
    lib = _zstd()
    require(lib.ZSTD_findFrameCompressedSize(data, len(data)) == len(data))
    size = lib.ZSTD_getFrameContentSize(data, len(data))
    require(0 < size <= LIMIT)
    out = ct.create_string_buffer(size)
    require(lib.ZSTD_decompress(out, size, data, len(data)) == size)
    raw = out.raw
    del out
    files = {}
    remaining = size
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for member in archive:
            name = member.name
            check_name(name)
            require(name.startswith(prefix + "/") and name not in files and len(files) < MAX_FILES)
            require(not any(parent in files for parent in name_parents(name)))
            require(member.type == tarfile.REGTYPE and member.sparse is None
                    and not member.linkname and 0 <= member.size <= remaining)
            remaining -= member.size
            start = member.offset_data
            files[name] = raw[start:start + member.size]
    # Only accept our canonical format, including PAX metadata, padding and EOF.
    # This also rejects hidden entries following an early tar end marker.
    require(files and _tar(files) == raw)
    return files
