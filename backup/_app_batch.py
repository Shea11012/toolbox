"""Application batch formats and cloud layout. No local state or archive I/O."""

import json
import re
from datetime import datetime, timezone

from _app_pack import LIMIT, require
from _device import DEVICES

PAYLOAD = {"magpie": "magpie.magpie-backup", "rime": "rime.tar.zst",
           "scriptcat": "scriptcat.tar.zst", "keepass": "Passwords.kdbx"}
TREES = {PAYLOAD["rime"]: "apps/rime", PAYLOAD["scriptcat"]: "extensions/ScriptCat"}
MAGPIE = PAYLOAD["magpie"]
PASSWORD = "magpie.password.age"
PAIR = {MAGPIE, PASSWORD}
SINGLE = {PAYLOAD["keepass"]: "secrets/keepassxc/Passwords.kdbx",
          MAGPIE: f"apps/magpie/{MAGPIE}", PASSWORD: f"apps/magpie/{PASSWORD}"}
MANIFEST = "manifest.json"
MANIFEST_LIMIT = 4096
SINGLE_LIMIT = 1024 ** 3
RIME_IDS = {"myarch": "archlinux", "y7000p": "y7000p"}
CLOUD_ROOT = "alist:/baidu/backup/apps"
RIME_REMOTE = f"{CLOUD_ROOT}/rime"
VERSION = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{16}")
VERSIONS = (1, 2, 3, 4, 5)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def check_run(device, name, created=None):
    stamp = f"{created:%Y%m%dT%H%M%SZ}-[0-9a-f]{{16}}" if created is not None else VERSION.pattern
    require(re.fullmatch(f"{device}-{stamp}", name))


def rime_root(device):
    return f"{RIME_REMOTE}/{device}"


def new_manifest(device, run, created, files, rime_size=None):
    obj = dict(version=5, device=device, run=run, created_at=created.isoformat(), files=files)
    if rime_size is not None:
        obj.update(version=4, installation_id=RIME_IDS[device], size_bytes=rime_size)
    return obj


def decode_manifest(run, raw, device):
    obj = json.loads(raw, object_pairs_hook=unique)
    require(isinstance(obj, dict))
    version = obj.get("version")
    require(type(version) is int and version in VERSIONS)
    keys = {"version", "device", "run", "created_at", "files"}
    if version == 4:
        keys.update(("installation_id", "size_bytes"))
    require(set(obj) == keys)
    require(device in DEVICES and obj["device"] == device)
    require(isinstance(obj["created_at"], str))
    created = datetime.fromisoformat(obj["created_at"])
    require(created.tzinfo == timezone.utc and created.isoformat() == obj["created_at"]
            and not created.microsecond and obj["run"] == run.name)
    check_run(device, run.name, created)
    files = obj["files"]
    require(isinstance(files, dict) and files and files.keys() <= SINGLE.keys() | TREES.keys())
    # v1 can contain an old standalone export; v2 always requires the complete pair.
    if obj["version"] == 1:
        require(PASSWORD not in files)
    elif obj["version"] == 2:
        require(PAIR <= files.keys())
    else:
        app = single_app(files)
        if version == 5:
            require(app != "rime" and created <= datetime.now(timezone.utc))
        if version == 4:
            require(app == "rime" and obj["installation_id"] == RIME_IDS[device])
            require(type(obj["size_bytes"]) is int and 0 < obj["size_bytes"] <= 2 * LIMIT)
            require(created <= datetime.now(timezone.utc))
    require(all(isinstance(h, str) and re.fullmatch("[a-f0-9]{64}", h) for h in files.values()))
    return obj


def single_app(files):
    names = set(files)
    for app, name in PAYLOAD.items():
        if names == (PAIR if app == "magpie" else {name}):
            return app
    raise ValueError("Expected exactly one complete application")


def event_version(event):
    # Original history predates the version field; only v2 included the envelope.
    version = event.get("manifest_version", 2 if PASSWORD in event["files"] else 1)
    require(type(version) is int and version in VERSIONS)
    return version


def cloud_path(device, run, files, version):
    """Return (target root, directory) for a validated manifest or creation event."""
    if version in (1, 2):
        return f"{CLOUD_ROOT}/{device}", run
    app = single_app(files)
    if version == 4:
        require(app == "rime" and device in RIME_IDS)
        return rime_root(device), run.removeprefix(device + "-")
    if version == 5:
        require(app != "rime" and device in DEVICES and run.startswith(device + "-"))
        return f"{CLOUD_ROOT}/{app}", run.removeprefix(device + "-")
    require(version == 3)
    if app == "rime":
        if device != "myarch":
            return None, None  # Local-only snapshot, not evidence of a shared backup.
        root = RIME_REMOTE
    else:
        root = f"{CLOUD_ROOT}/{device}/{app}"
    return root, run.removeprefix(device + "-")
