"""Retention worker. cleanup.sh owns the lock and configures restic."""

import argparse
import hashlib
import json
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

from _device import HOSTS, configure_auth, check_remote, event, local_device, openlist, scope, state_dir, target_id

ARCHIVE = re.compile(r"([a-z0-9]+)-([0-9]{8}T[0-9]{6}Z)-[A-Za-z0-9]{8}\.tar(\.sha256)?")
RCLONE = ["rclone", "--retries", "1", "--low-level-retries", "1", "--timeout", "120s"]


def inventory(location: Path | str, quiet=False) -> list[str]:
    if isinstance(location, Path):
        if location.is_symlink():
            raise ValueError("Unsafe export directory")
        try:
            paths = list(location.iterdir())
        except FileNotFoundError:
            return []
        entries = [(p.name, stat.S_ISREG(p.lstat().st_mode)) for p in paths]
    else:
        data = json.loads(subprocess.check_output([*RCLONE, "lsjson", "--", location],
                                                 stderr=subprocess.DEVNULL if quiet else None))
        entries = [(item["Path"], item["IsDir"] is False) for item in data]
    files = set()
    for name, regular in entries:
        match = ARCHIVE.fullmatch(name)
        if not match:
            continue
        if match[1] != local_device():
            raise ValueError("Foreign archive in device directory")
        datetime.strptime(match[2], "%Y%m%dT%H%M%SZ")
        if not regular or name in files:
            raise ValueError("Ambiguous archive entry")
        files.add(name)
    pairs = {name.removesuffix(".sha256") for name in files}
    if len(files) != 2 * len(pairs):
        raise ValueError("Incomplete archive pair")
    return sorted(pairs, reverse=True)


def restic(repo, *args, quiet=False):
    return subprocess.check_output(["restic", "--no-cache", "--repo", repo, *args],
                                   stderr=subprocess.DEVNULL if quiet else None)


def latest(repo, quiet=False, *, owned=False, allow_empty=False):
    snapshots = json.loads(restic(repo, "snapshots", "--json", quiet=quiet))
    if snapshots == []:
        if allow_empty:
            return None
        raise ValueError("Empty repository")
    if owned and any(HOSTS.get(s.get("hostname")) != local_device() for s in snapshots):
        raise ValueError("Foreign or unidentified snapshot in repository")
    snap = max(snapshots, key=lambda s: datetime.fromisoformat(s["time"]))
    if not re.fullmatch("[0-9a-f]{64}", snap["id"]):
        raise ValueError("Invalid snapshot id")
    return snap


def verify(location, name, expected=None, *, inspect_only=False):
    match = ARCHIVE.fullmatch(name)
    if not match or match[1] != local_device() or not name.endswith(".tar"):
        raise ValueError("Invalid or foreign archive")
    datetime.strptime(match[2], "%Y%m%dT%H%M%SZ")
    with tempfile.TemporaryDirectory(prefix="verify-restic-") as tmp:
        work = Path(tmp)
        if isinstance(location, str):
            for part in (name, name + ".sha256"):
                subprocess.run([*RCLONE, "copyto", "--", f"{location}/{part}", work / part], check=True)
            location = work
        archive = location / name
        with archive.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        if (location / (name + ".sha256")).read_bytes() != f"{digest}  {name}\n".encode():
            raise ValueError("Archive checksum mismatch")
        repo = work / "repo"
        repo.mkdir()
        with tarfile.open(archive, "r:") as bundle:
            for member in bundle:
                if not (member.isfile() or member.isdir()) or member.name.startswith("/") or ".." in Path(member.name).parts:
                    raise ValueError("Unsafe archive member")
                bundle.extract(member, repo, filter="data")
        if not (repo / "config").is_file():
            raise ValueError("Missing restic repository")
        snap = latest(repo, owned=True)
        if inspect_only:
            return snap
        restic(repo, "check", "--read-data")
        snapshot = snap["id"]
        if expected and snapshot != expected:
            raise ValueError("Newest archive does not contain the latest snapshot as its head")
        target = work / "restored"
        restic(repo, "restore", snapshot, "--target", target, "--verify")
        for component in ("apps", "extensions", "secrets"):
            path = target / component
            if path.is_symlink() or not path.is_dir():
                raise ValueError("Incomplete restore")
        if not any(not p.is_symlink() and p.is_file() for p in target.rglob("*")):
            raise ValueError("Empty restore")
        return snap


def cloud_event(stage, remote, name, snap):
    event(state_dir(), stage, snapshot=snap["id"], hostname=snap["hostname"],
          target=target_id(remote), archive=scope(name))


def publication():
    action, *args = sys.argv[1:]
    if action == "before-snapshot":
        local_device()
        latest(Path(args[0]), owned=True, allow_empty=True)
        return
    if action == "owner":
        snap = latest(Path(args[0]), owned=True)
    elif action == "inspect":
        archive = Path(args[0])
        snap = verify(archive.parent, archive.name, inspect_only=True)
    else:
        remote, name = args[:2]
        check_remote(remote)
        if action == "verify":
            if remote.startswith("alist:") and not openlist():
                raise ValueError("Explicit OpenList URL required")
            try:
                snap = verify(remote, name)
            except (OSError, ValueError, tarfile.TarError, subprocess.SubprocessError):
                event(state_dir(), "readback_failed", target=target_id(remote), archive=scope(name))
                raise
            cloud_event("readback_verified", remote, name, snap)
        else:
            snapshot, host = args[2:]
            if not re.fullmatch("[0-9a-f]{64}", snapshot) or HOSTS.get(host) != local_device():
                raise ValueError("Invalid upload evidence")
            cloud_event("upload_requested", remote, name, {"id": snapshot, "hostname": host})
        return
    print(snap["id"], snap["hostname"])


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("repo", type=Path)
    parser.add_argument("exports", type=Path)
    for key in ("last", "monthly", "local_count", "cloud_count"):
        parser.add_argument(key, type=int)
    parser.add_argument("--remote")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if min(args.last, args.local_count) < 1 or args.cloud_count < 2 or args.monthly < 0:
        parser.error("Invalid retention policy")
    local_device()
    current = latest(args.repo, owned=True)["id"]
    stores = [(args.exports, args.local_count)]
    if args.remote is not None:
        check_remote(args.remote)
        if args.remote.startswith("alist:") and not openlist():
            parser.error("Explicit OpenList URL required")
        stores.append((args.remote.rstrip("/"), args.cloud_count))

    plans = []
    for location, count in stores:
        names = inventory(location)
        if args.apply and len(names) < count:
            raise ValueError("Not enough complete archives to meet retention")
        plans.append((location, count, names))
        print("Local" if isinstance(location, Path) else "Cloud", "pairs:", len(names))
        for name in names[count:]:
            print("Would remove pair:", name)

    policy = ["forget", "--keep-last", str(args.last), "--keep-monthly", str(args.monthly)]
    if not args.apply:
        print(restic(args.repo, *policy, "--dry-run").decode())
        return

    # No mutation until every selected store passes, including remote readback.
    restic(args.repo, "check", "--read-data")
    for location, count, names in plans:
        # A valid local prefix alone cannot prove ownership of a deletion candidate.
        for name in names[count:]:
            verify(location, name, inspect_only=True)
        for i, name in enumerate(names[:count]):
            print("Verifying retained pair:", name, flush=True)
            snap = verify(location, name, current if i == 0 else None)
            if isinstance(location, str):
                cloud_event("readback_verified", location, name, snap)
    for location, _, names in plans:
        if inventory(location) != names:
            raise ValueError("Archive inventory changed")
    if latest(args.repo, owned=True)["id"] != current:
        raise ValueError("Snapshot changed")
    restic(args.repo, *policy, "--prune")
    for location, count, names in plans:
        for name in names[count:]:
            for part in (name, name + ".sha256"):
                if isinstance(location, Path):
                    (location / part).unlink()
                else:
                    subprocess.run([*RCLONE, "deletefile", "--", f"{location}/{part}"], check=True)


if __name__ == "__main__":
    try:
        if sys.argv[1:2] != ["uploaded"]:
            configure_auth()
        if len(sys.argv) > 1 and sys.argv[1] in ("before-snapshot", "owner", "inspect", "verify", "uploaded"):
            publication()
        else:
            main()
    except (OSError, ValueError, tarfile.TarError, subprocess.SubprocessError) as error:
        raise SystemExit(f"Retention stopped: {error}") from None
