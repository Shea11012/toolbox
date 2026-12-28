"""Synthetic fixtures only. Neither Magpie nor the run recorder is invoked."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import _app_pack
import _device
import apps
from test_rime import installation
from _device import state_dir

VAULT = "secrets/keepassxc/Passwords.kdbx"
MAGPIE = "apps/magpie/magpie.magpie-backup"
PASSWORD = "apps/magpie/magpie.password.age"
RIME = "apps/rime/archlinux/\u8BCD\u5E93/user.txt"
CAT = "extensions/ScriptCat/sub/script.js"


class BatchFormat(unittest.TestCase):
    def test_independent_of_command_modules(self):
        code = """
import sys
sys.modules['app_retention'] = None
sys.modules['apps'] = None
import _app_batch
sys.modules.pop('apps')
import _native, rime_pull
"""
        subprocess.run([sys.executable, "-B", "-c", code], cwd=Path(__file__).parent, check=True)

    def test_manifest_before_download_and_exact_directory_afterwards(self):
        import _app_batch as batch

        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "myarch-20250102T030405Z-0123456789abcdef"
            run.mkdir()
            obj = dict(version=4, device="myarch", run=run.name, created_at="2025-01-02T03:04:05+00:00",
                       installation_id="archlinux", size_bytes=1, files={"rime.tar.zst": "a" * 64})
            raw = json.dumps(obj).encode()
            (run / "manifest.json").write_bytes(raw)
            self.assertEqual(batch.decode_manifest(run, raw, "myarch"), obj)
            with self.assertRaises(ValueError):
                apps._parse_manifest(run, raw, "myarch")
            (run / "rime.tar.zst").touch()
            self.assertEqual(apps._parse_manifest(run, raw, "myarch"), obj)
            with self.assertRaises(ValueError):
                batch.decode_manifest(run, raw, "y7000p")


class AppBackup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state, self.source, self.dest = (self.root / p for p in ("state", "source", "offline"))
        installation(self.root, self.source)
        self.data = {VAULT: b"encrypted fixture", MAGPIE: b"fresh export", RIME: b"word",
                     "apps/rime/archlinux/.settings": b"", CAT: b"script"}
        for name, data in {**self.data, MAGPIE: b"stale", "apps/other": b"ignored",
                           "secrets/keepassxc/extra": b"ignored", "extensions/other": b"ignored"}.items():
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.data[PASSWORD] = b"encrypted envelope"
        self.export = Mock(side_effect=self.fake_export)
        self.record = Mock()
        self.enterContext(patch.dict(sys.modules, {
            "_magpie_backup": Mock(export_magpie=self.export), "_app_record": Mock(record_run=self.record)}))
        env = dict(HOME=str(self.root), TMPDIR=str(self.root), PATH=os.defpath)
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.enterContext(patch.multiple(_device, DEVICE="myarch", SOURCE=self.source,
                                         STATE_HOME=self.root / ".local/state", state_dir=lambda: state_dir(self.state)))

    def fake_export(self, path, limit):
        apps._write(path, self.data[MAGPIE])
        return hashlib.sha256(self.data[MAGPIE]).hexdigest(), self.data[PASSWORD]

    def test_previews_have_no_side_effects(self):
        run = apps.create(["rime"])
        self.record.reset_mock()
        with (patch("subprocess.Popen", side_effect=AssertionError),
              patch.object(_device, "locked", side_effect=AssertionError),
              patch.object(apps, "_write", side_effect=AssertionError),
              patch.object(tempfile, "TemporaryDirectory", side_effect=AssertionError),
              redirect_stdout(io.StringIO()) as output):
            apps.main(["create", "magpie"])
            apps.main(["restore", str(run), str(self.dest)])
        self.assertNotIn(RIME, output.getvalue())
        self.assertFalse(self.dest.exists())
        self.export.assert_not_called()
        self.record.assert_not_called()

    def test_round_trip(self):
        with redirect_stdout(io.StringIO()) as output:
            apps.main(["create", "magpie", "scriptcat", "keepass", "rime", "--apply"])
        runs = list(map(Path, output.getvalue().splitlines()))
        self.assertEqual(len(set(runs)), 4)
        self.assertEqual(self.record.call_count, 4)
        self.export.assert_called_once()
        shutil.rmtree(self.source)
        recovered = {}
        for run, names in zip(runs, [apps.PAIR, {"scriptcat.tar.zst"}, {"Passwords.kdbx"}, {"rime.tar.zst"}], strict=True):
            manifest = apps.verify(run)
            self.assertEqual(run.parent, self.state / "apps")
            self.assertEqual(manifest["run"], run.name)
            self.assertEqual(manifest["device"], "myarch")
            self.assertEqual(manifest["version"], 4 if "rime.tar.zst" in names else 5)
            self.assertEqual(set(manifest["files"]), names)
            self.record.assert_any_call(run, manifest)
            dest = self.root / ("restore-" + run.name)
            apps.restore(run, dest)
            recovered.update({str(p.relative_to(dest)): p.read_bytes() for p in dest.rglob("*") if p.is_file()})
            for directory in (run, dest):
                for path in (directory, *directory.rglob("*")):
                    self.assertFalse(path.stat().st_mode & 0o077)
        self.assertEqual(recovered, self.data)
        self.export.assert_called_once()

    def test_cli(self):
        # Pin the subprocess hostname and both integrations before importing apps.
        (self.root / "sitecustomize.py").write_text(
            "import socket, sys, types\nsocket.gethostname = lambda: 'y7000p'\n"
            "sys.modules['_app_record'] = types.SimpleNamespace(record_run=lambda *a: None)\n"
            "sys.modules['_magpie_backup'] = types.SimpleNamespace()\n")
        env = dict(HOME=str(self.root), TMPDIR=str(self.root), PYTHONPATH=str(self.root),
                   BACKUP_SOURCE_ROOT=str(self.source), BACKUP_STATE_DIR=str(self.state), PATH=os.defpath)

        def cli(*args, fail=False):
            result = subprocess.run([sys.executable, "-B", apps.__file__, *args], env=env, cwd=self.root,
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode == 0, not fail, result.stderr)
            self.assertNotIn("encrypted fixture", result.stdout + result.stderr)
            return result.stdout.strip()

        cli("create", fail=True)
        cli("create", "rime", "--app", fail=True)
        cli("create", "rime", "rime", fail=True)
        cli("create", "magpie.password.age", fail=True)
        preview = cli("create", "magpie", "scriptcat")
        self.assertNotIn("Passwords", preview)
        self.assertIn("magpie.password.age", preview)
        self.assertFalse(self.state.exists())
        run = Path(cli("create", "keepass", "--apply"))
        self.assertEqual(run.parent, self.state / "y7000p/apps")
        self.assertEqual({p.name for p in run.iterdir()}, {"Passwords.kdbx", "manifest.json"})
        lock = self.state / "y7000p/operation.lock"
        lock.unlink()
        cli("verify", run)
        cli("restore", run, self.dest)
        self.assertFalse(lock.exists() or self.dest.exists())
        cli("restore", run, self.dest, "--apply")
        self.assertEqual((self.dest / VAULT).read_bytes(), self.data[VAULT])
        cli("restore", run, self.dest, "--apply", fail=True)
        with self.assertRaises(ValueError):
            apps.verify(run)  # Foreign device

    def test_same_second_cloud_directories(self):
        moment = apps.datetime.fromisoformat("2025-01-02T03:04:05+00:00")
        with patch.object(apps, "datetime", wraps=apps.datetime) as clock:
            clock.now.return_value = moment
            first, second = apps.create(["keepass"]), apps.create(["keepass"])
        directories = set()
        for run in (first, second):
            manifest = apps.verify(run)
            root, directory = apps.cloud_path("myarch", run.name, manifest["files"], manifest["version"])
            self.assertEqual(root, "alist:/baidu/backup/apps/keepass")
            self.assertRegex(directory, r"^20250102T030405Z-[0-9a-f]{16}$")
            directories.add(directory)
        self.assertEqual(len(directories), 2)

    def test_no_fallback_or_cleanup_of_runs(self):
        first, second = apps.create(["rime"]), apps.create(["rime"])
        self.assertNotEqual(first, second)
        self.export.assert_not_called()
        self.export.side_effect = RuntimeError("no export")
        with redirect_stdout(io.StringIO()) as output, self.assertRaises(RuntimeError):
            apps.main(["create", "rime", "magpie", "--apply"])
        published, = output.getvalue().splitlines()
        self.assertEqual(set(first.parent.iterdir()), {first, second, Path(published)})
        self.assertEqual(self.record.call_count, 3)
        self.record.side_effect = RuntimeError("record failed")
        with redirect_stdout(io.StringIO()) as output, self.assertRaises(apps.RecordError):
            apps.main(["create", "keepass", "--apply"])
        run, manifest = self.record.call_args.args
        self.assertEqual(output.getvalue().splitlines(), [str(run)])
        self.assertEqual(apps.verify(run), manifest)

    def test_exact_rescan(self):
        path = self.source / RIME
        for change in (path.unlink, lambda: path.write_bytes(b"edit"),
                       lambda: path.with_name("new").touch()):
            path.write_bytes(self.data[RIME])

            def pack(source):
                change()
                return _app_pack.pack(source)

            with patch.object(apps, "pack", pack), self.assertRaises(ValueError):
                apps.create(["rime"])
            self.assertEqual(list((self.state / "apps").iterdir()), [])
        self.record.assert_not_called()

    def test_links_and_unsafe_sources(self):
        link = self.source / "apps/rime/archlinux/link"
        for make in (lambda: link.symlink_to(self.source / VAULT), lambda: link.hardlink_to(self.source / CAT),
                     lambda: os.mkfifo(link)):
            make()
            with self.assertRaises(ValueError):
                apps.create(["rime"])
            link.unlink()
        (self.source / "apps").rename(self.root / "outside")
        (self.source / "apps").symlink_to(self.root / "outside")
        with self.assertRaises(ValueError):
            apps.create(["rime"])
        self.record.assert_not_called()

    def test_pair_required_except_for_legacy_files_only_restore(self):
        for missing in ("magpie.password.age", "magpie.magpie-backup"):
            run = apps.create(["magpie"])
            manifest = apps.verify(run)
            (run / missing).unlink()
            with self.assertRaises(ValueError):
                apps.verify(run)
            del manifest["files"][missing]
            (run / "manifest.json").write_text(json.dumps(manifest))
            with self.assertRaises(ValueError):
                apps.verify(run)
            manifest["version"] = 1
            (run / "manifest.json").write_text(json.dumps(manifest))
            if missing == "magpie.password.age":
                apps.restore(run, self.dest)
                self.assertEqual((self.dest / MAGPIE).read_bytes(), self.data[MAGPIE])
                with self.assertRaises(ValueError):
                    apps.main(["check-magpie", str(run), "--source-device", "myarch"])
            else:
                with self.assertRaises(ValueError):
                    apps.verify(run)

    def test_manifest_and_payload_tamper(self):
        run = apps.create(["keepass"])
        file = run / "Passwords.kdbx"
        manifest = run / "manifest.json"
        raw = manifest.read_text()
        for bad in (raw.replace('"version": 5', '"version": 2, "version": 5'),
                    raw.replace("Passwords.kdbx", "../Passwords.kdbx"), raw.replace(run.name, "other")):
            manifest.write_text(bad)
            with self.assertRaises(ValueError):
                apps.verify(run)
        manifest.write_text(raw)
        extra = run / "extra"
        extra.touch()
        with self.assertRaises(ValueError):
            apps.verify(run)
        extra.unlink()
        file.write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            apps.restore(run, self.dest)
        self.assertFalse(self.dest.exists())
        for link in (file.hardlink_to, file.symlink_to):
            file.unlink()
            link(self.source / VAULT)
            with self.assertRaises(ValueError):
                apps.verify(run)

    def test_invalid_tar_with_matching_payload_hash(self):
        run = apps.create(["rime"])
        manifest = apps.verify(run)
        name = "rime.tar.zst"
        cases = [[tarfile.TarInfo(n)] for n in ("/absolute", "apps/rime/../bad", "apps/rime//bad",
                                                "apps/rime/./bad", "secrets/other", "apps/rime/unlisted")]
        cases.append([tarfile.TarInfo(RIME), tarfile.TarInfo(RIME)])
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE):
            member = tarfile.TarInfo(RIME)
            member.type, member.linkname = kind, "outside"
            cases.append([member])
        for members in cases:
            raw = io.BytesIO()
            with tarfile.open(mode="w", fileobj=raw) as archive:
                for member in members:
                    archive.addfile(member)
            with patch.object(_app_pack, "_tar", return_value=raw.getvalue()):
                data = _app_pack.pack({})
            (run / name).write_bytes(data)
            manifest["size_bytes"] = len(data)
            manifest["files"][name] = hashlib.sha256(data).hexdigest()
            (run / "manifest.json").write_text(json.dumps(manifest))
            with self.assertRaises(ValueError):
                apps.restore(run, self.dest)
            self.assertFalse(self.dest.exists())

    def test_archive_limits_and_trailing_frames(self):
        data = _app_pack.pack({RIME: b"fixture"})
        for bad in (data[:-1], data + data):
            with self.assertRaises(ValueError):
                _app_pack.unpack(bad, "apps/rime")
        with patch.object(_app_pack, "LIMIT", 1024), self.assertRaises(ValueError):
            _app_pack.unpack(data, "apps/rime")

    def test_staged_file_corruption_stops_publication(self):
        write = apps._write

        def corrupt(path, data):
            write(path, b"incorrect" if path.name == "script.js" else data)

        with patch.object(apps, "_write", corrupt), self.assertRaises(ValueError):
            apps.create(["scriptcat"])
        self.assertEqual(list((self.state / "apps").iterdir()), [])
        self.record.assert_not_called()

    def test_no_overwrite_or_partial_restore(self):
        run = apps.create(["scriptcat"])
        link = self.root / "link"
        link.symlink_to(self.root)
        for dest in (self.source / "new", link / "new", run / "new", self.source):
            with self.assertRaises(ValueError):
                apps.restore(run, dest)
        before = set(self.root.iterdir())
        with patch.object(apps, "_write", side_effect=OSError), self.assertRaises(OSError):
            apps.restore(run, self.dest)
        self.assertEqual(before, set(self.root.iterdir()))
        publish = apps._publish

        def race(stage, dest):
            dest.mkdir()
            publish(stage, dest)

        with patch.object(apps, "_publish", race), self.assertRaises(FileExistsError):
            apps.restore(run, self.dest)
        self.assertEqual(list(self.dest.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
