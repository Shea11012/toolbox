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

PAYLOAD = {"magpie": "magpie.magpie-backup", "rime": "rime.tar.zst",
           "scriptcat": "scriptcat.tar.zst", "keepass": "Passwords.kdbx"}
TREES = {PAYLOAD["rime"]: "apps/rime", PAYLOAD["scriptcat"]: "extensions/ScriptCat"}
MAGPIE = PAYLOAD["magpie"]
PASSWORD = "magpie.password.age"
PAIR = {MAGPIE, PASSWORD}
SINGLE = {PAYLOAD["keepass"]: "secrets/keepassxc/Passwords.kdbx",
          MAGPIE: f"apps/magpie/{MAGPIE}", PASSWORD: f"apps/magpie/{PASSWORD}"}
MANIFEST = "manifest.json"
SINGLE_LIMIT = 1024 ** 3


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


def _publish(stage, dest):
    # Unlike rename(), Linux RENAME_NOREPLACE also refuses an empty directory
    # which appeared between preflight and publication.
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    if rename(-100, os.fsencode(stage), -100, os.fsencode(dest), 1):
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


def _unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def _manifest(run):
    safe(run)
    return _parse_manifest(run, read(run / MANIFEST, 4096), _device.local_device())


def _parse_manifest(run, raw, device):
    obj = json.loads(raw, object_pairs_hook=_unique)
    require(isinstance(obj, dict) and set(obj) == {"version", "device", "run", "created_at", "files"})
    require(type(obj["version"]) is int and obj["version"] in (1, 2))
    require(device in _device.DEVICES and obj["device"] == device)
    require(isinstance(obj["created_at"], str))
    created = datetime.fromisoformat(obj["created_at"])
    require(created.tzinfo == timezone.utc and created.isoformat() == obj["created_at"]
            and not created.microsecond and obj["run"] == run.name)
    require(re.fullmatch(f"{obj['device']}-{created:%Y%m%dT%H%M%SZ}-[a-f0-9]{{16}}", run.name))
    files = obj["files"]
    require(isinstance(files, dict) and files and files.keys() <= SINGLE.keys() | TREES.keys())
    # v1 can contain an old standalone export; v2 always requires the complete pair.
    if obj["version"] == 1:
        require(PASSWORD not in files)
    else:
        require(PAIR <= files.keys())
    require(all(isinstance(h, str) and re.fullmatch("[a-f0-9]{64}", h) for h in files.values()))
    require({p.name for p in run.iterdir()} == files.keys() | {MANIFEST})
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
    if name in TREES:
        return tree(root, TREES[name])
    return {SINGLE[name]: _payload(safe(root / SINGLE[name]))}


class RecordError(RuntimeError):
    """The run was published but not successfully recorded."""


def create(choices):
    from _app_record import record_run

    device, state = _device.local_device(), _state()
    require(choices and len(set(choices)) == len(choices))
    with _device.locked(state, "operation.lock"):
        parent = safe(state / "apps")
        parent.mkdir(mode=0o700, exist_ok=True)
        require(parent.stat().st_uid == os.getuid() and not parent.stat().st_mode & 0o077)
        created = datetime.now(timezone.utc).replace(microsecond=0)
        run = parent / f"{device}-{created:%Y%m%dT%H%M%SZ}-{secrets.token_hex(8)}"
        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            stage = Path(tmp) / run.name
            stage.mkdir(mode=0o700)
            expected, files = {}, {}
            for choice in choices:
                name = PAYLOAD[choice]
                path = stage / name
                if choice == "magpie":
                    from _magpie_backup import export_magpie
                    files[MAGPIE], envelope = export_magpie(path, SINGLE_LIMIT)
                    _write(stage / PASSWORD, envelope)
                    files[PASSWORD] = hashlib.sha256(envelope).hexdigest()
                    for member in PAIR:
                        expected[member] = {SINGLE[member]: files[member]}
                    continue
                source = _source(name)
                _write(path, pack(source) if name in TREES else source[SINGLE[name]])
                expected[name] = hashes(source)
                del source
                files[name] = hashlib.sha256(_payload(path)).hexdigest()
            manifest = dict(version=2 if MAGPIE in files else 1, device=device, run=run.name,
                            created_at=created.isoformat(), files=files)
            _write(stage / MANIFEST, json.dumps(manifest, indent=2).encode() + b"\n")
            require(_manifest(stage) == manifest)
            require(_recover(stage, manifest, Path(tmp) / "check") == expected)
            for name in files:
                if name not in PAIR:
                    require(hashes(_source(name)) == expected[name])
            _publish(stage, run)
        try:
            record_run(run, manifest)
        except Exception as error:
            raise RecordError(run.name) from error
        return run


def _destination(run, dest):
    dest = safe(dest)
    require(dest.parent.is_dir() and not os.path.lexists(dest))
    for root in (safe(run), _device.SOURCE.resolve(), _state()):
        require(not dest.is_relative_to(root))
    return dest


def restore(run: Path, dest: Path):
    dest = _destination(run, dest)
    with _device.locked(_state(), "operation.lock"):
        manifest = verify(run)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            stage = Path(tmp) / "offline"
            stage.mkdir(mode=0o700)
            _recover(run, manifest, stage)
            require(_manifest(run) == manifest)
            _publish(stage, dest)


def _magpie_run(run, source_device, *, trusted_digest=None):
    from _magpie_backup import decrypt_line, native_restore

    _device.local_device()  # Source selection never overrides the running device.
    run = safe(run)
    raw = read(run / MANIFEST, 4096)
    if trusted_digest is not None:
        # Anyone with the public recipients can construct a new pair. For import,
        # compare with independent creation evidence, not a downloaded checksum.
        require(hashlib.sha256(raw).hexdigest() == trusted_digest)
    manifest = _parse_manifest(run, raw, source_device)
    require(manifest["version"] == 2)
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
        if args.apply:
            print(create(args.choices))
        else:
            names = [PAYLOAD[key] for key in args.choices]
            if MAGPIE in names:
                names.append(PASSWORD)
            print("Preview:", _device.local_device(), *names)
    elif args.command == "check-magpie":
        _magpie_run(args.run, args.source_device)
        print("Verified run and decrypted matching Magpie envelope; no import performed")
    elif args.command == "import-magpie":
        _magpie_run(args.run, args.source_device, trusted_digest=args.manifest_sha256)
        print("Magpie import complete")
    elif args.command == "verify":
        print("Verified:", verify(args.run)["run"])
    elif args.apply:
        restore(args.run, args.dest)
        print("Offline restore complete")
    else:
        _destination(args.run, args.dest)
        print("Preview: offline restore of", *verify(args.run)["files"])


if __name__ == "__main__":
    try:
        main()
    except RecordError as error:
        raise SystemExit(f"Published {error}; recording failed") from None
    except Exception:
        raise SystemExit("App backup operation failed; check selection, paths and integrity") from None
