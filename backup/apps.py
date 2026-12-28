#!/usr/bin/env python3
"""Local app backups, isolated file recovery and separately authorized Magpie import."""

import argparse
import ctypes
import hashlib
import json
import os
import re
import secrets
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import _device
from _app_pack import LIMIT, hashes, pack, read, require, safe, tree, unpack

# Keep the original import surface for callers of apps.py.
from _app_batch import (MAGPIE, MANIFEST, MANIFEST_LIMIT, PAIR, PASSWORD, PAYLOAD, RIME_IDS,
                        RIME_REMOTE, SINGLE, SINGLE_LIMIT, TREES, cloud_path, event_version,
                        decode_manifest as _decode_manifest, new_manifest, single_app, unique as _unique)


def rime_sync():
    """Accept only the flat scalar subset used by Rime's installation.yaml."""
    config = safe(Path.home() / ".local/share/fcitx5/rime/installation.yaml")
    fields = {}
    for line in read(config, 65536).decode("utf-8-sig").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = re.fullmatch(
            r'''([a-zA-Z_][a-zA-Z_0-9]*): +(?:"([^"\\]*)"|'([^']*)'|([a-zA-Z0-9_./+-]+))(?: +#.*)? *''', line)
        require(match and match[1] not in fields)
        fields[match[1]] = next(value for value in match.groups()[1:] if value is not None)
    root = safe(_device.SOURCE / TREES[PAYLOAD["rime"]])
    require(fields.get("sync_dir") in (str(root), str(root) + "/") and root.is_dir())
    require(fields.get("installation_id") == RIME_IDS[_device.local_device()])
    return root, fields["installation_id"]


def _write(path, data):
    # mkdir(parents=True) would use default permissions for intermediates.
    missing = []
    for parent in path.parents:
        if parent.exists():
            require(not parent.is_symlink() and parent.is_dir())
            break
        missing.append(parent)
    for parent in reversed(missing):
        parent.mkdir(mode=0o700)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(data)


def _publish(stage, dest, *, exchange=False):
    # Linux RENAME_NOREPLACE (1) refuses even an empty directory that appeared
    # after preflight. RENAME_EXCHANGE (2) keeps both trees for Rime upgrades.
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    if rename(-100, os.fsencode(stage), -100, os.fsencode(dest), 2 if exchange else 1):
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


def _manifest(run):
    safe(run)
    return _parse_manifest(run, read(run / MANIFEST, MANIFEST_LIMIT), _device.local_device())


def _parse_manifest(run, raw, device):
    obj = _decode_manifest(run, raw, device)
    require({p.name for p in run.iterdir()} == obj["files"].keys() | {MANIFEST})
    return obj


def _payload(path, digest=None):
    limit = 2 * LIMIT if path.name in TREES else SINGLE_LIMIT
    data = read(path, 16 * 1024 if path.name == PASSWORD else limit)
    require(data)
    if digest is not None:
        require(hashlib.sha256(data).hexdigest() == digest)
    return data


def _recover(run, manifest, dest=None):
    expected = {}
    for name, digest in manifest["files"].items():
        data = _payload(run / name, digest)
        if manifest["version"] == 4:
            require(len(data) == manifest["size_bytes"])
            files = unpack(data, TREES[name] + "/" + manifest["installation_id"])
        else:
            files = unpack(data, TREES[name]) if name in TREES else {SINGLE[name]: data}
        expected[name] = hashes(files)
        if dest is not None:
            for relative, content in files.items():
                _write(dest / relative, content)
            del content
        del files, data
    if dest is not None:
        actual = {p.relative_to(dest).as_posix(): hashlib.sha256(read(p, SINGLE_LIMIT)).hexdigest()
                  for p in dest.rglob("*") if p.is_symlink() or not p.is_dir()}
        require(actual == {p: h for group in expected.values() for p, h in group.items()})
    return expected


def verify(run: Path) -> dict:
    manifest = _manifest(run)
    _recover(run, manifest)
    return manifest


def _state():
    state = safe(_device.state_dir())
    require(not state.is_relative_to(_device.SOURCE.resolve()))
    require(state.name not in _device.HOSTS or state.name == _device.local_device())
    return state


def _source(name):
    root = _device.SOURCE.absolute()
    if name == PAYLOAD["rime"]:
        sync, local_id = rime_sync()
        return tree(root, (sync / local_id).relative_to(root).as_posix())
    if name in TREES:
        return tree(root, TREES[name])
    return {SINGLE[name]: _payload(safe(root / SINGLE[name]))}


class RecordError(RuntimeError):
    """The run was published but not successfully recorded."""


def create(choices):
    from _app_record import record_run

    device, state = _device.local_device(), _state()
    require(len(choices) == 1)
    choice, = choices
    with _device.locked(state, "operation.lock"):
        parent = safe(state / "apps")
        parent.mkdir(mode=0o700, exist_ok=True)
        require(parent.stat().st_uid == os.getuid() and not parent.stat().st_mode & 0o077)
        created = datetime.now(timezone.utc).replace(microsecond=0)
        run = parent / f"{device}-{created:%Y%m%dT%H%M%SZ}-{secrets.token_hex(8)}"
        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            stage = Path(tmp) / run.name
            stage.mkdir(mode=0o700)
            name = PAYLOAD[choice]
            path = stage / name
            if choice == "magpie":
                from _magpie_backup import export_magpie
                digest, envelope = export_magpie(path, SINGLE_LIMIT)
                _write(stage / PASSWORD, envelope)
                files = {MAGPIE: digest, PASSWORD: hashlib.sha256(envelope).hexdigest()}
                expected = {member: {SINGLE[member]: files[member]} for member in PAIR}
            else:
                source = _source(name)
                _write(path, pack(source) if name in TREES else source[SINGLE[name]])
                expected = {name: hashes(source)}
                del source
                files = {name: hashlib.sha256(_payload(path)).hexdigest()}
            manifest = new_manifest(device, run.name, created, files,
                                    rime_size=path.stat().st_size if choice == "rime" else None)
            _write(stage / MANIFEST, json.dumps(manifest, indent=2).encode() + b"\n")
            require(_manifest(stage) == manifest)
            require(_recover(stage, manifest, Path(tmp) / "check") == expected)
            if choice != "magpie":
                require(hashes(_source(name)) == expected[name])
            _publish(stage, run)
        try:
            record_run(run, manifest)
        except (Exception, SystemExit) as error:
            raise RecordError(run) from error
        return run


def _destination(run, dest):
    dest = safe(dest)
    require(dest.parent.is_dir() and not os.path.lexists(dest))
    for root in (safe(run), _device.SOURCE.resolve(), _state()):
        require(not dest.is_relative_to(root))
    return dest


def _restore_manifest(run, source_device, trusted_digest):
    if source_device is None and trusted_digest is None:
        return _manifest(run)
    # The directory name supplies the full original run, not the cloud basename.
    _device.local_device()
    raw = read(safe(run) / MANIFEST, MANIFEST_LIMIT)
    require(hashlib.sha256(raw).hexdigest() == trusted_digest)
    manifest = _parse_manifest(run, raw, source_device)
    require(manifest["version"] == 5)
    return manifest


def restore(run: Path, dest: Path, *, source_device=None, trusted_digest=None):
    dest = _destination(run, dest)
    with _device.locked(_state(), "operation.lock"):
        manifest = _restore_manifest(run, source_device, trusted_digest)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            stage = Path(tmp) / "offline"
            stage.mkdir(mode=0o700)
            _recover(run, manifest, stage)
            require(_restore_manifest(run, source_device, trusted_digest) == manifest)
            _publish(stage, dest)


def _magpie_run(run, source_device, *, trusted_digest=None):
    from _magpie_backup import decrypt_line, native_restore

    _device.local_device()  # Source selection never overrides the running device.
    run = safe(run)
    raw = read(run / MANIFEST, MANIFEST_LIMIT)
    if trusted_digest is not None:
        # Anyone with the public recipients can construct a new pair. For import,
        # compare with independent creation evidence, not a downloaded checksum.
        require(hashlib.sha256(raw).hexdigest() == trusted_digest)
    manifest = _parse_manifest(run, raw, source_device)
    require(manifest["version"] in (2, 3, 5) and PAIR <= manifest["files"].keys())
    _recover(run, manifest)
    files = manifest["files"]
    envelope = _payload(run / PASSWORD, files[PASSWORD])
    line = decrypt_line(envelope, run.name, files[MAGPIE])
    if trusted_digest is None:
        return
    state = _state()
    with _device.locked(state, "operation.lock"), tempfile.TemporaryDirectory(dir=state) as tmp:
        # Never give Magpie a mutable path in the incoming run.
        staged = Path(tmp) / MAGPIE
        _write(staged, _payload(run / MAGPIE, files[MAGPIE]))
        native_restore(staged, line)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("create", allow_abbrev=False)
    backup.add_argument("choices", nargs="+", choices=PAYLOAD)
    backup.add_argument("--apply", action="store_true")
    commands.add_parser("verify").add_argument("run", type=Path)
    recovery = commands.add_parser("restore", allow_abbrev=False)
    recovery.add_argument("run", type=Path)
    recovery.add_argument("dest", type=Path)
    recovery.add_argument("--source-device", choices=_device.DEVICES, help="v5 source; run must have its full original name")
    recovery.add_argument("--manifest-sha256", help="Independent digest from the source apps_created record")
    recovery.add_argument("--apply", action="store_true")
    check = commands.add_parser("check-magpie", allow_abbrev=False, help="Verify run and decrypt envelope only")
    apply = commands.add_parser("import-magpie", allow_abbrev=False, help="Import into the local Magpie installation")
    for command in (check, apply):
        command.add_argument("run", type=Path)
        command.add_argument("--source-device", choices=_device.DEVICES, required=True)
    apply.add_argument("--manifest-sha256", required=True, help="Trusted digest from the source apps_created record")
    apply.add_argument("--apply", required=True, action="store_true", help="Authorize changes to live Magpie data")
    args = parser.parse_args(argv)
    if args.command == "create":
        if len(set(args.choices)) != len(args.choices):
            parser.error("Select each app only once")
        for choice in args.choices:
            if args.apply:
                try:
                    run = create([choice])
                except RecordError as error:
                    print(error, flush=True)  # Published, but not safe to assume recorded.
                    raise
                print(run, flush=True)
            else:
                names = sorted(PAIR) if choice == "magpie" else [PAYLOAD[choice]]
                print("Preview:", _device.local_device(), choice, *names, MANIFEST)
    elif args.command == "check-magpie":
        _magpie_run(args.run, args.source_device)
        print("Verified run and decrypted matching Magpie envelope; no import performed")
    elif args.command == "import-magpie":
        _magpie_run(args.run, args.source_device, trusted_digest=args.manifest_sha256)
        print("Magpie import complete")
    elif args.command == "verify":
        print("Verified:", verify(args.run)["run"])
    elif (args.source_device is None) != (args.manifest_sha256 is None):
        parser.error("Supply both --source-device and --manifest-sha256 for v5 recovery")
    elif args.apply:
        restore(args.run, args.dest, source_device=args.source_device, trusted_digest=args.manifest_sha256)
        print("Offline restore complete")
    else:
        _destination(args.run, args.dest)
        manifest = _restore_manifest(args.run, args.source_device, args.manifest_sha256)
        _recover(args.run, manifest)
        print("Preview: offline restore of", manifest["run"], *manifest["files"])


if __name__ == "__main__":
    try:
        main()
    except RecordError as error:
        raise SystemExit(f"Published {error}; recording failed") from None
    except Exception:
        raise SystemExit("App backup operation failed; check selection, paths and integrity") from None
