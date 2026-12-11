"""Off-site backups: deploy/backups.py (SigV4, credentials file, Litestream download, guard, restore), its use
in deploy/install.py, and the backup status on the admin page. Nothing here touches the network or systemd."""

import datetime
import hashlib
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import unittest.mock
import tarfile
import tempfile
import time
import types
import unittest
import urllib.error

from chesslab.server.backups import BackupMonitor
from chesslab.server.db import MIGRATIONS, Database
from tests.helpers import http
from tests.test_server import ServerTestCase

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("chesslab_install_b", os.path.join(ROOT, "deploy", "install.py"))
install = importlib.util.module_from_spec(spec)
spec.loader.exec_module(install)
B = install.B

KEY_ID = "0123456789abcdef0123456789abcdef"
SECRET = "f" * 64
ENV = {"LITESTREAM_ACCESS_KEY_ID": KEY_ID, "LITESTREAM_SECRET_ACCESS_KEY": SECRET,
       "CHESSLAB_BACKUP_ENDPOINT": "https://" + "a" * 32 + ".r2.cloudflarestorage.com",
       "CHESSLAB_BACKUP_BUCKET": "chesslab-backups"}


class TmpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)


class SigV4Test(unittest.TestCase):
    """Published AWS examples: the SigV4 test suite (get-vanilla*) and the S3 developer guide."""

    def test_signing_key(self):
        key = B.signing_key("wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY", "20120215", "us-east-1", "iam")
        self.assertEqual(key.hex(), "f4780e2d9f65fa895f9c67b32ce1baf0b0d8a43505a000a1a9e090d414db404d")

    def test_get_vanilla(self):
        when = datetime.datetime(2015, 8, 30, 12, 36, tzinfo=datetime.timezone.utc)
        secret = "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY"
        h = B.sign("GET", "https://example.amazonaws.com/", {}, B.EMPTY_SHA256, "AKIDEXAMPLE", secret,
                   "us-east-1", "service", when)
        self.assertEqual(h["Authorization"],
                         "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, "
                         "SignedHeaders=host;x-amz-date, "
                         "Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31")
        self.assertEqual(h["x-amz-date"], "20150830T123600Z")
        h = B.sign("GET", "https://example.amazonaws.com/?Param2=value2&Param1=value1", {}, B.EMPTY_SHA256,
                   "AKIDEXAMPLE", secret, "us-east-1", "service", when)
        self.assertTrue(h["Authorization"].endswith(
            "Signature=b97d918cfa904a5beff61c982a1b6f458b799221646efd99d3219ec94cdf2500"))

    def test_s3_examples(self):
        when = datetime.datetime(2013, 5, 24, tzinfo=datetime.timezone.utc)
        args = ("AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "us-east-1", "s3", when)
        h = B.sign("GET", "https://examplebucket.s3.amazonaws.com/test.txt",
                   {"Range": "bytes=0-9", "x-amz-content-sha256": B.EMPTY_SHA256}, B.EMPTY_SHA256, *args)
        self.assertIn("SignedHeaders=host;range;x-amz-content-sha256;x-amz-date", h["Authorization"])
        self.assertTrue(h["Authorization"].endswith(
            "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"))
        h = B.sign("GET", "https://examplebucket.s3.amazonaws.com/?max-keys=2&prefix=J",
                   {"x-amz-content-sha256": B.EMPTY_SHA256}, B.EMPTY_SHA256, *args)
        self.assertTrue(h["Authorization"].endswith(
            "Signature=34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7"))


class EnvTest(TmpCase):
    def test_endpoint_forms(self):
        acct = "0f" * 16
        url = f"https://{acct}.r2.cloudflarestorage.com"
        self.assertEqual(B.normalize_endpoint(acct), (url, None))
        self.assertEqual(B.normalize_endpoint(url + "/"), (url, None))
        self.assertEqual(B.normalize_endpoint(url + "/chesslab-backups"), (url, "chesslab-backups"))
        self.assertEqual(B.normalize_endpoint(" " + url.upper().replace("HTTPS", "https") + " "), (url, None))
        for bad in ("http://" + acct + ".r2.cloudflarestorage.com", url + "/a/b", url + "?x=1", "https://u:p@h.com",
                    "", "r2.cloudflarestorage.com", "https://bad host.com"):
            with self.subTest(bad=bad), self.assertRaises(B.BackupError):
                B.normalize_endpoint(bad)
        with self.assertRaises(B.BackupError):
            B.normalize_endpoint(url + "/other-bucket", "chesslab-backups")

    def test_validation_never_repeats_the_secret(self):
        env = dict(ENV, LITESTREAM_SECRET_ACCESS_KEY="sec ret\"$(rm)" + SECRET, CHESSLAB_BACKUP_BUCKET="")
        with self.assertRaises(B.BackupError) as ctx:
            B.validate_env(env)
        self.assertNotIn(SECRET, str(ctx.exception))
        self.assertIn("LITESTREAM_SECRET_ACCESS_KEY", str(ctx.exception))
        ok = B.validate_env(dict(ENV, CHESSLAB_BACKUP_BUCKET=""))
        self.assertEqual(ok["CHESSLAB_BACKUP_BUCKET"], B.DEFAULT_BUCKET)

    def test_file_round_trip_and_mode(self):
        path = os.path.join(self.tmp, "backup.env")
        B.write_private(path, B.render_env(ENV))
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(os.listdir(self.tmp), ["backup.env"])     # no temporary file left
        self.assertEqual(B.read_env(path), ENV)
        self.assertIsNone(B.read_env(os.path.join(self.tmp, "missing.env")))
        with open(path, "a") as fh:
            fh.write("# comment\nCHESSLAB_BACKUP_BUCKET='other-bucket'\n")
        self.assertEqual(B.read_env(path)["CHESSLAB_BACKUP_BUCKET"], "other-bucket")

    def test_config_has_no_keys(self):
        text = B.render_config("/var/lib/chesslab/chesslab.sqlite3", ENV)
        for line in ("  - path: /var/lib/chesslab/chesslab.sqlite3", "        bucket: chesslab-backups",
                     f"        endpoint: {ENV['CHESSLAB_BACKUP_ENDPOINT']}", "        region: auto",
                     "        retention: 72h", "        snapshot-interval: 24h", "        sync-interval: 1m"):
            self.assertIn(line + "\n", text)
        self.assertNotIn(SECRET, text)
        self.assertNotIn(KEY_ID, text)


class UnitFilesTest(TmpCase):
    def units(self):
        return {B.UNIT: B.render_backup_unit(install.SANDBOX, install.USER, install.DATA, install.systemd_quote,
                                             install.UNIT),
                B.GUARD_UNIT: B.render_guard_unit("/usr/bin/python3", "/opt/chesslab/app/deploy/install.py",
                                                  install.systemd_quote),
                B.GUARD_TIMER: B.render_guard_timer()}

    def test_backup_unit_is_sandboxed_like_the_server(self):
        unit = self.units()[B.UNIT]
        for line in ("User=chesslab", f"EnvironmentFile={B.ENV_PATH}", "ReadWritePaths=/var/lib/chesslab",
                     "CapabilityBoundingSet=", "Before=chesslab.service", f"ConditionPathExists=!{B.OVER_LIMIT_FLAG}",
                     'ExecStart="/usr/local/bin/litestream" "replicate" "-config" "/etc/chesslab/litestream.yml"',
                     *install.SANDBOX):
            self.assertIn("\n" + line + "\n", unit)
        guard = self.units()[B.GUARD_UNIT]
        self.assertIn('ExecStart="/usr/bin/python3" "-I" "/opt/chesslab/app/deploy/install.py" "backup-guard"', guard)
        self.assertIn("\nReadWritePaths=/var/lib/chesslab-backup\n", guard)
        self.assertIn("\nOnUnitActiveSec=1h\n", self.units()[B.GUARD_TIMER])

    @unittest.skipUnless(shutil.which("systemd-analyze"), "no systemd-analyze")
    def test_systemd_accepts_the_units(self):
        paths = []
        for name, text in self.units().items():
            paths.append(os.path.join(self.tmp, name))
            with open(paths[-1], "w") as fh:
                fh.write(text)
        res = subprocess.run(["systemd-analyze", "verify", *paths], capture_output=True, text=True)
        problems = [line for line in (res.stdout + res.stderr).splitlines()
                    if "chesslab-backup" in line and ("Unknown" in line or "Failed to parse" in line
                                                      or "Invalid" in line)]
        self.assertEqual(problems, [])


class GuardTest(TmpCase):
    def test_thresholds(self):
        gb = B.GB
        cases = [  # used, service, flag -> level, action
            (int(0.2 * gb), "active", False, "ok", None),
            (6 * gb, "active", False, "warn", None),
            (8 * gb, "active", False, "stop", "stop"),
            (9 * gb, "inactive", True, "stop", None),        # already stopped
            (1 * gb, "inactive", True, "stop", None),        # stays stopped until backup-on
            (1 * gb, "failed", False, "error", None),
        ]
        for used, service, flag, level, action in cases:
            with self.subTest(used=used, service=service, flag=flag):
                s = B.assess(used, None, None, service, flag, 1000.0)
                self.assertEqual((s["level"], s["action"]), (level, action))
        self.assertLess(B.WARN_BYTES, B.STOP_BYTES)
        self.assertLess(B.STOP_BYTES, B.LIMIT_BYTES)

    def test_failed_measurements(self):
        prev = None
        for i in range(B.FAILURES_BEFORE_ALARM):
            prev = B.assess(None, "cannot reach", prev or {"level": "ok", "bytes": 123}, "active", False, 1000.0 + i)
            self.assertEqual(prev["bytes"], 123)                  # the last known size stays
        self.assertEqual(prev["level"], "error")
        self.assertEqual(prev["failures"], B.FAILURES_BEFORE_ALARM)
        self.assertEqual(B.assess(5, None, prev, "active", False, 2000.0)["failures"], 0)

    def lister(self, pages, calls):
        def opener(req, timeout=None):
            calls.append(req)
            body = pages[len(calls) - 1]
            if isinstance(body, Exception):
                raise body
            return io.BytesIO(body.encode())
        return opener

    def page(self, sizes, token=None):
        ns = ' xmlns="http://s3.amazonaws.com/doc/2006-03-01/"'
        items = "".join(f"<Contents><Key>k{i}</Key><Size>{s}</Size><LastModified>2026-12-1{i}T10:00:00.000Z"
                        f"</LastModified></Contents>" for i, s in enumerate(sizes))
        more = f"<IsTruncated>true</IsTruncated><NextContinuationToken>{token}</NextContinuationToken>" if token \
            else "<IsTruncated>false</IsTruncated>"
        return f'<?xml version="1.0"?><ListBucketResult{ns}>{items}{more}</ListBucketResult>'

    def test_list_bucket_pages(self):
        calls = []
        opener = self.lister([self.page([10, 20], token="t/1+=="), self.page([5])], calls)
        total, count, newest = B.list_bucket(ENV, opener=opener)
        self.assertEqual((total, count), (35, 3))
        self.assertEqual(newest, datetime.datetime(2026, 12, 11, 10, tzinfo=datetime.timezone.utc).timestamp())
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0].full_url.startswith(ENV["CHESSLAB_BACKUP_ENDPOINT"] + "/chesslab-backups?list-type=2"))
        self.assertIn("continuation-token=t%2F1%2B%3D%3D", calls[1].full_url)
        auth = calls[0].get_header("Authorization")
        self.assertIn(f"Credential={KEY_ID}/", auth)
        self.assertIn("/auto/s3/aws4_request", auth)
        for req in calls:
            self.assertNotIn(SECRET, req.full_url + json.dumps(dict(req.header_items())))

    def test_list_bucket_errors(self):
        def http_error(code, xml):
            return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(xml.encode()))
        for exc, words in ((http_error(403, "<Error><Code>InvalidAccessKeyId</Code></Error>"), "Access Key ID"),
                           (http_error(403, "<Error><Code>SignatureDoesNotMatch</Code></Error>"), "Secret"),
                           (http_error(404, "<Error><Code>NoSuchBucket</Code></Error>"), "no bucket"),
                           (http_error(403, "<Error><Code>RequestTimeTooSkewed</Code></Error>"), "clock"),
                           (http_error(500, "oops"), "HTTP 500"),
                           (urllib.error.URLError("no route"), "cannot reach")):
            with self.subTest(words=words), self.assertRaises(B.BackupError) as ctx:
                B.list_bucket(ENV, opener=self.lister([exc], []))
            self.assertIn(words, str(ctx.exception))
            self.assertNotIn(SECRET, str(ctx.exception))

    def fake_run(self, commands, active="active"):
        def run(cmd, check=True, **kw):
            commands.append(cmd)
            out = active if cmd[:2] == ["systemctl", "is-active"] else \
                f"sync error: bad key {KEY_ID}\n" if cmd[0] == "journalctl" else ""
            return subprocess.CompletedProcess(cmd, 0, out, "")
        return run

    def test_guard_stops_the_backup_above_the_threshold(self):
        status_path, flag = os.path.join(self.tmp, "status.json"), os.path.join(self.tmp, "over-limit")
        commands, logs = [], []
        opener = self.lister([self.page([B.STOP_BYTES])], [])
        status = B.run_guard(self.fake_run(commands), logs.append, 0, ENV, opener=opener, status_path=status_path,
                             flag_path=flag)
        self.assertEqual(status["level"], "stop")
        self.assertTrue(os.path.exists(flag))
        self.assertIn(["systemctl", "disable", "--now", B.UNIT], commands)
        self.assertIn("STOPPED", logs[0])
        saved = B.read_status(status_path)
        self.assertEqual(saved["bytes"], B.STOP_BYTES)
        self.assertNotIn(KEY_ID, saved["recentError"])             # the log line is redacted
        # Next hour: still stopped, not stopped again.
        commands.clear()
        status = B.run_guard(self.fake_run(commands, "inactive"), logs.append, 0, ENV,
                             opener=self.lister([self.page([10])], []), status_path=status_path, flag_path=flag)
        self.assertEqual(status["level"], "stop")
        self.assertNotIn(["systemctl", "disable", "--now", B.UNIT], commands)

    def test_guard_when_backups_are_off(self):
        status_path = os.path.join(self.tmp, "status.json")
        with open(status_path, "w") as fh:
            fh.write("{}")
        old = B.ENV_PATH
        B.ENV_PATH = os.path.join(self.tmp, "none.env")
        try:
            self.assertIsNone(B.run_guard(self.fake_run([]), print, 0, status_path=status_path))
        finally:
            B.ENV_PATH = old
        self.assertFalse(os.path.exists(status_path))


class LitestreamTest(TmpCase):
    def test_arch(self):
        self.assertEqual(B.litestream_arch("aarch64", True), "arm64")
        self.assertEqual(B.litestream_arch("aarch64", False), "armv7")      # 32-bit Raspberry Pi OS, 64-bit kernel
        self.assertEqual(B.litestream_arch("armv7l", False), "armv7")
        self.assertEqual(B.litestream_arch("armv6l", False), "armv6")
        self.assertEqual(B.litestream_arch("x86_64", True), "amd64")
        with self.assertRaises(B.BackupError):
            B.litestream_arch("riscv64", True)
        self.assertEqual(set(B.LITESTREAM_ASSETS), set(B.LITESTREAM_SHA256))

    def test_checksums_are_well_formed(self):
        for arch, sha in B.LITESTREAM_SHA256.items():
            self.assertTrue(sha == "" or B.SHA256_HEX.fullmatch(sha), arch)

    def test_checksums_are_pinned(self):
        for sha in B.LITESTREAM_SHA256.values():
            self.assertRegex(sha, B.SHA256_HEX)

    def archive(self, script: bytes) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            info = tarfile.TarInfo("litestream")
            info.size, info.mode = len(script), 0o755
            tar.addfile(info, io.BytesIO(script))
        return buf.getvalue()

    def pinned(self, sha):
        old = dict(B.LITESTREAM_SHA256)
        B.LITESTREAM_SHA256.update({k: sha for k in old})
        self.addCleanup(B.LITESTREAM_SHA256.update, old)

    def test_refuses_without_a_pinned_checksum(self):
        self.pinned("")
        binary = os.path.join(self.tmp, "litestream")
        with self.assertRaises(B.BackupError) as ctx:
            B.install_litestream(print, binary=binary, opener=lambda *a, **k: self.fail("downloaded"), arch="arm64")
        self.assertIn("no pinned SHA-256", str(ctx.exception))
        self.assertFalse(os.path.exists(binary))

    def test_installs_only_a_matching_download(self):
        data = self.archive(b"#!/bin/sh\necho " + B.LITESTREAM_VERSION.encode() + b"\n")
        binary = os.path.join(self.tmp, "litestream")
        urls = []

        def opener(url, timeout=None):
            urls.append(url)
            return io.BytesIO(data)

        self.pinned("0" * 64)
        with self.assertRaises(B.BackupError) as ctx:
            B.install_litestream(print, binary=binary, opener=opener, arch="arm64")
        self.assertIn("does not match", str(ctx.exception))
        self.assertFalse(os.path.exists(binary))
        self.pinned(hashlib.sha256(data).hexdigest())
        logs = []
        B.install_litestream(logs.append, binary=binary, opener=opener, arch="arm64")
        self.assertEqual(urls[-1], "https://github.com/benbjohnson/litestream/releases/download/"
                                   f"{B.LITESTREAM_VERSION}/litestream-{B.LITESTREAM_VERSION}-linux-arm64.tar.gz")
        self.assertEqual(B.installed_version(binary), B.LITESTREAM_VERSION)
        self.assertIn("SHA-256 checked", logs[-1])
        B.install_litestream(logs.append, binary=binary, opener=lambda *a, **k: self.fail("downloaded again"))
        self.assertIn("already installed", logs[-1])


class RestoreTest(TmpCase):
    def make_db(self, path):
        db = Database(path)
        db.create_user("alice", "x")
        db.close()

    def test_check_database(self):
        good = os.path.join(self.tmp, "good.sqlite3")
        self.make_db(good)
        info = B.check_database(good)
        self.assertEqual(info["users"], 1)
        self.assertEqual(info["schema"], len(MIGRATIONS))
        junk = os.path.join(self.tmp, "junk.sqlite3")
        with open(junk, "wb") as fh:
            fh.write(b"not a database" * 100)
        other = os.path.join(self.tmp, "other.sqlite3")
        sqlite3.connect(other).execute("CREATE TABLE t (x)").connection.close()
        for path in (junk, other):
            with self.subTest(path=path), self.assertRaises(B.BackupError):
                B.check_database(path)

    def test_swap_in_and_back(self):
        db = os.path.join(self.tmp, "chesslab.sqlite3")
        for suffix in ("", "-wal", "-shm"):
            with open(db + suffix, "w") as fh:
                fh.write("old" + suffix)
        os.makedirs(B.shadow_dir(db))
        restored = os.path.join(self.tmp, "r", "x.sqlite3")
        os.makedirs(os.path.dirname(restored))
        with open(restored, "w") as fh:
            fh.write("new")
        old = B.swap_in(restored, db, "S", os.getuid(), os.getgid())
        self.assertEqual(old, db + ".before-restore-S")
        self.assertEqual(open(db).read(), "new")
        self.assertEqual(open(old + "-wal").read(), "old-wal")     # the WAL goes with its database
        self.assertFalse(os.path.exists(db + "-wal"))
        self.assertFalse(os.path.exists(B.shadow_dir(db)))
        self.assertEqual(stat.S_IMODE(os.stat(db).st_mode), 0o640)
        B.swap_back(db, old, "S")
        self.assertEqual(open(db).read(), "old")
        self.assertEqual(open(db + "-wal").read(), "old-wal")
        self.assertEqual(open(db + ".failed-restore-S").read(), "new")

    def test_restore_command(self):
        out = os.path.join(self.tmp, "out.sqlite3")
        seen = {}

        def run(cmd, **kw):
            seen.update(cmd=cmd, env=kw["env"])
            open(out, "w").close()
            return subprocess.CompletedProcess(cmd, 0, "", "")

        B.restore_to(ENV, "/var/lib/chesslab/chesslab.sqlite3", out, "2026-12-10T15:30:00Z", run=run)
        self.assertEqual(seen["cmd"], [B.BINARY, "restore", "-config", B.CONFIG_PATH, "-o", out, "-timestamp",
                                       "2026-12-10T15:30:00Z", "/var/lib/chesslab/chesslab.sqlite3"])
        self.assertEqual(seen["env"]["LITESTREAM_SECRET_ACCESS_KEY"], SECRET)     # by environment, not argv
        self.assertNotIn(SECRET, " ".join(seen["cmd"]))

        def failing(cmd, **kw):
            return subprocess.CompletedProcess(cmd, 1, "", f"no generations found (key {KEY_ID})")
        with self.assertRaises(B.BackupError) as ctx:
            B.restore_to(ENV, "/db", os.path.join(self.tmp, "nope"), run=failing)
        self.assertIn("no generations", str(ctx.exception))
        self.assertNotIn(KEY_ID, str(ctx.exception))

    def test_restore_time(self):
        self.assertEqual(install.restore_time("2026-12-10T15:30:00Z"), "2026-12-10T15:30:00Z")
        self.assertEqual(install.restore_time("2026-12-10T18:30+03:00"), "2026-12-10T15:30:00Z")
        self.assertIsNone(install.restore_time(None))
        with self.assertRaises(install.InstallError):
            install.restore_time("yesterday")

    def test_local_people(self):
        path = os.path.join(self.tmp, "c.sqlite3")
        self.assertEqual(install.local_people(path), 0)
        self.make_db(path)
        self.assertEqual(install.local_people(path), 1)


class InstallStepTest(TmpCase):
    def test_backups_off_is_one_line_and_does_nothing(self):
        saved = (B.ENV_PATH, B.UNIT_DIR, install.run)
        B.ENV_PATH, B.UNIT_DIR = os.path.join(self.tmp, "none.env"), self.tmp
        install.run = lambda *a, **k: self.fail("ran a command")
        logs = []
        old_log = install.log
        install.log = logs.append
        try:
            install.backup_step({}, types.SimpleNamespace(dry_run=False))
        finally:
            B.ENV_PATH, B.UNIT_DIR, install.run = saved
            install.log = old_log
        self.assertEqual(len(logs), 1)
        self.assertIn("backup-setup", logs[0])

    def test_backup_errors_do_not_fail_the_update(self):
        path = os.path.join(self.tmp, "bad.env")
        with open(path, "w") as fh:
            fh.write("LITESTREAM_ACCESS_KEY_ID=x\n")
        saved, old_log = B.ENV_PATH, install.log
        B.ENV_PATH = path
        logs = []
        install.log = logs.append
        try:
            install.backup_step({}, types.SimpleNamespace(dry_run=False))     # must not raise
        finally:
            B.ENV_PATH, install.log = saved, old_log
        self.assertTrue(logs[0].startswith("Backups: ERROR"))


class MonitorTest(TmpCase):
    def monitor(self):
        events = []
        server = types.SimpleNamespace(db=Database(":memory:"), watch=types.SimpleNamespace(
            record=lambda kind, **kw: events.append((kind, kw.get("data")))))
        return BackupMonitor(server, os.path.join(self.tmp, "status.json")), events

    def write(self, monitor, **fields):
        status = B.assess(fields.pop("used", 100), None, None, fields.pop("service", "active"),
                          fields.pop("flag", False), fields.pop("now", 1000.0), 900.0, 3)
        with open(monitor.path, "w") as fh:
            json.dump(status, fh)
        os.utime(monitor.path, (status["checkedAt"], status["checkedAt"] + len(json.dumps(status))))

    def test_off_and_on(self):
        mon, events = self.monitor()
        self.assertEqual(mon.to_json(), {"enabled": False})
        self.write(mon)
        data = mon.to_json(now=1100.0)
        self.assertEqual((data["enabled"], data["level"], data["bytes"], data["limitBytes"]), (True, "ok", 100, B.LIMIT_BYTES))
        self.assertEqual(data["lastUpload"], 900000)
        self.assertEqual(mon.to_json(now=1000.0 + 4 * 3600)["level"], "stale")
        with open(mon.path, "w") as fh:
            fh.write("not json")
        data = mon.to_json(now=1100.0)
        self.assertEqual((data["enabled"], data["level"]), (True, "error"))
        self.assertIn("not a status file", data["error"])

    def test_unreadable_file_is_an_error_not_off(self):
        mon, _ = self.monitor()
        self.write(mon)

        def denied(*args, **kwargs):
            raise PermissionError(13, "Permission denied")
        with unittest.mock.patch("builtins.open", denied):
            data = mon.to_json(now=1100.0)
        self.assertEqual((data["enabled"], data["level"]), (True, "error"))
        self.assertIn("cannot read", data["error"])

    def test_one_event_per_change(self):
        mon, events = self.monitor()
        mon.tick(now=1000.0)
        self.assertEqual(events, [])                   # off: nothing to say
        self.write(mon, used=6 * B.GB, now=2000.0)
        mon.tick(now=2000.0)
        mon._next_check = 0
        mon.tick(now=2001.0)
        self.assertEqual([e[0] for e in events], ["backup_warn"])
        self.assertEqual(events[0][1]["bytes"], 6 * B.GB)
        self.write(mon, used=9 * B.GB, now=3000.0)
        mon._next_check = 0
        mon.tick(now=3000.0)
        self.write(mon, used=1 * B.GB, now=4000.0)
        mon._next_check = 0
        mon.tick(now=4000.0)
        self.assertEqual([e[0] for e in events], ["backup_warn", "backup_stop", "backup_ok"])
        self.assertEqual(mon.s.db.get_setting("backup_alert"), "ok")


class AdminStatusTest(ServerTestCase):
    async def test_admin_status_has_backup(self):
        self.server.backups.path = os.path.join(self.tmp.name, "status.json")
        token, _ = await self.register("alice")
        status = (await http(self.port, "GET", "/api/admin/status", token=token)).json()
        self.assertEqual(status["backup"], {"enabled": False})
        with open(self.server.backups.path, "w") as fh:
            json.dump(B.assess(123, None, None, "active", False, time.time()), fh)
        status = (await http(self.port, "GET", "/api/admin/status", token=token)).json()
        self.assertEqual((status["backup"]["level"], status["backup"]["bytes"]), ("ok", 123))


if __name__ == "__main__":
    unittest.main()


class StatusFileProblemTest(TmpCase):
    def test_problems(self):
        path = os.path.join(self.tmp, "status.json")
        self.assertIn("backup-guard", install.status_file_problem(path, gid=12345))
        with open(path, "w") as fh:
            fh.write("{}")
        os.chmod(self.tmp, 0o755)
        os.chmod(path, 0o640)
        self.assertIn("cannot read", install.status_file_problem(path, gid=os.stat(path).st_gid + 1))
        self.assertIsNone(install.status_file_problem(path, gid=os.stat(path).st_gid))
        os.chmod(self.tmp, 0o750)
        self.assertIn("closed", install.status_file_problem(path, gid=os.stat(path).st_gid))
class StatusFileModeTest(TmpCase):
    def test_status_file_is_readable_by_the_server(self):
        path = os.path.join(self.tmp, "guard", "status.json")
        B.write_status(B.assess(1, None, None, "active", False, 1000.0), path=path)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o644)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode) & 0o005, 0o005)
        os.chmod(path, 0o600)       # an older install, or a hand edit: the next write opens it again
        B.write_status(B.assess(2, None, None, "active", False, 1001.0), path=path)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o644)


class LogLineTest(unittest.TestCase):
    def test_only_errors_count(self):
        warn = ('time=2026-12-11T12:52:47.951+01:00 level=WARN msg="init: cannot determine last wal position, '
                'clearing generation" db=/var/lib/chesslab/chesslab.sqlite3 error="primary wal header: EOF"')
        self.assertFalse(B.is_error_line(warn))
        self.assertFalse(B.is_error_line('time=x level=INFO msg="snapshot written" db=/x'))
        self.assertTrue(B.is_error_line('time=x level=ERROR msg="sync error" error="AccessDenied"'))
        self.assertTrue(B.is_error_line("chesslab-backup.service: Failed with result 'exit-code'."))
        run = lambda *a, **k: types.SimpleNamespace(stdout=warn + "\n")
        self.assertIsNone(B.last_log_error(run, {}))
