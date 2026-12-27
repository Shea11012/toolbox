"""Local-only integration tests: ephemeral HOME and rclone alias."""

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

HERE = Path(__file__).resolve().parent


class Backup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "sitecustomize.py").write_text(
            "import os, socket\nsocket.gethostname = lambda: os.environ['FIXTURE_HOST']\n")
        self.source = root / "Documents/backup"
        self.state = root / "state"
        self.cloud = root / "remote/baidu/backup"
        self.env = {
            "PYTHONPATH": str(root), "FIXTURE_HOST": "myarch",
            "PATH": os.defpath, "HOME": str(root), "TMPDIR": str(root), "PYTHONDONTWRITEBYTECODE": "1",
            "BACKUP_SOURCE_ROOT": str(self.source), "BACKUP_STATE_DIR": str(root / "state"),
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
        for host in ("myarch", "y7000p"):
            self.env["FIXTURE_HOST"] = host
            self.offline()
            self.assertFalse((self.source / "backup-record.md").exists())
            state = self.state if host == "myarch" else self.state / host
            path = state / f"history-{host}.jsonl"
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("private", path.read_text())
            self.assertNotIn(str(self.source.parent), path.read_text())
            self.assertEqual({e["device"] for e in map(json.loads, path.read_text().splitlines())}, {host})
        self.cmd("./upload.py", "notes")
        self.cmd("./upload.py", "notes", "--apply", fail=True)
        self.cmd("./upload.py", "resources", "--apply", fail=True)
        self.cmd("./upload.py", "notes", "--verify", "notes/n.md", fail=True)
        self.assertFalse(self.cloud.exists())
        for host in ("unknown", "home-laptop", "myarch"):
            with patch.dict(self.env, FIXTURE_HOST=host, BACKUP_DEVICE="y7000p"):
                self.cmd("./record.py", fail=True)
                self.cmd("python3", "watch.py", "--duration", "0.01", fail=True)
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
        new = root / '.local/state/personal-backup'
        new.parent.mkdir(parents=True)
        state.rename(new)
        with patch.dict(self.env):
            del self.env['BACKUP_STATE_DIR']
            for flags in ([], ['--keepass']):
                self.assertFalse(json.loads(self.cmd(*args, *flags))['first'])
        new.rename(state)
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
        for name in ("apps/Rime/sync/own", "apps/id_ed25519", "notes/p.key", "notes/restic-password.txt", "resources/books/book",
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

        state = self.state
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
        self.cmd("./record.py")
        log = self.source / "backup-record.md"
        evidence = log.read_text()
        self.assertIn("本机：y7000p（y7000p）", evidence)
        with subprocess.Popen(["python3", "watch.py", "--debounce", "0.1", "--duration", "1"],
                              cwd=HERE, env=self.env, stdout=subprocess.PIPE, text=True) as proc:
            self.assertIn("startup", proc.stdout.readline())
            (self.source / "notes/hidden-name").touch()
            out, _ = proc.communicate(timeout=4)
        self.assertEqual(json.loads(out)["changes"]["added"], 1)
        text = log.read_text()
        marker = "<!-- toolbox:pending -->"
        self.assertIn(marker, evidence)
        self.assertIn("本机：y7000p（y7000p）", text)
        self.assertEqual(text.count(marker), 1)
        self.assertIn("未核对 2", text)
        self.assertIn("元数据差异：新增 1", text)
        self.assertNotIn("hidden-name", text)
        self.cmd("./record.py")
        self.assertEqual(log.read_text().split("<!-- toolbox:watch -->")[1:],
                         text.split("<!-- toolbox:watch -->")[1:])

    def test_watch(self):
        root = Path(self.env["HOME"])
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
        self.assertFalse(self.cloud.exists())
        self.assertEqual((self.source / "backup-record.md").read_text(), "ignore")
        (sub / "private-name").unlink()
        restart = self.cmd(*args, "--duration", "0.05")
        self.assertEqual(json.loads(restart)["changes"]["removed"], 1)

    def offline(self, *options):
        args = ["/usr/bin/python3", "-B", "watch.py", "--duration", "0.02", *options]
        with patch.dict(self.env, PATH="/nonexistent"):
            return json.loads(self.cmd(*args))["pending"]

    def test_pending(self):
        self.cmd("./record.py")
        pending = self.state / "pending.json"
        self.assertEqual(pending.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("private", pending.read_text())
        self.assertNotIn(self.env["HOME"], pending.read_text())
        self.assertEqual(self.offline()["uncovered"], 3)
        (self.source / "apps/new").touch()
        self.assertEqual(self.offline()["uncovered"], 4)
        (self.source / "extensions/b").unlink()
        self.assertEqual(self.offline()["uncovered"], 3)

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
        log = self.state / "history-myarch.jsonl"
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

    def test_record(self):
        (self.source / "apps/backup-record.md").write_text("excluded")
        self.cmd("./record.py")
        log = self.source / "backup-record.md"
        self.assertEqual(self.offline()["uncovered"], 3)
        text = log.read_text()
        self.assertNotIn("private", text)
        self.assertNotIn(str(self.source.parent), text)
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        for path in (self.source / "notes/leak", self.state / "other", self.source / "other"):
            self.cmd("./record.py", "--output", path, fail=True)
            self.assertFalse(path.exists())

    def test_course_coverage(self):
        course = "\u8D44\u6599/\u8BFE\u7A0B/\u7B2C\u4E00\u8BFE"
        rel = Path("resources/books") / course
        folder = self.source / rel
        (folder / "sub").mkdir(parents=True)
        for i in range(45):
            (folder / "sub" / f"{i}.pdf").write_text("one")
        lesson = folder / "sub/0.pdf"
        self.cmd("./record.py")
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
            self.cmd("./record.py", "--openlist-url", "http://127.0.0.1:5244/dav")
            self.assertEqual(json.loads((self.state / "pending.json").read_bytes())["summary"], full)
        self.assertEqual(full, self.offline())
        # One prior direct readback overlaps a package member, not a 46th source.
        evidence, = self.state.glob("verified-*.json")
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
        for name in ("notes/vault.kdbx", "notes/.env", "notes/restic-password.txt", "notes/backup-record.md", "resources/cold.tar"):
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


if __name__ == "__main__":
    unittest.main()
