#!/usr/bin/env python3
"""Install ChessLab as a sandboxed systemd service, move an existing server over, and roll back.

    sudo python3 deploy/install.py            # first install, or update after `git pull`
    sudo python3 deploy/install.py --dry-run  # only show what would happen
    sudo python3 deploy/install.py status
    sudo python3 deploy/install.py rollback   # back to how the server ran before

    sudo python3 deploy/install.py backup-setup     # off-site backups to Cloudflare R2 (asks for the keys)
    sudo python3 deploy/install.py backup-on|off    # start them again / stop them and forget the keys
    sudo python3 deploy/install.py backup-guard     # measure the bucket now (a timer does it hourly)
    sudo python3 deploy/install.py backup-restore [--test] [--at TIME]

What the first install does:

1. Finds the server that runs now (a process `chesslab serve`, its systemd unit or crontab line)
   and reads its command line: port, host, database, engines and every other flag stay the same.
2. Creates the system user `chesslab` (no login, no home), copies the code to /opt/chesslab/app
   (owned by root: the server cannot change its own code) and engines that live in a home directory
   to /opt/chesslab/engines.
3. Checks every engine inside the same sandbox the service will have. If one does not start there,
   it stops here and nothing of the old setup has been touched.
4. Stops the old server, copies the database (consistent sqlite backup) and bots.json to
   /var/lib/chesslab, and starts chesslab.service. The old files stay where they were.
5. Waits for /api/health. If the new service does not answer, it rolls back by itself.

The service can write only to /var/lib/chesslab: the rest of the system is read-only for it, home
directories are invisible, and it cannot gain privileges (see SANDBOX below).

Standard library only; Python 3.11+.
"""

from __future__ import annotations

import argparse
import datetime
import getpass
import grp
import importlib.util
import json
import os
import pwd
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)

USER = "chesslab"
UNIT = "chesslab.service"
OPT = "/opt/chesslab"
APP = f"{OPT}/app"
ENGINES = f"{OPT}/engines"
DATA = "/var/lib/chesslab"
DB = f"{DATA}/chesslab.sqlite3"
BOTS = f"{DATA}/bots.json"
STATE_DIR = "/var/lib/chesslab-install"      # root only: what the old setup looked like, for rollback
STATE = f"{STATE_DIR}/state.json"
UNIT_PATH = f"/etc/systemd/system/{UNIT}"
PYTHON = "/usr/bin/python3"       # replaced by the interpreter the old server ran with, see pick_python()
# systemd's default PATH lacks /usr/games, where Debian puts stockfish.
SERVICE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/games:/usr/games"
PRIVATE_ROOTS = ("/home/", "/root/", "/run/user/")   # invisible to the service (ProtectHome=yes)


def _load_backups():
    """deploy/backups.py, loaded by path: the installer runs with `python3 -I`, without its folder on sys.path."""
    spec = importlib.util.spec_from_file_location("chesslab_deploy_backups", os.path.join(HERE, "backups.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


B = _load_backups()

# The sandbox. The same list goes into the unit file and into the engine check (systemd-run -p).
SANDBOX = [
    "NoNewPrivileges=yes",
    "ProtectSystem=strict",
    "ProtectHome=yes",
    "PrivateTmp=yes",
    "PrivateDevices=yes",
    "ProtectKernelTunables=yes",
    "ProtectKernelModules=yes",
    "ProtectKernelLogs=yes",
    "ProtectControlGroups=yes",
    "ProtectClock=yes",
    "ProtectHostname=yes",
    "ProtectProc=invisible",
    "RestrictSUIDSGID=yes",
    "RestrictRealtime=yes",
    "RestrictNamespaces=yes",
    "LockPersonality=yes",
    "RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX",
    "SystemCallArchitectures=native",
    "SystemCallFilter=@system-service",
    "SystemCallFilter=~@privileged",
    "SystemCallErrorNumber=EPERM",
    "UMask=0027",
]


class InstallError(Exception):
    pass


def log(msg: str = "") -> None:
    print(msg, flush=True)


def run(cmd: list[str], check: bool = True, capture: bool = True, input: str | None = None):
    try:
        result = subprocess.run(cmd, capture_output=capture, text=True, input=input)
    except FileNotFoundError:
        if check:
            raise InstallError(f"{cmd[0]} is not installed")
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]}: not installed")
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise InstallError(f"{' '.join(cmd)} failed ({result.returncode}): {detail}")
    return result


# ----------------------------------------------------------------------------- finding the old server

def serve_args_from_cmdline(cmdline: list[str]) -> tuple[list[str], bool] | None:
    """('serve' and its flags, verbose) from a process command line, or None if it is not a chesslab server.

    Accepts `python3 -m chesslab serve ...`, `chesslab serve ...` (pip script) and
    `python3 .../chesslab/__main__.py serve ...`.
    """
    if "serve" not in cmdline:
        return None
    i = cmdline.index("serve")
    before = cmdline[:i]
    if not any(t == "chesslab" or t.endswith("/chesslab") or t.endswith("chesslab/__main__.py") for t in before):
        return None
    verbose = any(t in ("-v", "--verbose") for t in before)
    return cmdline[i:], verbose


def parse_serve(argv: list[str]) -> argparse.Namespace:
    sys.path.insert(0, REPO)
    from chesslab.__main__ import build_parser
    args = build_parser().parse_args(argv)
    if args.command != "serve":
        raise InstallError(f"not a serve command line: {argv}")
    return args


def unit_of_cgroup(text: str) -> tuple[str | None, str | None]:
    """(kind, unit) of a process from /proc/PID/cgroup: ('system', 'x.service'), ('user', 'x.service') or
    (None, None) when it was started by hand (a login session, tmux, nohup, cron)."""
    for line in text.splitlines():
        path = line.split(":", 2)[-1]
        parts = [p for p in path.split("/") if p]
        if not parts:
            continue
        last = parts[-1]
        if not last.endswith(".service"):
            return None, None
        if any(p.startswith("user@") and p.endswith(".service") for p in parts[:-1]):
            return "user", last
        if parts[0] == "system.slice":
            return "system", last
        return None, None
    return None, None


def find_processes() -> list[dict]:
    found = []
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) == os.getpid():
            continue
        try:
            with open(f"/proc/{name}/cmdline", "rb") as fh:
                cmdline = [p.decode(errors="replace") for p in fh.read().split(b"\0") if p]
            parsed = serve_args_from_cmdline(cmdline)
            if parsed is None:
                continue
            cwd = os.readlink(f"/proc/{name}/cwd")
            uid = os.stat(f"/proc/{name}").st_uid
            with open(f"/proc/{name}/cgroup") as fh:
                kind, unit = unit_of_cgroup(fh.read())
        except (OSError, ValueError):
            continue
        found.append({"pid": int(name), "cmdline": cmdline, "serve": parsed[0], "verbose": parsed[1], "cwd": cwd,
                      "uid": uid, "user": pwd.getpwuid(uid).pw_name, "unit_kind": kind, "unit": unit})
    return found


def unit_files_mentioning_chesslab(user: str | None = None) -> list[str]:
    """Installed system units (other than ours) whose ExecStart runs `chesslab ... serve`."""
    units = []
    result = run(["systemctl", "list-unit-files", "--type=service", "--no-legend", "--no-pager"], check=False)
    for line in (result.stdout or "").splitlines():
        name = line.split()[0] if line.split() else ""
        if not name.endswith(".service") or name == UNIT or "@" in name:
            continue
        text = run(["systemctl", "cat", name], check=False).stdout or ""
        if re.search(r"chesslab.*\bserve\b", text):
            units.append(name)
    return units


def crontab_lines(user: str) -> str | None:
    result = run(["crontab", "-l", "-u", user], check=False)
    return result.stdout if result.returncode == 0 else None


def disable_cron_lines(text: str) -> tuple[str, int]:
    """Comment out lines that start a chesslab server (e.g. @reboot), so it does not come back after a reboot."""
    out, changed = [], 0
    for line in text.splitlines():
        if not line.lstrip().startswith("#") and re.search(r"chesslab.*\bserve\b", line):
            out.append("# disabled by chesslab deploy/install.py (now chesslab.service): " + line)
            changed += 1
        else:
            out.append(line)
    return "\n".join(out) + ("\n" if text.endswith("\n") or out else ""), changed


def pick_python(old: dict | None) -> str:
    """/usr/bin/python3 if it is 3.11+ (survives Python upgrades), else the interpreter the old server ran with."""
    candidates = [PYTHON]
    if old is not None:
        try:
            candidates.append(os.readlink(f"/proc/{old['pid']}/exe"))
        except OSError:
            pass
    candidates.append(sys.executable)
    for exe in candidates:
        if not exe or exe.startswith(PRIVATE_ROOTS) or not os.access(exe, os.X_OK):
            continue
        ok = run([exe, "-c", "import sys; print(sys.version_info >= (3, 11))"], check=False)
        if ok.stdout.strip() == "True":
            return exe
    raise InstallError("no Python 3.11+ outside the home directories was found (the service cannot see /home). "
                       "Install it system-wide, e.g. sudo apt install python3")


# ----------------------------------------------------------------------------- engines

def command_list(command) -> list[str]:
    if isinstance(command, list):
        return list(command)
    if command in ("builtin", "chesslab"):
        return ["builtin"]
    return shlex.split(command)


def resolve_parts(cmd: list[str], cwd: str) -> list[tuple[int, str, bool]]:
    """Command parts that are files: (position, absolute path, hidden from the service).

    Relative paths are made absolute (the service runs in /opt/chesslab/app, not in the old directory);
    files under /home, /root or /run/user are hidden from the service (ProtectHome=yes) and get copied.
    """
    result = []
    for i, part in enumerate(cmd):
        if os.path.isabs(part):
            candidate = part
        elif "/" in part:
            candidate = os.path.normpath(os.path.join(cwd, part))
        else:
            continue
        if os.path.isfile(candidate):
            result.append((i, candidate, candidate.startswith(PRIVATE_ROOTS)))
    return result


def relocate(cmd: list[str], cwd: str, bot_name: str, dry_run: bool) -> tuple[list[str], list[tuple[str, str]]]:
    """Make an engine command work for the service: absolute paths, and files that live in a home
    directory copied to /opt/chesslab/engines/<bot>/. Returns the new command and the copies."""
    cmd = list(cmd)
    copies = []
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", bot_name) or "engine"
    for i, src, hidden in resolve_parts(cmd, cwd):
        if not hidden:
            cmd[i] = src
            continue
        dest = os.path.join(ENGINES, safe, os.path.basename(src))
        copies.append((src, dest))
        cmd[i] = dest
        if not dry_run:
            os.makedirs(os.path.dirname(dest), mode=0o755, exist_ok=True)
            shutil.copy2(src, dest)
            os.chown(dest, 0, 0)
            os.chmod(dest, 0o755 if os.access(src, os.X_OK) else 0o644)
    return cmd, copies


def check_engine_here(cmd: list[str], timeout: float = 15.0) -> tuple[bool, str]:
    """Start a UCI engine, wait for uciok, quit. Runs inside the sandbox (see check_engines)."""
    import queue
    import threading
    if cmd == ["builtin"]:
        cmd = [sys.executable, "-m", "chesslab.engine"]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True)
    except OSError as exc:
        return False, str(exc)
    lines: queue.Queue = queue.Queue()

    def reader():
        for line in proc.stdout:
            lines.put(line.strip())
        lines.put(None)

    threading.Thread(target=reader, daemon=True).start()
    try:
        proc.stdin.write("uci\n")
        proc.stdin.flush()
        deadline = time.monotonic() + timeout
        name = cmd[0]
        while True:
            try:
                line = lines.get(timeout=max(0.01, deadline - time.monotonic()))
            except queue.Empty:
                return False, "no uciok within %.0f s" % timeout
            if line is None:
                return False, "the engine exited before uciok"
            if line.startswith("id name "):
                name = line[8:]
            if line == "uciok":
                return True, name
    except OSError as exc:
        return False, str(exc)
    finally:
        try:
            proc.stdin.write("quit\n")
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()


def check_engines(commands: dict[str, list[str]], dry_run: bool, python: str = PYTHON) -> None:
    """Start every engine as the chesslab user inside the service's sandbox."""
    if dry_run or not commands:
        return
    props = [f"-p{p}" for p in SANDBOX] + [f"-pUser={USER}", f"-pGroup={USER}", f"-pWorkingDirectory={APP}",
                                           f"-pEnvironment=PATH={SERVICE_PATH}", "-pStateDirectory=chesslab"]
    failed = []
    for name, cmd in commands.items():
        result = run(["systemd-run", "--quiet", "--wait", "--pipe", "--collect", *props,
                      python, "-I", f"{APP}/deploy/install.py", "check-engine", json.dumps(cmd)], check=False)
        out = (result.stdout or "").strip() or (result.stderr or "").strip()
        if result.returncode == 0:
            log(f"   ok  {name}: {out}")
        else:
            log(f"   FAIL {name}: {out}")
            failed.append(name)
    if failed:
        raise InstallError("these engines do not start inside the sandbox: " + ", ".join(failed) +
                           ". Nothing of the old setup was changed.")


# ----------------------------------------------------------------------------- the unit

def systemd_quote(arg: str) -> str:
    escaped = arg.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    return f'"{escaped}"'


def render_unit(serve_args: list[str], verbose: bool, port: int, python: str = PYTHON) -> str:
    exec_args = [python, "-m", "chesslab"] + (["-v"] if verbose else []) + serve_args
    caps = ["AmbientCapabilities=CAP_NET_BIND_SERVICE", "CapabilityBoundingSet=CAP_NET_BIND_SERVICE"] \
        if port < 1024 else ["CapabilityBoundingSet=", "AmbientCapabilities="]
    lines = [
        "# Written by deploy/install.py. Edit the installer, not this file: an update rewrites it.",
        "[Unit]",
        "Description=ChessLab chess server",
        "After=network-online.target",
        "Wants=network-online.target",
        "",
        "[Service]",
        "Type=simple",
        f"User={USER}",
        f"Group={USER}",
        f"WorkingDirectory={APP}",
        f"Environment=PATH={SERVICE_PATH}",
        "Environment=PYTHONDONTWRITEBYTECODE=1",
        "Environment=PYTHONUNBUFFERED=1",
        "ExecStart=" + " ".join(systemd_quote(a) for a in exec_args),
        "Restart=on-failure",
        "RestartSec=3",
        "TimeoutStopSec=20",
        "StateDirectory=chesslab",
        "StateDirectoryMode=0750",
        *caps,
        *SANDBOX,
        "",
        "[Install]",
        "WantedBy=multi-user.target",
        "",
    ]
    return "\n".join(lines)


def new_serve_args(args: argparse.Namespace, engine_rewrites: dict[str, list[str]]) -> list[str]:
    """The old flags with the database moved to /var/lib/chesslab and relocated engines."""
    out = ["serve", "--host", args.host, "--port", str(args.port), "--db", DB]
    stockfish = engine_rewrites.get("--stockfish")
    if stockfish is not None:
        out += ["--stockfish", stockfish[0]]
    elif args.stockfish != "auto":
        out += ["--stockfish", args.stockfish]
    for item in args.bot or []:
        name, _, command = item.partition("=")
        cmd = engine_rewrites.get(f"--bot {name.strip()}")
        out += ["--bot", f"{name.strip()}={shlex.join(cmd) if cmd else command.strip()}"]
    if args.no_builtin_bots:
        out.append("--no-builtin-bots")
    if args.analysis_depth != 14:
        out += ["--analysis-depth", str(args.analysis_depth)]
    if args.workers is not None:
        out += ["--workers", str(args.workers)]
    if args.secure_cookies:
        out.append("--secure-cookies")
    if args.public_url:
        out += ["--public-url", args.public_url]
    if args.closed:
        out.append("--closed")
    if args.trust_proxy:
        out.append("--trust-proxy")
    if getattr(args, "proxy_protocol", False):
        out.append("--proxy-protocol")
    if getattr(args, "admin_api_tokens", False):
        out.append("--admin-api-tokens")
    return out


# ----------------------------------------------------------------------------- files

def sync_code(dry_run: bool, python: str = PYTHON) -> None:
    """Copy the package to /opt/chesslab/app (root-owned, read-only for the service); keep the previous copy."""
    if os.path.realpath(REPO) == os.path.realpath(APP):
        return
    if dry_run:
        log(f"   would copy {REPO}/chesslab and deploy/ to {APP}")
        return
    os.makedirs(OPT, mode=0o755, exist_ok=True)
    staging = APP + ".new"
    shutil.rmtree(staging, ignore_errors=True)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    shutil.copytree(os.path.join(REPO, "chesslab"), os.path.join(staging, "chesslab"), ignore=ignore)
    shutil.copytree(HERE, os.path.join(staging, "deploy"), ignore=ignore)
    run([python, "-m", "compileall", "-q", staging], check=False)
    for root, dirs, files in os.walk(staging):
        for name in dirs + files:
            path = os.path.join(root, name)
            os.chown(path, 0, 0, follow_symlinks=False)
            if not os.path.islink(path):
                os.chmod(path, 0o755 if os.path.isdir(path) or os.access(path, os.X_OK) else 0o644)
    os.chown(staging, 0, 0)
    os.chmod(staging, 0o755)
    if os.path.isdir(APP):
        shutil.rmtree(APP + ".prev", ignore_errors=True)
        os.rename(APP, APP + ".prev")
    os.rename(staging, APP)


def restore_previous_code() -> bool:
    if not os.path.isdir(APP + ".prev"):
        return False
    shutil.rmtree(APP, ignore_errors=True)
    os.rename(APP + ".prev", APP)
    return True


def sqlite_copy(src: str, dest: str) -> None:
    """Consistent copy of a live or stopped sqlite database (WAL included)."""
    tmp = dest + ".tmp"
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(tmp + suffix):
            os.remove(tmp + suffix)
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    target = sqlite3.connect(tmp)
    try:
        source.backup(target)
    finally:
        source.close()
        target.close()
    os.replace(tmp, dest)


def set_owner(path: str, uid: int, gid: int, mode: int) -> None:
    os.chown(path, uid, gid)
    os.chmod(path, mode)


def rewrite_bots_file(src: str, dest: str, commands: dict[str, list[str]]) -> None:
    with open(src, encoding="utf-8") as fh:
        data = json.load(fh)
    bots = data.get("bots", []) if isinstance(data, dict) else data
    for bot in bots if isinstance(bots, list) else []:
        if isinstance(bot, dict) and bot.get("name") in commands:
            bot["command"] = commands[bot["name"]]
    with open(dest, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def ensure_user(dry_run: bool) -> None:
    try:
        pwd.getpwnam(USER)
        return
    except KeyError:
        pass
    log(f"   create system user {USER}")
    if not dry_run:
        run(["useradd", "--system", "--user-group", "--home-dir", DATA, "--no-create-home",
             "--shell", "/usr/sbin/nologin", "--comment", "ChessLab server", USER])


def chesslab_ids() -> tuple[int, int]:
    return pwd.getpwnam(USER).pw_uid, grp.getgrnam(USER).gr_gid


# ----------------------------------------------------------------------------- service control

def health_url(host: str, port: int) -> str:
    if host in ("", "0.0.0.0", "::", "127.0.0.1", "localhost"):
        host = "127.0.0.1"
    elif ":" in host:
        host = f"[{host}]"
    return f"http://{host}:{port}/api/health"


def wait_healthy(host: str, port: int, timeout: float = 60.0) -> bool:
    url = health_url(host, port)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                if json.load(resp).get("ok"):
                    return True
        except (OSError, ValueError):
            pass
        if run(["systemctl", "is-failed", "--quiet", UNIT], check=False).returncode == 0:
            return False
        time.sleep(1)
    return False


def port_in_use(host: str, port: int) -> bool:
    import socket
    try:
        with socket.create_connection(("127.0.0.1" if host in ("0.0.0.0", "", "::") else host, port), timeout=1):
            return True
    except OSError:
        return False


def stop_process(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    for _ in range(150):
        if not os.path.exists(f"/proc/{pid}"):
            return
        time.sleep(0.1)
    os.kill(pid, signal.SIGKILL)
    time.sleep(0.5)


def user_systemctl(user: str, *args: str):
    return run(["systemctl", "--user", f"--machine={user}@", *args], check=False)


def journal_tail() -> str:
    return run(["journalctl", "-u", UNIT, "-n", "30", "--no-pager"], check=False).stdout or ""


def load_state() -> dict | None:
    try:
        with open(STATE, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return None


def save_state(state: dict) -> None:
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, STATE)


def write_unit(text: str) -> None:
    with open(UNIT_PATH, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(UNIT_PATH, 0o644)
    run(["systemctl", "daemon-reload"])


# ----------------------------------------------------------------------------- install

def confirm(question: str, assume_yes: bool) -> None:
    if assume_yes:
        return
    if not sys.stdin.isatty():
        raise InstallError("run it in a terminal to confirm, or add --yes")
    if input(question + " [y/N] ").strip().lower() not in ("y", "yes", "д", "да"):
        raise InstallError("canceled, nothing changed")


def install(opts) -> None:
    state = load_state()
    if state is not None and os.path.exists(UNIT_PATH):
        return update(state, opts)

    log("1. Looking for the server that runs now")
    procs = [p for p in find_processes()]
    if len(procs) > 1:
        raise InstallError("more than one chesslab server is running: " +
                           ", ".join(f"pid {p['pid']}" for p in procs) + ". Stop the extra ones first.")
    old = procs[0] if procs else None
    old_units = unit_files_mentioning_chesslab()
    if old is not None:
        log(f"   pid {old['pid']} as {old['user']} in {old['cwd']}: {shlex.join(old['cmdline'])}")
        where = f"{old['unit_kind']} unit {old['unit']}" if old["unit"] else "started by hand, cron or tmux"
        log(f"   started by: {where}")
        serve_argv, verbose, cwd, owner = old["serve"], old["verbose"], old["cwd"], old["user"]
    else:
        if not opts.from_db:
            default = os.path.join(REPO, "data", "chesslab.sqlite3")
            if not os.path.exists(default):
                raise InstallError("no running server found and no database given: start the server as usual "
                                   "and run this again, or pass --from-db PATH --port N")
            opts.from_db = default
        log(f"   no server is running; using {opts.from_db}")
        serve_argv = ["serve", "--db", opts.from_db, "--port", str(opts.port or 8080)]
        verbose, cwd = False, REPO
        owner = pwd.getpwuid(os.stat(opts.from_db).st_uid).pw_name
    args = parse_serve(serve_argv)
    old_db = os.path.normpath(os.path.join(cwd, args.db))
    old_bots = os.path.normpath(os.path.join(cwd, args.bots)) if args.bots else \
        os.path.join(os.path.dirname(old_db), "bots.json")
    if not os.path.exists(old_db):
        log(f"   the database {old_db} does not exist yet: the service starts with an empty one")
    log(f"   database: {old_db}")
    log(f"   bots file: {old_bots if os.path.exists(old_bots) else '(none)'}")
    log(f"   listens on {args.host}:{args.port}")
    python = pick_python(old)
    log(f"   Python: {python}")
    if args.trust_proxy:
        log("   NOTE: --trust-proxy is on. Behind opentunnel (or anything that does not set X-Forwarded-For itself)")
        log("         visitors can fake their address with it; it is kept as it was, see the deployment section of README.md.")
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        log(f"   NOTE: the server listens on {args.host}, reachable from the local network. A tunnel on this")
        log("         machine only needs 127.0.0.1; it is kept as it was.")
    extra_units = [u for u in old_units if not old or u != old.get("unit")]
    if extra_units:
        log(f"   other units that start chesslab and will be disabled: {', '.join(extra_units)}")

    log("2. Engines")
    commands: dict[str, list[str]] = {}
    if args.stockfish not in ("auto", "none"):
        commands["--stockfish"] = [args.stockfish]        # a single path, not a command line
    elif args.stockfish == "auto":
        sys.path.insert(0, REPO)
        from chesslab.uci import find_stockfish
        found = find_stockfish()
        if found:
            commands["stockfish (auto)"] = [found]
    for item in args.bot or []:
        name, _, command = item.partition("=")
        commands[f"--bot {name.strip()}"] = command_list(command.strip())
    file_bots = {}
    if os.path.exists(old_bots):
        with open(old_bots, encoding="utf-8") as fh:
            data = json.load(fh)
        for bot in (data.get("bots", []) if isinstance(data, dict) else data):
            if isinstance(bot, dict) and isinstance(bot.get("name"), str) and bot.get("command"):
                file_bots[bot["name"]] = command_list(bot["command"])
    relocations, rewritten, file_rewritten = [], {}, {}
    for name, cmd in list(commands.items()) + [(f"bots.json {n}", c) for n, c in file_bots.items()]:
        new_cmd, copies = relocate(cmd, cwd, name.split()[-1], dry_run=True)
        relocations += copies
        if new_cmd != cmd:
            if name.startswith("bots.json "):
                file_rewritten[name[10:]] = new_cmd
            else:
                rewritten[name] = new_cmd
    for src, dest in relocations:
        log(f"   {src} is in a home directory, the service cannot see it: copy to {dest}")
    if not commands and not file_bots:
        log("   only the built-in engine")

    port_owner = None if old else ("something" if port_in_use(args.host, args.port) else None)
    if port_owner:
        raise InstallError(f"port {args.port} is busy but no chesslab server was found; stop what uses it")
    log("3. Plan")
    log(f"   user {USER}; code -> {APP}; data -> {DATA}; unit {UNIT_PATH}")
    log("   the old server is stopped only after the engines pass the check; old files stay as they are")
    if opts.dry_run:
        log("\n--dry-run: nothing was changed.")
        return
    confirm("Go ahead?", opts.yes)

    ensure_user(False)
    uid, gid = chesslab_ids()
    sync_code(False, python)
    for name, cmd in list(commands.items()):
        new_cmd, _ = relocate(cmd, cwd, name.split()[-1], dry_run=False)
        commands[name] = new_cmd
    for name, cmd in list(file_bots.items()):
        new_cmd, _ = relocate(cmd, cwd, name, dry_run=False)
        file_bots[name] = new_cmd
    os.makedirs(DATA, exist_ok=True)
    set_owner(DATA, uid, gid, 0o750)
    log("   checking engines inside the sandbox:")
    check_engines({**commands, **{f"bots.json {n}": c for n, c in file_bots.items()}}, False, python)

    serve_args = new_serve_args(args, {k: v for k, v in commands.items() if k in rewritten})
    if getattr(opts, "proxy_protocol", None):
        serve_args = with_proxy_protocol(serve_args, opts.proxy_protocol == "on")
    state = {"version": 1, "installed_at": datetime.datetime.now().isoformat(timespec="seconds"),
             "old": {"pid": old["pid"] if old else None, "cmdline": old["cmdline"] if old else None,
                     "cwd": cwd, "user": owner, "unit_kind": old["unit_kind"] if old else None,
                     "unit": old["unit"] if old else None, "db": old_db, "bots": old_bots,
                     "unit_was_enabled": False, "extra_units": [], "crontab": None},
             "serve_args": serve_args, "verbose": verbose, "host": args.host, "port": args.port, "python": python}

    log("4. Switching over")
    o = state["old"]
    if old and old["unit_kind"] == "system":
        o["unit_was_enabled"] = run(["systemctl", "is-enabled", "--quiet", old["unit"]], check=False).returncode == 0
        run(["systemctl", "disable", "--now", old["unit"]], check=False)
    elif old and old["unit_kind"] == "user":
        o["unit_was_enabled"] = user_systemctl(owner, "is-enabled", "--quiet", old["unit"]).returncode == 0
        user_systemctl(owner, "disable", "--now", old["unit"])
    for unit in extra_units:
        if run(["systemctl", "is-enabled", "--quiet", unit], check=False).returncode == 0:
            o["extra_units"].append(unit)
            run(["systemctl", "disable", "--now", unit], check=False)
    cron = crontab_lines(owner)
    if cron:
        new_cron, changed = disable_cron_lines(cron)
        if changed:
            o["crontab"] = cron
            run(["crontab", "-u", owner, "-"], input=new_cron)
            log(f"   commented out {changed} crontab line(s) of {owner}")
    if old and os.path.exists(f"/proc/{old['pid']}"):
        stop_process(old["pid"])
    save_state(state)
    log("   old server stopped")

    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    for path in (DB, DB + "-wal", DB + "-shm", BOTS):     # left by an earlier attempt: keep, but out of the way
        if os.path.exists(path):
            base, _, suffix = path.partition(".sqlite3")
            os.rename(path, f"{base}.sqlite3.before-install-{stamp}{suffix}" if suffix else f"{path}.before-install-{stamp}")
    if os.path.exists(old_db):
        sqlite_copy(old_db, DB)
        set_owner(DB, uid, gid, 0o640)
        log(f"   database copied to {DB}")
    if os.path.exists(old_bots):
        rewrite_bots_file(old_bots, BOTS, {n: file_bots[n] for n in file_rewritten})
        set_owner(BOTS, uid, gid, 0o640)
        log(f"   bots.json copied to {BOTS}")

    write_unit(render_unit(serve_args, verbose, args.port, python))
    run(["systemctl", "enable", "--now", UNIT])
    log("5. Waiting for the server to answer")
    if not wait_healthy(args.host, args.port):
        log(journal_tail())
        log("The new service did not answer, rolling back.")
        rollback(opts, quiet=False)
        raise InstallError("installation failed and was rolled back; the log is above")
    log(f"\nDone. ChessLab runs as {UNIT} (user {USER}) on {args.host}:{args.port}.")
    log("   logs:     journalctl -u chesslab -f")
    log("   update:   git pull && sudo python3 deploy/install.py")
    log("   rollback: sudo python3 /opt/chesslab/app/deploy/install.py rollback")
    backup_step(state, opts)


def with_proxy_protocol(serve_args: list[str], on: bool) -> list[str]:
    """The service's flags with --proxy-protocol switched on or off."""
    out = [a for a in serve_args if a != "--proxy-protocol"]
    return out + ["--proxy-protocol"] if on else out


def update(state: dict, opts) -> None:
    log("Updating the installed service")
    if opts.dry_run:
        sync_code(True)
        backup_step(state, opts)
        log("--dry-run: nothing was changed.")
        return
    python = state.get("python", PYTHON)
    sync_code(False, python)
    old_args = list(state["serve_args"])
    if getattr(opts, "proxy_protocol", None):
        state["serve_args"] = with_proxy_protocol(state["serve_args"], opts.proxy_protocol == "on")
        save_state(state)
        log(f"   PROXY protocol from the tunnel: {opts.proxy_protocol}")
    write_unit(render_unit(state["serve_args"], state.get("verbose", False), state["port"], python))
    run(["systemctl", "restart", UNIT])
    if wait_healthy(state["host"], state["port"]):
        log("Done: the service runs the new code.")
        backup_step(state, opts)
        return
    log(journal_tail())
    if state["serve_args"] != old_args:        # the previous code may not know a new flag
        state["serve_args"] = old_args
        save_state(state)
        write_unit(render_unit(old_args, state.get("verbose", False), state["port"], python))
    if restore_previous_code():
        run(["systemctl", "restart", UNIT], check=False)
        ok = wait_healthy(state["host"], state["port"])
        raise InstallError("the new code did not start; the previous code is back" +
                           (" and running" if ok else ", but the service still does not answer"))
    raise InstallError("the service does not answer after the update")


# ----------------------------------------------------------------------------- rollback

def rollback(opts, quiet: bool = False) -> None:
    state = load_state()
    if state is None:
        raise InstallError(f"nothing to roll back: {STATE} does not exist")
    o = state["old"]
    log("Rolling back to the previous setup")
    if opts.dry_run:
        log(f"   would stop {UNIT}, copy {DB} back to {o['db']} and start the old server again")
        return
    run(["systemctl", "disable", "--now", UNIT], check=False)
    remove_backup_units()
    owner = pwd.getpwnam(o["user"])
    if os.path.exists(DB):
        if os.path.exists(o["db"]):
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            for suffix in ("", "-wal", "-shm"):
                if os.path.exists(o["db"] + suffix):
                    os.rename(o["db"] + suffix, f"{o['db']}.before-rollback-{stamp}{suffix}")
        os.makedirs(os.path.dirname(o["db"]), exist_ok=True)
        sqlite_copy(DB, o["db"])
        os.chown(o["db"], owner.pw_uid, owner.pw_gid)
        log(f"   database (with everything played since the install) copied back to {o['db']}")
    if o.get("crontab"):
        run(["crontab", "-u", o["user"], "-"], input=o["crontab"])
        log("   crontab restored")
    for unit in o.get("extra_units", []):
        run(["systemctl", "enable", unit], check=False)
    if o.get("unit_kind") == "system":
        if o.get("unit_was_enabled"):
            run(["systemctl", "enable", o["unit"]], check=False)
        run(["systemctl", "start", o["unit"]], check=False)
        log(f"   started {o['unit']} again")
    elif o.get("unit_kind") == "user":
        if o.get("unit_was_enabled"):
            user_systemctl(o["user"], "enable", o["unit"])
        user_systemctl(o["user"], "start", o["unit"])
        log(f"   started the user unit {o['unit']} again")
    elif o.get("cmdline"):
        # It was started by hand: start the same command again, as the same user, in a transient unit.
        run(["systemd-run", "--quiet", "--unit=chesslab-restored", f"--uid={o['user']}", f"--gid={owner.pw_gid}",
             f"--working-directory={o['cwd']}", "--setenv=PATH=" + SERVICE_PATH, *o["cmdline"]], check=False)
        log("   started the old command again (unit chesslab-restored); after a reboot start it the way you did before")
    os.remove(UNIT_PATH) if os.path.exists(UNIT_PATH) else None
    run(["systemctl", "daemon-reload"], check=False)
    os.rename(STATE, STATE + ".rolled-back-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    log(f"Rolled back. {DATA}, {OPT} and the user {USER} are left in place; they do nothing now.")
    if os.path.exists(B.ENV_PATH):
        log(f"   Backups are stopped; {B.ENV_PATH} and the bucket are kept: a new install turns them on again.")


def status(opts) -> None:
    state = load_state()
    log(f"state: {STATE if state else 'not installed'}")
    if state:
        log(f"installed {state['installed_at']}; was: {shlex.join(state['old']['cmdline'] or [])}")
    log(run(["systemctl", "status", UNIT, "--no-pager"], check=False).stdout or "")
    backup_status_lines()


# ----------------------------------------------------------------------------- backups (see deploy/backups.py)

BACKUP_UNITS = (B.UNIT, B.GUARD_UNIT, B.GUARD_TIMER)
BACKUPS_OFF = f"Backups are off (no {B.ENV_PATH}). To turn them on: sudo python3 deploy/install.py backup-setup"


def backup_gid() -> int:
    try:
        return chesslab_ids()[1]
    except KeyError:
        return 0


def write_backup_files(env: dict, python: str) -> None:
    """litestream.yml (no secrets, readable by the service) and the three units."""
    gid = backup_gid()
    os.makedirs(B.ETC, exist_ok=True)
    set_owner(B.ETC, 0, gid, 0o750)
    B.write_private(B.CONFIG_PATH, B.render_config(DB, env), mode=0o640, uid=0, gid=gid)
    os.makedirs(B.STATUS_DIR, mode=0o755, exist_ok=True)
    set_owner(B.STATUS_DIR, 0, 0, 0o755)
    units = {B.UNIT: B.render_backup_unit(SANDBOX, USER, DATA, systemd_quote, UNIT),
             B.GUARD_UNIT: B.render_guard_unit(python, f"{APP}/deploy/install.py", systemd_quote),
             B.GUARD_TIMER: B.render_guard_timer()}
    for name, text in units.items():
        path = os.path.join(B.UNIT_DIR, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(path, 0o644)
    run(["systemctl", "daemon-reload"])


def remove_backup_units() -> bool:
    """Stop and remove the backup units (the keys, the binary and the bucket stay). True if there were any."""
    present = [u for u in BACKUP_UNITS if os.path.exists(os.path.join(B.UNIT_DIR, u))]
    if not present:
        return False
    run(["systemctl", "disable", "--now", B.GUARD_TIMER, B.UNIT], check=False)
    for unit in present:
        os.remove(os.path.join(B.UNIT_DIR, unit))
    run(["systemctl", "daemon-reload"], check=False)
    log(f"   removed {', '.join(present)}")
    return True


def local_people(path: str = DB) -> int:
    """People (not bots) in the local database; 0 when there is none yet."""
    if not os.path.exists(path):
        return 0
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return conn.execute("SELECT COUNT(*) FROM users WHERE is_bot = 0 AND builtin = 0").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.DatabaseError:
        return 0


def backups_on(state: dict, opts, env: dict | None = None) -> None:
    """Install Litestream, write its config and units, and start it, unless the bucket is already too big
    or holds backups while the local database is empty (then the owner restores first)."""
    env = env or B.read_env()
    if env is None:
        raise InstallError(BACKUPS_OFF)
    log("Backups to Cloudflare R2 (Litestream)")
    B.install_litestream(log, opts.dry_run)
    if opts.dry_run:
        log(f"   would write {B.CONFIG_PATH}, {B.UNIT}, {B.GUARD_TIMER} and start them")
        return
    write_backup_files(env, state.get("python", PYTHON))
    used, objects, _ = B.list_bucket(env)
    if used >= B.STOP_BYTES:
        run(["systemctl", "disable", "--now", B.UNIT], check=False)
        run(["systemctl", "enable", "--now", B.GUARD_TIMER])
        B.run_guard(run, log, backup_gid(), env, quiet=True)
        raise B.BackupError(f"the bucket already holds {used / B.GB:.2f} GB (stop at {B.STOP_BYTES / B.GB:.0f} GB): "
                            "backups stay off. Delete old copies in the Cloudflare dashboard, then run "
                            "sudo python3 deploy/install.py backup-on")
    if objects and not local_people() and not getattr(opts, "force", False):
        run(["systemctl", "enable", "--now", B.GUARD_TIMER])
        raise B.BackupError(f"the bucket already holds backups ({objects} objects) and the local database has no "
                            "players: restore first with `sudo python3 deploy/install.py backup-restore`, or start "
                            "a new history with `backup-on --force`")
    if os.path.exists(B.OVER_LIMIT_FLAG):
        os.remove(B.OVER_LIMIT_FLAG)
        log(f"   the guard's stop is lifted: the bucket holds {used / B.GB:.2f} GB now")
    run(["systemctl", "enable", "--now", B.GUARD_TIMER])
    run(["systemctl", "enable", B.UNIT])
    run(["systemctl", "restart", B.UNIT])
    time.sleep(3)
    active = run(["systemctl", "is-active", B.UNIT], check=False).stdout.strip()
    B.run_guard(run, log, backup_gid(), env, quiet=True)
    if active != "active":
        log(run(["journalctl", "-u", B.UNIT, "-n", "20", "--no-pager"], check=False).stdout or "")
        raise B.BackupError(f"{B.UNIT} does not run ({active}); its log is above")
    log(f"   on: {B.UNIT} runs; the bucket holds {used / B.GB:.3f} GB now. History kept: {B.RETENTION}, "
        f"a snapshot every {B.SNAPSHOT_INTERVAL}; the guard warns at {B.WARN_BYTES // B.GB} GB and stops "
        f"at {B.STOP_BYTES // B.GB} GB.")
    log(f"   check: sudo python3 deploy/install.py status  ·  journalctl -u {B.UNIT} -f")


def backup_step(state: dict, opts) -> None:
    """The end of install/update. Backups never make the update itself fail."""
    try:
        if B.read_env() is None:
            if not opts.dry_run:
                remove_backup_units()
            log(BACKUPS_OFF)
            return
        backups_on(state, opts)
    except (InstallError, B.BackupError, OSError) as exc:
        log(f"Backups: ERROR: {exc}")
        log("   The chess server itself is fine. Fix this and run: sudo python3 deploy/install.py backup-on")


def installed_state() -> dict:
    state = load_state()
    if state is None or not os.path.exists(UNIT_PATH):
        raise InstallError("ChessLab is not installed as a service yet: run sudo python3 deploy/install.py first")
    return state


def ask(prompt: str, current: str | None = None, secret: bool = False) -> str:
    shown = f" [{'keep the saved one' if secret else current}]" if current else ""
    value = getpass.getpass(f"{prompt}{shown}: ") if secret else input(f"{prompt}{shown}: ")
    return value.strip() or (current or "")


def backup_setup(opts) -> None:
    """Ask for the R2 keys (the secret is not echoed), check them with a read-only list, save, turn on."""
    state = installed_state()
    if not sys.stdin.isatty():
        raise InstallError("run it in a terminal: it asks for the keys")
    try:
        current = B.read_env() or {}
    except B.BackupError:
        current = {}
    log("Backups to the Cloudflare R2 bucket. In the dashboard: R2 > Manage R2 API tokens > Create API token,")
    log(f"permission Object Read & Write, applied to the bucket {B.DEFAULT_BUCKET} only (see README.md).")
    endpoint = ask("S3 endpoint (https://<account id>.r2.cloudflarestorage.com) or account ID",
                   current.get("CHESSLAB_BACKUP_ENDPOINT"))
    bucket = ask("Bucket", current.get("CHESSLAB_BACKUP_BUCKET", B.DEFAULT_BUCKET))
    key_id = ask("Access Key ID", current.get("LITESTREAM_ACCESS_KEY_ID"))
    secret = ask("Secret Access Key (not shown)", current.get("LITESTREAM_SECRET_ACCESS_KEY"), secret=True)
    env = B.validate_env({"CHESSLAB_BACKUP_ENDPOINT": endpoint, "CHESSLAB_BACKUP_BUCKET": bucket,
                          "LITESTREAM_ACCESS_KEY_ID": key_id, "LITESTREAM_SECRET_ACCESS_KEY": secret})
    log("   checking the keys with a read-only list of the bucket…")
    used, objects, _ = B.list_bucket(env)
    log(f"   ok: {env['CHESSLAB_BACKUP_BUCKET']} answers; {objects} objects, {used / B.GB:.3f} GB")
    if opts.dry_run:
        log("--dry-run: the keys work; nothing was saved.")
        return
    os.makedirs(B.ETC, exist_ok=True)
    set_owner(B.ETC, 0, backup_gid(), 0o750)
    B.write_private(B.ENV_PATH, B.render_env(env), mode=0o600)
    log(f"   saved in {B.ENV_PATH} (root only, mode 0600)")
    backups_on(state, opts, env)


def backup_on(opts) -> None:
    backups_on(installed_state(), opts)


def backup_off(opts) -> None:
    log(f"Stops the backups and deletes the saved keys ({B.ENV_PATH}). The copies in the bucket stay.")
    if opts.dry_run:
        log("--dry-run: nothing was changed.")
        return
    confirm("Turn backups off?", opts.yes)
    remove_backup_units()
    for path in (B.ENV_PATH, B.STATUS_PATH, B.OVER_LIMIT_FLAG):
        if os.path.exists(path):
            os.remove(path)
    log("Backups are off. To turn them on again: sudo python3 deploy/install.py backup-setup")


def backup_guard(opts) -> None:
    status = B.run_guard(run, log, backup_gid())
    if status is None:
        log(BACKUPS_OFF)


def restore_time(text: str | None) -> str | None:
    """--at as Litestream wants it (UTC, RFC 3339); a time without a zone is local time."""
    if not text:
        return None
    try:
        when = datetime.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        raise InstallError("--at wants a time like 2026-12-10T18:30 (local) or 2026-12-10T15:30:00Z") from None
    if when.tzinfo is None:
        when = when.astimezone()
    return when.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def backup_restore(opts) -> None:
    """Restore the database from the bucket: into a temporary file first, checked, then swapped in."""
    state = installed_state()
    env = B.read_env()
    if env is None:
        raise InstallError(BACKUPS_OFF)
    at = restore_time(opts.at)
    B.install_litestream(log)
    write_backup_files(env, state.get("python", PYTHON))
    tmp = tempfile.mkdtemp(prefix="restore-", dir=B.STATUS_DIR)        # root only
    try:
        restored = os.path.join(tmp, "chesslab.sqlite3")
        log(f"1. Restoring the database as it was {('at ' + at) if at else 'last uploaded'} into a temporary file")
        B.restore_to(env, DB, restored, at)
        info = B.check_database(restored)
        last = datetime.datetime.fromtimestamp(info["lastGame"]).isoformat(sep=" ", timespec="minutes") \
            if info["lastGame"] else "none"
        log(f"   integrity check ok: {info['users']} accounts, {info['games']} games, the newest game {last}")
        if opts.test:
            log("--test: the copy in the bucket can be restored; nothing was changed.")
            return
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        confirm(f"Replace {DB} with this copy? The current one is kept as {DB}.before-restore-{stamp}", opts.yes)
        log("2. Stopping the server and the backup")
        run(["systemctl", "stop", B.UNIT], check=False)
        run(["systemctl", "stop", UNIT])
        uid, gid = chesslab_ids()
        old = B.swap_in(restored, DB, stamp, uid, gid)
        log(f"   the previous database is kept as {old}")
        log("3. Starting the server")
        run(["systemctl", "start", UNIT])
        if not wait_healthy(state["host"], state["port"]):
            log(journal_tail())
            run(["systemctl", "stop", UNIT], check=False)
            B.swap_back(DB, old, stamp)
            run(["systemctl", "start", UNIT], check=False)
            run(["systemctl", "start", B.UNIT], check=False)
            raise InstallError("the server did not start with the restored database; the previous one is back")
        if not os.path.exists(B.OVER_LIMIT_FLAG):
            run(["systemctl", "enable", "--now", B.UNIT], check=False)
        log(f"Done: the server runs on the restored database; {B.UNIT} starts a new history from it.")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def status_file_problem(path: str | None = None, gid: int | None = None) -> str | None:
    """Why the admin page would not see the guard's status file, if it would not."""
    path = path or B.STATUS_PATH
    gid = backup_gid() if gid is None else gid
    try:
        st = os.stat(path)
        folder = os.stat(os.path.dirname(path))
    except FileNotFoundError:
        return (f"no {path} yet, so the admin page shows backups as off: "
                "run sudo python3 deploy/install.py backup-guard")
    if not folder.st_mode & 0o001:
        return f"{os.path.dirname(path)} is closed to the server (mode {folder.st_mode & 0o777:o}): run backup-on"
    if not (st.st_gid == gid and st.st_mode & 0o040) and not st.st_mode & 0o004:
        return f"the server cannot read {path} (owner {st.st_uid}:{st.st_gid}, mode {st.st_mode & 0o777:o}): run backup-guard"
    return None


def backup_status_lines() -> None:
    try:
        env = B.read_env()
    except (B.BackupError, OSError) as exc:
        log(f"backups: cannot read {B.ENV_PATH}: {exc}")
        return
    if env is None:
        log(BACKUPS_OFF)
        return
    active = run(["systemctl", "is-active", B.UNIT], check=False).stdout.strip()
    log(f"backups: {B.UNIT} {active}; bucket {env['CHESSLAB_BACKUP_BUCKET']} at {env['CHESSLAB_BACKUP_ENDPOINT']}")
    status = B.read_status()
    problem = status_file_problem()
    if problem:
        log(f"   {problem}")
    if status:
        size = f"{status['bytes'] / B.GB:.3f} GB" if status.get("bytes") is not None else "unknown"
        checked = datetime.datetime.fromtimestamp(status["checkedAt"]).isoformat(sep=" ", timespec="minutes")
        log(f"   last check {checked}: {size}, level {status['level']}" +
            (f"; {status['error']}" if status.get("error") else ""))
    if os.path.exists(B.OVER_LIMIT_FLAG):
        log("   STOPPED by the guard (bucket too big): free space in the bucket, then run backup-on")


# ----------------------------------------------------------------------------- main

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Install ChessLab as a sandboxed systemd service.")
    parser.add_argument("action", nargs="?", default="install", choices=[
        "install", "rollback", "status", "check-engine", "backup-setup", "backup-on", "backup-off", "backup-guard",
        "backup-restore"])
    parser.add_argument("engine", nargs="?", help=argparse.SUPPRESS)
    parser.add_argument("--dry-run", action="store_true", help="show what would happen, change nothing")
    parser.add_argument("--yes", "-y", action="store_true", help="do not ask for confirmation")
    parser.add_argument("--from-db", help="database to move over when no server is running")
    parser.add_argument("--port", type=int, help="port when no server is running (default 8080)")
    parser.add_argument("--proxy-protocol", choices=["on", "off"],
                        help="take visitors' addresses from the tunnel's PROXY protocol header (turn it on here "
                             "first, then in the tunnel: opentunnel route ... --proxy-protocol v1)")
    parser.add_argument("--test", action="store_true", help="backup-restore: restore into a temporary file and "
                                                            "check it, change nothing")
    parser.add_argument("--at", help="backup-restore: the database as it was at this time (2026-12-10T18:30)")
    parser.add_argument("--force", action="store_true", help="backup-on: start a new history even though the "
                                                             "local database is empty and the bucket is not")
    opts = parser.parse_args(argv)
    if opts.action == "check-engine":
        ok, detail = check_engine_here(json.loads(opts.engine))
        print(detail)
        return 0 if ok else 1
    if os.geteuid() != 0 and not opts.dry_run:
        print("run with sudo", file=sys.stderr)
        return 2
    if sys.version_info < (3, 11):
        print("ChessLab needs Python 3.11+", file=sys.stderr)
        return 2
    try:
        {"install": install, "rollback": rollback, "status": status, "backup-setup": backup_setup,
         "backup-on": backup_on, "backup-off": backup_off, "backup-guard": backup_guard,
         "backup-restore": backup_restore}[opts.action](opts)
    except (InstallError, B.BackupError) as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
