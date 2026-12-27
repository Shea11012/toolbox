"""Local-only integration tests: ephemeral HOME, restic repo and rclone alias."""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import retention

HERE = Path(__file__).resolve().parent


class Backup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "sitecustomize.py").write_text(
            "import os, socket\nsocket.gethostname = lambda: os.environ['FIXTURE_HOST']\n")
        self.source = root / "Documents/backup"
        self.exports = root / "state/exports"
        self.cloud = root / "remote/baidu/backup"
        self.repo = root / "repo"
        self.env = {
            "PYTHONPATH": str(root), "FIXTURE_HOST": "myarch",
            "PATH": os.defpath, "HOME": str(root), "TMPDIR": str(root), "PYTHONDONTWRITEBYTECODE": "1",
            "BACKUP_SOURCE_ROOT": str(self.source), "BACKUP_STATE_DIR": str(root / "state"),
            "BACKUP_REPOSITORY": str(self.repo), "RESTIC_PASSWORD": "fixture-only",
            "RCLONE_CONFIG": os.devnull, "RCLONE_CONFIG_ALIST_TYPE": "alias",
            "RCLONE_CONFIG_ALIST_REMOTE": str(root / "remote"),
        }
        for folder in ("apps", "secrets", "extensions", "notes", "resources/books"):
            (self.source / folder).mkdir(parents=True)
        for name in ("apps/a", "extensions/b", "secrets/private-name", "notes/n.md"):
            (self.source / name).write_text("private-value")

    def cmd(self, *args, fail=False):
        result = subprocess.run(args, check=False, cwd=HERE, env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, not fail, result.stdout + result.stderr)
        return result.stdout

    def test_device_and_evidence(self):
        self.env.pop("BACKUP_REPOSITORY")
        root = Path(self.env["HOME"])
        self.env.pop("RESTIC_PASSWORD")
        password = root / ".envs/restic-password.txt"
        password.parent.mkdir()
        password.write_text("fixture-only")
        password.chmod(0o600)
        self.cmd("./snapshot.sh", "--init")
        self.cmd("./publish.sh", "--dry-run")
        archive, = self.exports.glob("myarch-*.tar")
        # Simulated devices share a fixture tree, not their root reports.
        (self.source / "backup-record.md").unlink()
        self.env["FIXTURE_HOST"] = "y7000p"
        self.cmd("./snapshot.sh", "--init")
        self.assertTrue((root / ".local/share/restic/y7000p/config").exists())
        self.cmd("./publish.sh", "--dry-run")
        laptop, = (root / "state/y7000p/exports").glob("y7000p-*.tar")
        self.cmd("./upload.py", "notes", "--apply", fail=True)
        self.cmd("./upload.py", "resources", "--apply", fail=True)
        self.cmd("./publish.sh", fail=True)
        self.cmd("./record.py", "--cloud", fail=True)
        self.env["RCLONE_CONFIG_ALIST_URL"] = "https://fixture.invalid/dav"
        self.cmd("./publish.sh", "--archive", archive, fail=True)
        self.cmd("./publish.sh", "--remote", "alist:/baidu/backup/restic/myarch", fail=True)
        self.assertFalse(self.cloud.exists())
        renamed = root / laptop.name
        shutil.copyfile(archive, renamed)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        (root / (renamed.name + ".sha256")).write_text(f"{digest}  {renamed.name}\n")
        self.cmd("./publish.sh", "--archive", renamed, fail=True)
        self.assertFalse(self.cloud.exists())
        self.cmd("./publish.sh", "--archive", laptop)
        remote = self.cloud / "restic/y7000p" / laptop.name
        self.assertTrue(remote.is_file())
        self.cmd("./record.py", "--cloud")
        record = self.source / "backup-record.md"
        text = record.read_text()
        for token in ("检查时间", "本机：y7000p", "hostname）：y7000p", "变更来源：未知",
                      "上传请求：已完成", "回读恢复验证：未验证"):
            self.assertIn(token, text)
        remote.write_bytes(b"corrupt")
        self.cmd("./publish.sh", "--verify", laptop.name, fail=True)
        self.assertIn("未验证", record.read_text())
        shutil.copyfile(laptop, remote)
        self.cmd("./publish.sh", "--verify", laptop.name)
        self.assertIn("回读恢复验证：已通过", record.read_text())
        remote.write_bytes(b"corrupt again")
        self.cmd("./publish.sh", "--verify", laptop.name, fail=True)
        self.assertIn("未验证", record.read_text())
        for filename in ("state/history-myarch.jsonl", "state/y7000p/history-y7000p.jsonl"):
            path = root / filename
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("private", path.read_text())
            self.assertNotIn(str(root), path.read_text())
            self.assertEqual({e["device"] for e in map(json.loads, path.read_text().splitlines())},
                             {path.stem.removeprefix("history-")})
        self.env["BACKUP_CLOUD_DIR"] = "alist:/baidu/backup/restic/myarch"
        self.cmd("./cleanup.sh", "--cloud", "--apply", fail=True)
        self.env.pop("BACKUP_CLOUD_DIR")
        foreign = root / "other"
        shutil.copytree(root / ".local/share/restic/myarch", foreign)
        self.env["BACKUP_REPOSITORY"] = str(foreign)
        self.cmd("./record.py", "--legacy-restic")
        self.assertIn("hostname）：myarch", record.read_text())
        self.cmd("./publish.sh", "--dry-run", fail=True)
        self.cmd("./cleanup.sh", fail=True)
        self.cmd("./snapshot.sh", fail=True)
        self.env["FIXTURE_HOST"] = "unknown"
        self.env["BACKUP_DEVICE"] = "myarch"
        self.cmd("./publish.sh", "--archive", archive, fail=True)
        self.cmd("./cleanup.sh", "--apply", fail=True)
        self.cmd("./upload.py", "--apply", fail=True)

    def test_migration(self):
        root = Path(self.env["HOME"])
        state = root / "state"
        state.mkdir()
        old_dir = "/home/mxy/.local/opt/personal-backup"
        args = ["python3", "-B", "compare.py"]
        migrate = [*args, "--migrate-baselines-from", old_dir]
        legacy = {}
        for keepass in (False, True):
            key = hashlib.sha256(f"{self.source}\0{old_dir}{keepass}".encode()).hexdigest()[:16]
            path = state / f"baseline-y7000p-{key}.json"
            raw = json.dumps(dict(version=1, device="myarch", keepass=keepass,
                                  checked_at="2026-01-01T00:00:00+08:00", files={"a" * 64: "b" * 64})).encode()
            path.write_bytes(raw)
            legacy[path] = raw
        path.write_bytes(b"{}")
        self.cmd(*migrate, fail=True)
        self.assertEqual(set(state.iterdir()), set(legacy))
        path.write_bytes(raw)
        fake = root / "hc"
        fake.write_text('#!/bin/sh\nshift 5\nexport FIXTURE_HOST=y7000p\nexec "$@"\n')
        fake.chmod(0o700)
        self.env["PATH"] = str(root) + ":" + os.defpath
        self.assertTrue(json.loads(self.cmd(*args, "--peer-dir", old_dir))["first"])
        self.assertEqual(set(state.iterdir()), set(legacy))
        with patch.dict(self.env, PATH="/nonexistent"):
            self.cmd("/usr/bin/python3", *migrate[1:])
        copies = {p: p.read_bytes() for p in state.iterdir() if p not in legacy}
        self.assertCountEqual(copies.values(), legacy.values())
        before = {p: p.stat().st_mtime_ns for p in state.iterdir()}
        self.cmd(*migrate)
        for flags in ([], ["--keepass"]):
            result = json.loads(self.cmd(*args, "--peer-dir", "/new", *flags))
            self.assertFalse(result["first"])
            self.assertEqual(result["changes"]["\u53CC\u7AEF\u540C\u53D8"], 4)
        other = root / "other-source"
        shutil.copytree(self.source, other)
        with patch.dict(self.env, BACKUP_SOURCE_ROOT=str(other)):
            self.assertTrue(json.loads(self.cmd(*args))["first"])
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in state.iterdir()})
        conflict, = [p for p, v in copies.items() if json.loads(v)["keepass"]]
        conflict.write_bytes(copies[conflict].replace(b"2026", b"2025"))
        self.cmd(*migrate, fail=True)
        self.assertIn(b"2025", conflict.read_bytes())
        self.assertEqual(legacy, {p: p.read_bytes() for p in legacy})

    def test_compare(self):
        root = Path(self.env["HOME"])
        other = root / "peer"
        shutil.copytree(self.source, other)
        fake = root / "hc"
        fake.write_text('#!/bin/sh\n[ "$1 $2 $3 $4" = "exec --on y7000p --cwd" ] || exit 2\n'
                        'cd "$5" || exit 2\nshift 5\nexport FIXTURE_HOST=y7000p BACKUP_SOURCE_ROOT="$HOME/peer"\n'
                        'exec "$@"\n')
        fake.chmod(0o700)
        self.env["PATH"] = str(root) + ":" + os.defpath
        for name in ("apps/Rime/sync/own", "apps/id_ed25519", "notes/p.key", "resources/books/book",
                     "secrets/key", "secrets/keepassxc/Passwords.kdbx", "backup-record.md"):
            path = other / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("private")
        args = ["python3", "-B", "compare.py"]
        self.assertTrue(json.loads(self.cmd(*args))["first"])
        self.assertFalse((root / "state").exists())
        self.cmd(*args, "--keepass", "--save-baseline", fail=True)
        self.cmd(*args, "--save-baseline")
        baseline, = (root / "state").glob("baseline-*.json")
        before = baseline.read_bytes()
        self.assertNotIn(b"private", before)
        (self.source / "apps/a").write_text("left")
        (other / "apps/a").write_text("right")
        (other / "extensions/b").unlink()
        for folder in (self.source, other):
            (folder / "notes/new").write_text("same")
        result = json.loads(self.cmd(*args))
        self.assertEqual(result["changes"], {"本机修改": 1, "对端修改": 1, "对端删除": 1,
                                             "本机新增": 1, "对端新增": 1, "双端同变": 1, "冲突": 1})
        self.cmd(*args, "--save-baseline", fail=True)
        fake.write_text("#!/bin/sh\nexit 1\n")
        self.cmd(*args, "--save-baseline", fail=True)
        self.assertEqual(before, baseline.read_bytes())
        self.assertEqual((other / "apps/a").read_text(), "right")
        self.assertEqual((self.source / "apps/a").read_text(), "left")

    def test_overflow(self):
        import watch

        state = self.exports.parent
        count = 0

        def ready(*args):
            nonlocal count
            count += 1
            if count == 1:
                (self.source / "notes/new").touch()
                return [1], [], []
            return [], [], []

        with (patch("_device.DEVICE", "myarch"), patch.object(watch, "ARCHIVES", self.source.parent / "archives"),
              patch.object(watch.select, "select", ready),
              patch.object(watch.os, "read", return_value=watch.EVENT.pack(-1, watch.OVERFLOW, 0, 0)),
              patch("builtins.print")):
            watch.monitor(self.source, state, 120, 2)
        last = json.loads((state / "watch-report.json").read_text())
        self.assertEqual(last["reason"], "overflow")
        self.assertEqual(last["changes"]["added"], 1)

    def test_first_watch(self):
        self.env["FIXTURE_HOST"] = "y7000p"
        self.env.pop("BACKUP_REPOSITORY")
        repo = Path(self.env["HOME"]) / ".local/share/restic/y7000p"
        repo.parent.mkdir(parents=True, exist_ok=True)
        self.cmd("restic", "-r", repo, "init")
        self.cmd("python3", "retention.py", "owner", repo, fail=True)
        self.cmd("./snapshot.sh")
        log = self.source / "backup-record.md"
        evidence = log.read_text()
        self.assertIn("快照 ID", evidence)
        with subprocess.Popen(["python3", "watch.py", "--debounce", "0.1", "--duration", "1"],
                              cwd=HERE, env=self.env, stdout=subprocess.PIPE, text=True) as proc:
            self.assertIn("startup", proc.stdout.readline())
            (self.source / "notes/hidden-name").touch()
            out, _ = proc.communicate(timeout=4)
        self.assertEqual(json.loads(out)["changes"]["added"], 1)
        text = log.read_text()
        marker = "<!-- toolbox:pending -->"
        self.assertIn(marker, evidence)
        self.assertEqual(text.partition(marker)[0], evidence.partition(marker)[0])
        self.assertEqual(text.count(marker), 1)
        self.assertIn("未核对 2", text)
        self.assertIn("元数据差异：新增 1", text)
        self.assertNotIn("hidden-name", text)
        self.cmd("./record.py")
        self.assertEqual(log.read_text().split("<!-- toolbox:watch -->")[1:],
                         text.split("<!-- toolbox:watch -->")[1:])

    def test_watch(self):
        root = Path(self.env["HOME"])
        self.env.pop("RESTIC_PASSWORD")
        self.env["PATH"] = str(root)
        args = ["/usr/bin/python3", "-B", "watch.py", "--duration", "1.6", "--debounce", "0.15"]
        with subprocess.Popen(args, cwd=HERE, env=self.env, text=True, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as proc:
            start = json.loads(proc.stdout.readline())
            self.assertEqual(start["reason"], "startup")
            (self.source / "backup-record.md").write_text("ignore")
            (self.source / "apps/file.tmp").touch()
            time.sleep(0.3)
            sub = self.source / "resources/new/deep"
            sub.mkdir(parents=True)
            for i in range(5):
                (sub / "private-name").write_text(str(i))
                time.sleep(0.03)
            time.sleep(0.35)
            (sub / "private-name").write_text("again")
            (self.source / "notes/new").touch()
            out, err = proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, 0, err)
        first, second = map(json.loads, out.splitlines())
        self.assertEqual(first["changes"], dict(added=1, removed=0, modified=0))
        self.assertEqual(second["changes"], dict(added=1, removed=0, modified=1))
        self.assertEqual(second["counts"]["notes"], 2)
        self.assertNotIn("private", out)
        self.assertFalse(self.cloud.exists() or self.repo.exists())
        self.assertEqual((self.source / "backup-record.md").read_text(), "ignore")
        (sub / "private-name").unlink()
        restart = self.cmd(*args, "--duration", "0.05")
        self.assertEqual(json.loads(restart)["changes"]["removed"], 1)

    def offline(self, *options):
        args = ["/usr/bin/python3", "-B", "watch.py", "--duration", "0.02", *options]
        with patch.dict(self.env, PATH="/nonexistent", RESTIC_PASSWORD=""):
            return json.loads(self.cmd(*args))["pending"]

    def test_pending(self):
        root = Path(self.env["HOME"])
        pending = root / "state/pending.json"
        edited = self.source / "apps/a"
        # Move the source after restic returns, before record can inspect it.
        wrapper = root / "restic"
        wrapper.write_text('#!/bin/sh\n/usr/bin/restic "$@" || exit $?\n'
                           'if [ "$3" = backup ]; then printf after > apps/a; fi\n')
        wrapper.chmod(0o700)
        with patch.dict(self.env, PATH=str(root) + ":" + os.defpath):
            self.cmd("./snapshot.sh", "--init")
        data = json.loads(pending.read_bytes())
        self.assertEqual(data["summary"]["core"]["modified"], 1)
        self.assertEqual(pending.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("private", pending.read_text())
        self.assertNotIn(str(root), pending.read_text())
        new = self.source / "apps/new"
        other = self.source / "extensions/b"
        new.touch()
        self.assertEqual(self.offline("--legacy-restic")["core"]["added"], 1)
        other.unlink()
        self.assertEqual(self.offline("--legacy-restic")["core"], dict(added=1, modified=1, removed=1, metadata_only=0))
        new.unlink()
        edited.write_text("private-value")
        other.write_text("private-value")
        self.assertEqual(self.offline("--legacy-restic")["core"], dict(added=0, modified=0, removed=0, metadata_only=2))
        edited.write_text("new contents!")
        wrapper.write_text('#!/bin/sh\nif [ "$4" = dump ] && [ "$6" != /apps/a ]; then exit 2; fi\n'
                           'exec /usr/bin/restic "$@"\n')
        with patch.dict(self.env, PATH=str(root) + ":" + os.defpath):
            self.cmd("./snapshot.sh")
        updated = json.loads(pending.read_bytes())
        self.assertNotEqual(updated["snapshot"], data["snapshot"])
        self.assertEqual(updated["summary"]["core"]["modified"], 0)
        self.assertEqual(updated["baseline"][hashlib.sha256(b"apps/a").hexdigest()]["digest"],
                         hashlib.sha256(edited.read_bytes()).hexdigest())
        self.cmd("./record.py", "--snapshot-complete", data["snapshot"], fail=True)
        self.assertEqual(updated, json.loads(pending.read_bytes()))
        self.assertIn("新增 0，修改 0，删除 0", (self.source / "backup-record.md").read_text())

        # Even a failed command that leaves a newer restic snapshot cannot reset pending.
        wrapper.write_text('#!/bin/sh\n/usr/bin/restic "$@" || exit $?\n'
                           'if [ "$3" = backup ]; then exit 3; fi\n')
        edited.write_text("not successful")
        with patch.dict(self.env, PATH=str(root) + ":" + os.defpath):
            self.cmd("./snapshot.sh", fail=True)
        self.cmd("./record.py", "--legacy-restic", fail=True)
        self.assertEqual(updated, json.loads(pending.read_bytes()))
        self.assertEqual(self.offline("--legacy-restic")["core"]["modified"], 1)

    def test_max_wait(self):
        args = ["python3", "-B", "watch.py", "--debounce", "5", "--max-wait", "0.25", "--duration", "1.4"]
        with subprocess.Popen(args, env=self.env, cwd=HERE, text=True, stdout=subprocess.PIPE) as proc:
            self.assertIn("startup", proc.stdout.readline())
            for i in range(16):
                (self.source / "notes/busy").write_text(str(i))
                time.sleep(0.05)
            out, _ = proc.communicate(timeout=4)
        self.assertEqual(proc.returncode, 0)
        self.assertGreaterEqual(len(out.splitlines()), 2)
        self.assertEqual(json.loads(out.splitlines()[0])["changes"]["added"], 1)

    def test_history(self):
        self.offline()
        log = self.exports.parent / "history-myarch.jsonl"
        first = log.read_bytes()
        self.offline()
        self.assertEqual(log.read_bytes(), first)
        old = {"device": "myarch", "checked_at": "2001-01-01T00:00:00+00:00"}
        evidence = [dict(old, stage=s) for s in ("check", "snapshot", "upload_requested", "readback_verified", "other")]
        with log.open("a") as stream:
            for entry in evidence:
                stream.write(json.dumps(entry) + "\n")
            stream.write((json.dumps(dict(old, stage="watch")) + "\n") * 15000)
        before = log.stat().st_size
        self.assertGreater(before, 1024 * 1024)
        workers = [subprocess.Popen(["python3", "-B", "-c",
                   "from _device import event,state_dir; event(state_dir(), 'check', task=" + str(i) + ")"],
                   env=self.env, cwd=HERE) for i in range(8)]
        for proc in workers:
            self.assertEqual(proc.wait(timeout=8), 0)
        self.assertLess(log.stat().st_size, 1024 * 1024)
        entries = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual(entries[:6], [json.loads(first), *evidence])
        self.assertEqual(sorted(i["task"] for i in entries[6:]), list(range(8)))

    def test_fnox(self):
        root = Path(self.env["HOME"])
        self.env.pop("RESTIC_PASSWORD")
        default = root / ".envs/restic-password.txt"
        default.parent.mkdir()
        default.write_text("fixture-only")
        default.chmod(0o600)
        self.cmd("./snapshot.sh", "--init")
        config = root / ".config/fnox/restic-myarch/fnox.toml"
        config.parent.mkdir(parents=True)
        config.touch()
        # Only substitute the module location, never touch a real password helper.
        fake = root / "_device.py"
        shutil.copyfile(HERE / "_device.py", fake)
        self.cmd("python3", fake, "--auth", fail=True)
        probe = ("import _device as d; from unittest.mock import patch; import os; "
                 "ctx=patch('os.access',return_value=True); ctx.start(); "
                 "ctx2=patch('pathlib.Path.is_file',return_value=True); ctx2.start(); "
                 "d.configure_auth(); print(os.environ.get('RESTIC_PASSWORD_COMMAND', 'file'))")
        self.assertEqual(self.cmd("python3", "-P", "-c", probe).strip(), str(root / "restic-fnox"))
        with patch.dict(self.env, FIXTURE_HOST="y7000p"):
            self.assertEqual(self.cmd("python3", "-P", "-c", probe).strip(), "file")
        with patch.dict(self.env, BACKUP_PASSWORD_FILE=str(default)):
            self.cmd("./record.py", "--legacy-restic")
            self.cmd("./check.sh")
        with patch.dict(self.env, RESTIC_PASSWORD="fixture-only", BACKUP_PASSWORD_FILE="nonexistent"):
            self.cmd("./record.py", "--legacy-restic")
        with patch.dict(self.env, RESTIC_PASSWORD_FILE=str(default)):
            self.cmd("./record.py", "--legacy-restic")
        # Simulate an executable but failing auto-selected helper, not the user's file.
        with (root / "sitecustomize.py").open("a") as stream:
            stream.write("from pathlib import Path\norig = Path.with_name\n"
                         "Path.with_name = lambda p, n: Path('/usr/bin/false') if n == 'restic-fnox' else orig(p, n)\n")
        self.cmd("./check.sh", fail=True)
        self.cmd("./record.py", "--legacy-restic", fail=True)
        with patch.dict(self.env, RESTIC_PASSWORD_COMMAND="/usr/bin/false", BACKUP_PASSWORD_FILE=str(default)):
            self.cmd("./record.py", "--legacy-restic", fail=True)
            self.cmd("./check.sh", fail=True)

    def test_record(self):
        nested = self.source / "apps/backup-record.md"
        nested.write_text("never snapshot")
        self.cmd("./snapshot.sh", "--init")
        listing = self.cmd("restic", "-r", self.repo, "ls", "latest")
        self.assertNotIn("backup-record.md", listing)
        log = self.source / "backup-record.md"
        self.assertIn("新增 0，修改 0，删除 0", log.read_text())
        (self.source / "extensions/b").unlink()
        (self.source / "secrets/private-name").rename(self.source / "secrets/new-private-name")
        edited = self.source / "apps/a"
        old = edited.stat()
        edited.write_text("another-value")
        os.utime(edited, ns=(old.st_atime_ns, old.st_mtime_ns))
        (self.source / "apps/new").touch()
        self.cmd("./record.py", "--cloud", "--cloud-restic-dir", "missing:private-error")
        text = log.read_text()
        self.assertIn("新增 2，修改 1，删除 2", text)
        self.assertIn("本地 notes：1 个文件", text)
        self.assertNotIn("private", text)
        self.assertIn("查询失败", text)
        self.assertNotIn(str(self.source.parent), text)
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.cmd("./record.py", "--output", self.source / "notes/leak", fail=True)

    def test_historical_hostname(self):
        with patch.dict(self.env, FIXTURE_HOST="home-laptop", BACKUP_DEVICE="y7000p"):
            self.cmd("python3", "_device.py", fail=True)
            self.cmd("python3", "watch.py", "--duration", "0.01", fail=True)
        self.env["FIXTURE_HOST"] = "y7000p"
        self.cmd("restic", "-r", self.repo, "init")
        subprocess.run(["restic", "-r", self.repo, "backup", "--host", "home-laptop",
                        "apps", "extensions", "secrets"], env=self.env, cwd=self.source,
                       check=True, capture_output=True)
        self.cmd("./record.py", "--legacy-restic")
        self.assertIn("home-laptop\uFF08y7000p\uFF09", (self.source / "backup-record.md").read_text())
        (self.source / "apps/a").write_text("new")
        self.assertEqual(self.offline("--legacy-restic")["core"]["modified"], 1)
        self.cmd("./snapshot.sh")
        snaps = json.loads(self.cmd("restic", "-r", self.repo, "snapshots", "--json"))
        by_host = {s["hostname"]: s for s in snaps}
        self.assertEqual(by_host["y7000p"]["parent"], by_host["home-laptop"]["id"])
        self.cmd("python3", "retention.py", "owner", self.repo)
        with patch.dict(self.env, FIXTURE_HOST="myarch"):
            self.cmd("python3", "retention.py", "owner", self.repo, fail=True)

    def test_course_coverage(self):
        course = "\u8D44\u6599/\u8BFE\u7A0B/\u7B2C\u4E00\u8BFE"
        rel = Path("resources/books") / course
        folder = self.source / rel
        (folder / "sub").mkdir(parents=True)
        for i in range(45):
            (folder / "sub" / f"{i}.pdf").write_text("one")
        lesson = folder / "sub/0.pdf"
        self.cmd("./snapshot.sh", "--init")
        self.cmd("./pack-books.py", course)
        self.cmd("./upload.py", "--apply")
        self.cmd("./upload.py", "--verify", "notes/n.md")
        parts = [str(rel) + ext for ext in (".zip", ".zip.manifest.tsv", ".zip.sha256")]
        for part in parts[:2]:
            self.cmd("./upload.py", "--verify", part)
        partial = self.offline()["resources"]
        self.assertEqual((partial["status"], partial["unknown"], partial["compared"]), ("partial", 45, 0))
        self.cmd("./upload.py", "--verify", parts[2])
        log = self.source / "backup-record.md"
        inode = log.stat().st_ino
        full = self.offline()
        self.assertNotEqual(log.stat().st_ino, inode)
        self.assertEqual(full["notes"]["status"], "complete")
        resources = full["resources"]
        self.assertEqual((resources["status"], resources["compared"], resources["packaged"],
                          resources["unknown"]), ("complete", 45, 45, 0))
        self.assertIn("resources\uFF1A\u5B8C\u6574", log.read_text())
        self.assertNotIn(course, log.read_text())
        self.assertEqual(full, self.offline())

        def stale(count):
            result = self.offline()["resources"]
            self.assertEqual(result["status"], "partial")
            self.assertEqual((result["packaged"], result["unknown"]), (0, count))
            self.assertTrue(result["package_stale"])
            self.assertIn("\u91CD\u65B0\u6253\u5305", log.read_text())

        stamp = lesson.stat().st_mtime_ns
        lesson.write_text("two")
        os.utime(lesson, ns=(stamp, stamp))
        stale(45)
        lesson.unlink()
        stale(44)
        lesson.write_text("one")
        extra = folder / "new.pdf"
        extra.touch()
        stale(46)
        extra.unlink()
        self.assertEqual(full, self.offline())
        archive = self.source.parent / "backup-archives/books" / (course + ".zip")
        with subprocess.Popen(["/usr/bin/python3", "-B", "watch.py", "--debounce", "0.05", "--duration", "1"],
                              cwd=HERE, env=self.env, stdout=subprocess.PIPE, text=True) as proc:
            self.assertEqual(json.loads(proc.stdout.readline())["pending"], full)
            sidecar = Path(str(archive) + ".manifest.tsv")
            original = sidecar.read_bytes()
            sidecar.write_bytes(b"bad")
            output, _ = proc.communicate(timeout=5)
            changed = json.loads(output)
            self.assertTrue(changed["pending"]["resources"]["package_stale"])
            self.assertFalse(any(changed["changes"].values()))
            sidecar.write_bytes(original)
        for suffix in (".manifest.tsv", ".sha256", ""):
            part = Path(str(archive) + suffix)
            good = part.read_bytes()
            part.write_bytes(b"bad")
            stale(45)
            part.write_bytes(good)
        with patch.dict(self.env, RCLONE_CONFIG_ALIST_URL="http://fixture.invalid"):
            self.assertEqual(self.offline()["resources"]["status"], "unknown")
        self.assertEqual(full, self.offline())
        # One prior direct readback overlaps a package member, not a 46th source.
        evidence, = self.exports.parent.glob("verified-*.json")
        raw = evidence.read_bytes()
        history = json.loads(raw)
        key = hashlib.sha256(str(lesson.relative_to(self.source)).encode()).hexdigest()
        history["files"][key] = dict(group="resources", digest=hashlib.sha256(b"one").hexdigest(), packaged=False)
        evidence.write_text(json.dumps(history))
        self.assertEqual(self.offline(), full)
        lesson.write_bytes(b"two")
        changed = self.offline()["resources"]
        self.assertEqual((changed["modified"], changed["unknown"]), (1, 44))
        lesson.write_bytes(b"one")
        evidence.write_bytes(raw)
        # Even matching object digests cannot vouch for ZIP bytes inconsistent with the TSV.
        with zipfile.ZipFile(archive) as bundle:
            contents = {name: bundle.read(name) for name in bundle.namelist()}
        contents["\u7B2C\u4E00\u8BFE/sub/0.pdf"] = b"two"
        with zipfile.ZipFile(archive, "w") as bundle:
            for name, body in contents.items():
                bundle.writestr(name, body)
        checksum = Path(str(archive) + ".sha256")
        checksum.write_text(f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n")
        data = json.loads(raw)
        for part, local in ((parts[0], archive), (parts[2], checksum)):
            data["files"][hashlib.sha256(part.encode()).hexdigest()]["digest"] = hashlib.sha256(local.read_bytes()).hexdigest()
        evidence.write_text(json.dumps(data))
        stale(45)

    def test_upload(self):
        course = "计算机/课程与面试/业务开发算法"
        for item in ("pictures/壁纸/测试.png", "pictures/壁纸/片段.mp4", "audios/录音/样例.zip.age",
                     "audios/录音/不上传.wav", "pictures/不上传.txt"):
            asset = self.source / "resources" / item
            asset.parent.mkdir(parents=True, exist_ok=True)
            asset.write_bytes(b"fixture")
        book = self.source / "resources/books"
        (book / course).mkdir(parents=True)
        lesson = book / course / "raw.pdf"
        lesson.write_bytes(b"one")
        (book / "a b.pdf").touch()
        (self.source / "notes/link").symlink_to(self.source / "secrets/private-name")
        for name in ("notes/vault.kdbx", "notes/.env", "notes/backup-record.md", "resources/cold.tar"):
            (self.source / name).touch()
        self.cmd("./upload.py", "--apply", fail=True)
        self.cmd("./pack-books.py", course)
        self.cmd("./upload.py")
        self.cmd("./upload.py", "--dry-run")
        lesson.write_bytes(b"two")
        self.cmd("./upload.py", "--apply", fail=True)
        self.assertFalse(self.cloud.exists())
        lesson.write_bytes(b"one")
        checksum, = (self.source.parent / "backup-archives").rglob("*.sha256")
        good = checksum.read_bytes()
        checksum.write_bytes(b"invalid")
        self.cmd("./upload.py", "--apply", fail=True)
        self.assertFalse(self.cloud.exists())
        checksum.write_bytes(good)
        self.cmd("./upload.py", "--apply")
        actual = {str(p.relative_to(self.cloud)) for p in self.cloud.rglob("*") if p.is_file()}
        self.assertEqual(actual, {"notes/n.md", "resources/books/a b.pdf", "resources/pictures/壁纸/测试.png",
                                  "resources/pictures/壁纸/片段.mp4", "resources/audios/录音/样例.zip.age"} |
                         {f"resources/books/{course}.zip{s}" for s in ("", ".manifest.tsv", ".sha256")})
        self.assertEqual(self.offline()["notes"]["status"], "unknown")
        self.cmd("./upload.py", "--verify", "notes/n.md")
        self.cmd("./upload.py", "--verify", "resources/books/a b.pdf")
        status = self.offline()
        self.assertEqual(status["notes"]["status"], "partial")
        self.assertEqual(status["resources"]["compared"], 1)
        note = self.source / "notes/n.md"
        note.touch()
        self.assertEqual(self.offline()["notes"]["modified"], 0)
        note.write_text("changed")
        self.assertEqual(self.offline()["notes"]["modified"], 1)
        (self.cloud / "notes/n.md").write_text("corrupt")
        self.cmd("./upload.py", "--verify", "notes/n.md", fail=True)
        self.assertEqual(self.offline()["notes"]["status"], "unknown")
        self.cmd("./upload.py", "--verify", "../secrets/private-name", fail=True)

    def test_restore_gate(self):
        self.cmd("./snapshot.sh", "--init")
        self.cmd("./publish.sh", "--dry-run")
        archive, = self.exports.glob("*.tar")
        # Fail restic check, fail restore, then simulate success without output.
        for stage in ("check", "restore", "empty"):
            calls = []

            def backend(repo, *args, quiet=False, calls=calls, stage=stage):
                calls.append(args[0])
                if args[0] == stage:
                    raise subprocess.CalledProcessError(1, args[0])
                if args[0] == "snapshots":
                    return json.dumps([{"id": "a" * 64, "time": "2026-01-01", "hostname": "myarch"}])
                return b""

            argv = ["retention", str(self.repo), str(self.exports), "10", "6", "1", "2", "--apply"]
            with (
                patch("_device.DEVICE", "myarch"), patch("sys.argv", argv), patch.object(retention, "restic", backend),
                patch("tempfile.tempdir", self.env["TMPDIR"]),
                self.assertRaises((ValueError, subprocess.CalledProcessError)),
            ):
                retention.main()
            self.assertNotIn("forget", calls)
            self.assertTrue(archive.exists())
            if stage != "check":
                self.assertIn("restore", calls)

    def test_retention(self):
        self.cmd("./snapshot.sh", "--init")
        (self.source / "apps/a").write_bytes(b"changed")
        self.cmd("./snapshot.sh")
        self.cmd("./publish.sh", "--dry-run")
        archive, = self.exports.glob("*.tar")
        names = [f"myarch-2020010{i}T000000Z-abcd1234.tar" for i in (1, 2)]
        for name in names:
            shutil.copyfile(archive, self.exports / name)
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            (self.exports / (name + ".sha256")).write_text(f"{digest}  {name}\n")
        other = self.exports / "myarch-20191231T000000Z-short.tar"
        other.touch()
        remote = self.cloud / "restic/myarch"
        args = ["./cleanup.sh", "--cloud", "--keep-last", "1", "--keep-monthly", "0"]
        self.cmd(*args, "--apply", fail=True)  # remote listing failure
        shutil.copytree(self.exports, remote)
        original = sorted(p.name for p in self.exports.iterdir())

        def unchanged():
            for folder in (remote, self.exports):
                self.assertEqual(sorted(p.name for p in folder.iterdir()), original)
            self.assertEqual(len(json.loads(self.cmd("restic", "-r", self.repo, "snapshots", "--json"))), 2)

        preview = self.cmd("./cleanup.sh", "--cloud")
        self.assertIn(names[0], preview)
        self.assertNotIn(other.name, preview)
        self.cmd(*args)
        self.cmd(*args, "--dry-run")
        self.cmd(*args, "--dry-run", "--apply", fail=True)
        unchanged()
        sidecar = remote / (archive.name + ".sha256")
        sidecar.unlink()
        self.cmd(*args, "--apply", fail=True)
        sidecar.write_bytes((self.exports / (names[0] + ".sha256")).read_bytes())
        self.cmd(*args, "--apply", fail=True)
        unchanged()
        shutil.copyfile(self.exports / sidecar.name, sidecar)
        (remote / archive.name).write_bytes(b"not a restic archive")
        self.cmd(*args, "--apply", fail=True)
        unchanged()
        shutil.copyfile(archive, remote / archive.name)
        self.cmd(*args, "--apply")
        for folder in (remote, self.exports):
            self.assertEqual({p.name for p in folder.iterdir()}, set(original) - {names[0], names[0] + ".sha256"})
        self.assertEqual(len(json.loads(self.cmd("restic", "-r", self.repo, "snapshots", "--json"))), 1)


if __name__ == "__main__":
    unittest.main()
