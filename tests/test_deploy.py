"""Tests for deploy/install.py: the parts that do not need root or a running systemd."""

import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("chesslab_install", os.path.join(ROOT, "deploy", "install.py"))
install = importlib.util.module_from_spec(spec)
spec.loader.exec_module(install)


class FindOldServerTest(unittest.TestCase):
    def test_recognises_server_command_lines(self):
        cases = {
            ("python3", "-m", "chesslab", "serve", "--port", "9000"): (["serve", "--port", "9000"], False),
            ("/usr/bin/python3", "-m", "chesslab", "-v", "serve"): (["serve"], True),
            ("/home/pi/.local/bin/chesslab", "serve", "--db", "x.db"): (["serve", "--db", "x.db"], False),
            ("python3", "/home/pi/learning-chess/chesslab/__main__.py", "serve"): (["serve"], False),
        }
        for cmdline, expected in cases.items():
            with self.subTest(cmdline=cmdline):
                self.assertEqual(install.serve_args_from_cmdline(list(cmdline)), expected)

    def test_ignores_other_processes(self):
        for cmdline in (["python3", "-m", "chesslab", "bridge", "--token", "x"], ["nginx", "serve"],
                        ["python3", "-m", "http.server"], ["bash", "-c", "grep chesslab serve"]):
            with self.subTest(cmdline=cmdline):
                self.assertIsNone(install.serve_args_from_cmdline(cmdline))

    def test_parses_old_flags_with_the_real_parser(self):
        args = install.parse_serve(["serve", "--port", "9000", "--db", "d/x.db", "--bot", "Berserk=/home/pi/b",
                                    "--trust-proxy"])
        self.assertEqual((args.port, args.db, args.bot, args.trust_proxy), (9000, "d/x.db", ["Berserk=/home/pi/b"], True))

    def test_cgroups(self):
        self.assertEqual(install.unit_of_cgroup("0::/system.slice/chess.service\n"), ("system", "chess.service"))
        self.assertEqual(install.unit_of_cgroup(
            "0::/user.slice/user-1000.slice/user@1000.service/app.slice/chess.service\n"), ("user", "chess.service"))
        self.assertEqual(install.unit_of_cgroup("0::/user.slice/user-1000.slice/session-3.scope\n"), (None, None))
        self.assertEqual(install.unit_of_cgroup(
            "0::/user.slice/user-1000.slice/user@1000.service/tmux-spawn-1.scope\n"), (None, None))

    def test_cron_lines_are_commented_not_removed(self):
        text = "# m h dom mon dow command\n@reboot cd /home/pi/lc && python3 -m chesslab serve --port 8080\n" \
               "0 3 * * * /home/pi/backup.sh\n"
        new, changed = install.disable_cron_lines(text)
        self.assertEqual(changed, 1)
        self.assertIn("0 3 * * * /home/pi/backup.sh", new)
        self.assertIn("# disabled by chesslab deploy/install.py (now chesslab.service): @reboot cd", new)
        self.assertEqual(install.disable_cron_lines(new), (new, 0))


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_relative_paths_become_absolute(self):
        os.makedirs(os.path.join(self.tmp, "engines"))
        path = os.path.join(self.tmp, "engines", "eng")
        open(path, "w").close()
        cmd, copies = install.relocate(["engines/eng", "--threads", "1"], self.tmp, "Eng", dry_run=True)
        self.assertEqual(copies, [])
        self.assertEqual(cmd, [path, "--threads", "1"])

    def test_home_paths_are_copied_out(self):
        old = install.PRIVATE_ROOTS
        install.PRIVATE_ROOTS = (self.tmp + "/",)
        try:
            path = os.path.join(self.tmp, "berserk")
            open(path, "w").close()
            cmd, copies = install.relocate([path], "/", "Ber serk", dry_run=True)
        finally:
            install.PRIVATE_ROOTS = old
        self.assertEqual(cmd, ["/opt/chesslab/engines/Ber_serk/berserk"])
        self.assertEqual(copies, [(path, "/opt/chesslab/engines/Ber_serk/berserk")])

    def test_commands_in_path_are_left_alone(self):
        self.assertEqual(install.relocate(["stockfish"], self.tmp, "x", dry_run=True), (["stockfish"], []))
        self.assertEqual(install.command_list("builtin"), ["builtin"])
        self.assertEqual(install.command_list("/a/b --x 'y z'"), ["/a/b", "--x", "y z"])

    def test_engine_handshake(self):
        ok, name = install.check_engine_here([sys.executable, "-m", "chesslab.engine"])
        self.assertTrue(ok, name)
        ok, detail = install.check_engine_here([os.path.join(self.tmp, "missing")])
        self.assertFalse(ok)
        ok, detail = install.check_engine_here([sys.executable, "-c", "print('hello')"], timeout=5)
        self.assertFalse(ok)

    def test_bots_file_rewrite_keeps_everything_else(self):
        src, dest = os.path.join(self.tmp, "bots.json"), os.path.join(self.tmp, "out.json")
        data = {"bots": [{"name": "A", "command": "/home/pi/a", "profiles": [{"id": "p", "options": {"Hash": 16}}]},
                         {"name": "B", "command": "stockfish", "enabled": False}], "note": "x"}
        with open(src, "w") as fh:
            json.dump(data, fh)
        install.rewrite_bots_file(src, dest, {"A": ["/opt/chesslab/engines/A/a"]})
        with open(dest) as fh:
            out = json.load(fh)
        data["bots"][0]["command"] = ["/opt/chesslab/engines/A/a"]
        self.assertEqual(out, data)


class UnitTest(unittest.TestCase):
    def args(self, *argv):
        return install.parse_serve(["serve", *argv])

    def test_serve_args_keep_old_flags_and_move_the_db(self):
        args = self.args("--host", "127.0.0.1", "--port", "9000", "--db", "/home/pi/x.db", "--bots", "/home/pi/b.json",
                         "--bot", "Ber=/home/pi/ber", "--closed", "--public-url", "https://x.opentunnel.xyz",
                         "--secure-cookies", "--analysis-depth", "12", "--workers", "2")
        out = install.new_serve_args(args, {"--bot Ber": ["/opt/chesslab/engines/Ber/ber"]})
        self.assertEqual(out, ["serve", "--host", "127.0.0.1", "--port", "9000", "--db", install.DB,
                               "--bot", "Ber=/opt/chesslab/engines/Ber/ber", "--analysis-depth", "12",
                               "--workers", "2", "--secure-cookies", "--public-url", "https://x.opentunnel.xyz",
                               "--closed"])
        reparsed = install.parse_serve(out)
        self.assertIsNone(reparsed.bots)        # bots.json now sits next to the new database

    def test_proxy_protocol_flag(self):
        args = install.new_serve_args(self.args("--port", "9000", "--proxy-protocol"), {})
        self.assertIn("--proxy-protocol", args)
        self.assertTrue(install.parse_serve(args).proxy_protocol)
        base = ["serve", "--port", "9000"]
        on = install.with_proxy_protocol(base, True)
        self.assertEqual(on, base + ["--proxy-protocol"])
        self.assertEqual(install.with_proxy_protocol(on, True), on)       # not added twice
        self.assertEqual(install.with_proxy_protocol(on, False), base)

    def test_unit_quoting(self):
        self.assertEqual(install.systemd_quote('a b%c$d"e\\f'), '"a b%%c$$d\\"e\\\\f"')

    def test_unit_contents(self):
        unit = install.render_unit(["serve", "--port", "8080", "--public-url", "https://a.b/?x=1%"], True, 8080)
        self.assertIn('ExecStart="/usr/bin/python3" "-m" "chesslab" "-v" "serve" "--port" "8080" '
                      '"--public-url" "https://a.b/?x=1%%"', unit)
        for line in ("User=chesslab", "ProtectSystem=strict", "ProtectHome=yes", "NoNewPrivileges=yes",
                     "CapabilityBoundingSet=", "StateDirectory=chesslab", "WorkingDirectory=/opt/chesslab/app"):
            self.assertIn("\n" + line + "\n", unit)
        self.assertNotIn("ProcSubset", unit)      # /proc/meminfo and loadavg are read by the admin page
        self.assertIn("/usr/games", unit)         # Debian's stockfish
        low = install.render_unit(["serve", "--port", "80"], False, 80)
        self.assertIn("CapabilityBoundingSet=CAP_NET_BIND_SERVICE", low)

    @unittest.skipUnless(shutil.which("systemd-analyze"), "no systemd-analyze")
    def test_systemd_accepts_the_unit(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        path = os.path.join(tmp, "chesslab.service")
        with open(path, "w") as fh:
            fh.write(install.render_unit(["serve"], False, 8080))
        res = subprocess.run(["systemd-analyze", "verify", path], capture_output=True, text=True)
        problems = [line for line in (res.stdout + res.stderr).splitlines()
                    if "chesslab.service" in line and ("Unknown" in line or "Failed to parse" in line
                                                       or "Invalid" in line)]
        self.assertEqual(problems, [])


class DataTest(unittest.TestCase):
    def test_sqlite_copy_includes_uncheckpointed_writes(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        src, dest = os.path.join(tmp, "a.db"), os.path.join(tmp, "b.db")
        conn = sqlite3.connect(src)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE t (x)")
        conn.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(100)])
        conn.commit()                              # still in the -wal file, the server keeps it open
        install.sqlite_copy(src, dest)
        conn.close()
        copy = sqlite3.connect(dest)
        self.assertEqual(copy.execute("SELECT COUNT(*) FROM t").fetchone()[0], 100)
        copy.close()

    def test_health_url(self):
        self.assertEqual(install.health_url("0.0.0.0", 8080), "http://127.0.0.1:8080/api/health")
        self.assertEqual(install.health_url("::1", 81), "http://[::1]:81/api/health")


if __name__ == "__main__":
    unittest.main()
