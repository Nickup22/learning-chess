"""Off-site backups of the ChessLab database to a Cloudflare R2 bucket, with Litestream.

Litestream follows SQLite's write-ahead log and uploads only the pages that changed, plus one compressed
snapshot a day. Neither the SD card nor the bucket sees the database rewritten in full: on the Pi it only
reads the -wal file the server writes anyway, and the bucket gets small increments.

The owner's hard limit is 10 GB in the bucket. Three things keep it far below that:

1. Litestream's own retention (RETENTION, SNAPSHOT_INTERVAL below): history older than three days is deleted,
   so the bucket holds a few daily snapshots and three days of changes (estimate in README.md).
2. The guard: a root systemd timer runs `install.py backup-guard` every hour. It adds up the size of every
   object in the bucket (ListObjectsV2 signed with SigV4, standard library only) and writes the result to
   /var/lib/chesslab-backup/status.json, which the server reads for the admin page. At WARN_BYTES the admins
   see a warning; at STOP_BYTES it stops and disables chesslab-backup.service and leaves a flag file that the
   unit's ConditionPathExists= honours, so not even a reboot starts it again before the owner looks.
3. The credentials live in a root-only file; the server process never sees them.

Used by deploy/install.py: backup-setup, backup-on, backup-off, backup-guard, backup-restore, and the backup
step at the end of install/update. Standard library only.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

ETC = "/etc/chesslab"
ENV_PATH = f"{ETC}/backup.env"                 # root, 0600: the secret key
CONFIG_PATH = f"{ETC}/litestream.yml"          # root:chesslab, 0640: no secrets
BINARY = "/usr/local/bin/litestream"
UNIT = "chesslab-backup.service"
GUARD_UNIT = "chesslab-backup-guard.service"
GUARD_TIMER = "chesslab-backup-guard.timer"
UNIT_DIR = "/etc/systemd/system"
STATUS_DIR = "/var/lib/chesslab-backup"        # root-owned, 0755; status.json 0644 (no secrets)
STATUS_PATH = f"{STATUS_DIR}/status.json"
OVER_LIMIT_FLAG = f"{STATUS_DIR}/over-limit"   # while it exists, chesslab-backup.service does not start
DEFAULT_BUCKET = "chesslab-backups"
REPLICA_PATH = "chesslab"                      # prefix of Litestream's objects in the bucket

# Litestream, pinned. The SHA-256 of each archive is checked before anything is unpacked.
LITESTREAM_VERSION = "v0.3.13"
LITESTREAM_URL = "https://github.com/benbjohnson/litestream/releases/download/{version}/{name}"
LITESTREAM_ASSETS = {"arm64": "linux-arm64", "armv7": "linux-arm7", "armv6": "linux-arm6", "amd64": "linux-amd64"}
# sha256sum of each .tar.gz as GitHub served it on 2026-12-11. The release publishes no checksum file,
# so these pin that download: a later change to the archives is refused.
LITESTREAM_SHA256 = {
    "arm64": "9585f5a508516bd66af2b2376bab4de256a5ef8e2b73ec760559e679628f2d59",
    "armv7": "225f2d0ec431dd32d38ee47e3941eb72fe0316aaffd941185ba30f7c6de21866",
    "armv6": "f3efe0b6927cdad1831e679db5cd430bc86afff0a69e8fa3cd1e93a4c6d2f474",
    "amd64": "eb75a3de5cab03875cdae9f5f539e6aedadd66607003d9b1e7a9077948818ba0",
}
MAX_DOWNLOAD = 64 * 1024 * 1024

# Retention: three days of point-in-time history, one snapshot a day, an upload a minute at most.
SYNC_INTERVAL = "1m"            # at most ~1440 uploads a day: far inside R2's free 1M writes a month
SNAPSHOT_INTERVAL = "24h"
RETENTION = "72h"
RETENTION_CHECK_INTERVAL = "1h"

GB = 1000 ** 3                  # decimal, the smaller reading of "10 GB"
LIMIT_BYTES = 10 * GB
WARN_BYTES = 5 * GB
STOP_BYTES = 8 * GB
FAILURES_BEFORE_ALARM = 3       # a network hiccup is not news; three hours without a measurement is
MAX_LIST_PAGES = 500            # 500 000 objects: far beyond anything retention leaves

EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
ENV_KEYS = ("LITESTREAM_ACCESS_KEY_ID", "LITESTREAM_SECRET_ACCESS_KEY", "CHESSLAB_BACKUP_ENDPOINT",
            "CHESSLAB_BACKUP_BUCKET")
ACCOUNT_ID = re.compile(r"[0-9a-f]{32}")
HOST = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")
BUCKET = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
KEY_ID = re.compile(r"[A-Za-z0-9]{16,128}")
SECRET = re.compile(r"[A-Za-z0-9/+=]{20,128}")
SHA256_HEX = re.compile(r"[0-9a-f]{64}")


class BackupError(Exception):
    pass


# ----------------------------------------------------------------------------- the credentials file

def normalize_endpoint(text: str, bucket: str | None = None) -> tuple[str, str | None]:
    """(https://host, bucket) from what the owner pasted: the account's S3 endpoint, the bucket's S3 URL
    (endpoint + /bucket, as Cloudflare shows it on the bucket's page) or only the account ID."""
    text = (text or "").strip()
    if ACCOUNT_ID.fullmatch(text.lower()):
        return f"https://{text.lower()}.r2.cloudflarestorage.com", bucket
    try:
        u = urllib.parse.urlsplit(text)
        port = u.port
    except ValueError:
        raise BackupError("the endpoint is not a URL") from None
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not HOST.fullmatch(host) or u.query or u.fragment or u.username or u.password:
        raise BackupError("the endpoint must look like https://<account id>.r2.cloudflarestorage.com")
    path = u.path.strip("/")
    if path:
        if "/" in path or not BUCKET.fullmatch(path):
            raise BackupError("the endpoint must not have a path other than the bucket name")
        if bucket and bucket != path:
            raise BackupError(f"the endpoint names the bucket {path}, not {bucket}")
        bucket = path
    return f"https://{host}" + (f":{port}" if port else ""), bucket


def validate_env(env: dict) -> dict:
    """The four settings, checked and normalised. Errors never repeat a key's value."""
    problems = []
    key_id = (env.get("LITESTREAM_ACCESS_KEY_ID") or "").strip()
    secret = (env.get("LITESTREAM_SECRET_ACCESS_KEY") or "").strip()
    bucket = (env.get("CHESSLAB_BACKUP_BUCKET") or "").strip() or None
    endpoint = None
    if not KEY_ID.fullmatch(key_id):
        problems.append("LITESTREAM_ACCESS_KEY_ID is missing or has characters an access key does not have")
    if not SECRET.fullmatch(secret):
        problems.append("LITESTREAM_SECRET_ACCESS_KEY is missing or has characters a secret key does not have")
    try:
        endpoint, bucket = normalize_endpoint(env.get("CHESSLAB_BACKUP_ENDPOINT", ""), bucket)
    except BackupError as exc:
        problems.append(f"CHESSLAB_BACKUP_ENDPOINT: {exc}")
    bucket = bucket or DEFAULT_BUCKET
    if not BUCKET.fullmatch(bucket):
        problems.append("CHESSLAB_BACKUP_BUCKET is not a bucket name")
    if problems:
        raise BackupError("; ".join(problems))
    return {"LITESTREAM_ACCESS_KEY_ID": key_id, "LITESTREAM_SECRET_ACCESS_KEY": secret,
            "CHESSLAB_BACKUP_ENDPOINT": endpoint, "CHESSLAB_BACKUP_BUCKET": bucket}


def parse_env(text: str) -> dict:
    """KEY=VALUE lines as systemd's EnvironmentFile= reads them (comments, optional quotes)."""
    out = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        key, sep, value = line.partition("=")
        if not sep:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        out[key.strip()] = value
    return out


def render_env(env: dict) -> str:
    env = validate_env(env)          # only safe characters reach the file: nothing to quote
    return ("# ChessLab backups to Cloudflare R2. Root only (0600): it holds the secret key.\n"
            "# Written by deploy/install.py backup-setup; read by chesslab-backup.service and the guard.\n" +
            "".join(f"{k}={env[k]}\n" for k in ENV_KEYS))


def write_private(path: str, text: str, mode: int = 0o600, uid: int = 0, gid: int = 0) -> None:
    """Write a file atomically with its final mode from the first byte (never readable by others)."""
    folder = os.path.dirname(path)
    tmp = os.path.join(folder, f".{os.path.basename(path)}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if os.geteuid() == 0:
            os.chown(tmp, uid, gid)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def read_env(path: str | None = None) -> dict | None:
    """The settings, or None when backups are off (no file)."""
    path = path or ENV_PATH
    try:
        st = os.stat(path)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except FileNotFoundError:
        return None
    if st.st_mode & 0o077 and os.geteuid() == 0:
        os.chmod(path, 0o600)        # someone loosened it: the secret is for root only
    return validate_env(parse_env(text))


# ----------------------------------------------------------------------------- S3 requests (SigV4)

def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def signing_key(secret: str, date: str, region: str, service: str) -> bytes:
    key = _hmac(("AWS4" + secret).encode(), date)
    key = _hmac(key, region)
    key = _hmac(key, service)
    return _hmac(key, "aws4_request")


def _uri(text: str, safe: str = "-_.~") -> str:
    return urllib.parse.quote(text, safe=safe)


def canonical_query(query: str) -> str:
    pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
    return "&".join(f"{k}={v}" for k, v in sorted((_uri(k), _uri(v)) for k, v in pairs))


def sign(method: str, url: str, headers: dict, payload_hash: str, key_id: str, secret: str, region: str,
         service: str, when: datetime.datetime) -> dict:
    """AWS Signature Version 4: the headers to send, Authorization included."""
    u = urllib.parse.urlsplit(url)
    amz_date = when.astimezone(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    signed_values = {k.lower(): " ".join(str(v).split()) for k, v in headers.items()}
    signed_values["host"] = u.netloc
    signed_values["x-amz-date"] = amz_date
    names = sorted(signed_values)
    canonical = "\n".join([
        method, _uri(urllib.parse.unquote(u.path or "/"), safe="/-_.~"), canonical_query(u.query),
        "".join(f"{n}:{signed_values[n]}\n" for n in names), ";".join(names), payload_hash])
    scope = f"{amz_date[:8]}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    signature = hmac.new(signing_key(secret, amz_date[:8], region, service), to_sign.encode(),
                         hashlib.sha256).hexdigest()
    out = dict(headers)
    out["x-amz-date"] = amz_date
    out["Authorization"] = (f"AWS4-HMAC-SHA256 Credential={key_id}/{scope}, SignedHeaders={';'.join(names)}, "
                            f"Signature={signature}")
    return out


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(node, name: str):
    return next((c for c in node if _local(c.tag) == name), None)


def _text(node, name: str) -> str | None:
    child = _child(node, name)
    return child.text if child is not None else None


ERRORS = {
    "InvalidAccessKeyId": "the Access Key ID is wrong (or the token was deleted)",
    "SignatureDoesNotMatch": "the Secret Access Key does not match the Access Key ID",
    "Unauthorized": "the access key is not accepted",
    "AccessDenied": "the token has no access to the bucket {bucket}: it needs Object Read & Write on it",
    "NoSuchBucket": "there is no bucket {bucket} at this endpoint (check the account ID and the bucket name)",
    "RequestTimeTooSkewed": "this computer's clock is off: check `timedatectl`",
}


def s3_error(status: int, body: bytes, bucket: str) -> str:
    code = None
    try:
        code = _text(ET.fromstring(body), "Code")
    except ET.ParseError:
        pass
    if code in ERRORS:
        return ERRORS[code].format(bucket=bucket)
    return f"the bucket answered HTTP {status}" + (f" ({code})" if code else "")


def list_bucket(env: dict, opener=urllib.request.urlopen, now=None, max_keys: int = 1000,
                max_pages: int = MAX_LIST_PAGES, timeout: float = 30) -> tuple[int, int, float | None]:
    """(total bytes, objects, newest LastModified as a timestamp) of the whole bucket. Read-only."""
    endpoint, bucket = env["CHESSLAB_BACKUP_ENDPOINT"], env["CHESSLAB_BACKUP_BUCKET"]
    total = count = 0
    newest = None
    token = None
    for _ in range(max_pages):
        query = {"list-type": "2", "max-keys": str(max_keys)}
        if token:
            query["continuation-token"] = token
        url = f"{endpoint}/{bucket}?" + "&".join(f"{_uri(k)}={_uri(v)}" for k, v in query.items())
        when = now() if now else datetime.datetime.now(datetime.timezone.utc)
        headers = sign("GET", url, {"x-amz-content-sha256": EMPTY_SHA256}, EMPTY_SHA256,
                       env["LITESTREAM_ACCESS_KEY_ID"], env["LITESTREAM_SECRET_ACCESS_KEY"], "auto", "s3", when)
        try:
            with opener(urllib.request.Request(url, headers=headers), timeout=timeout) as resp:
                body = resp.read(16 * 1024 * 1024)
        except urllib.error.HTTPError as exc:
            raise BackupError(s3_error(exc.code, exc.read(65536), bucket)) from None
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise BackupError(f"cannot reach {urllib.parse.urlsplit(endpoint).hostname}: {reason}") from None
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            raise BackupError("the bucket's answer is not a list of objects") from None
        for item in root:
            if _local(item.tag) != "Contents":
                continue
            total += int(_text(item, "Size") or 0)
            count += 1
            modified = _text(item, "LastModified")
            if modified:
                try:
                    ts = datetime.datetime.fromisoformat(modified.replace("Z", "+00:00")).timestamp()
                    newest = ts if newest is None else max(newest, ts)
                except ValueError:
                    pass
        token = _text(root, "NextContinuationToken")
        if _text(root, "IsTruncated") != "true" or not token:
            return total, count, newest
    raise BackupError(f"more than {max_pages * max_keys} objects in the bucket: look at it in the Cloudflare dashboard")


# ----------------------------------------------------------------------------- Litestream itself

def litestream_arch(machine: str, is_64bit: bool) -> str:
    """Which build runs here. A 64-bit kernel under a 32-bit Raspberry Pi OS needs the 32-bit build."""
    m = machine.lower()
    if m in ("aarch64", "arm64"):
        return "arm64" if is_64bit else "armv7"
    if m.startswith(("armv7", "armv8")):
        return "armv7"
    if m.startswith("armv6"):
        return "armv6"
    if m in ("x86_64", "amd64"):
        return "amd64"
    raise BackupError(f"Litestream has no build for this processor ({machine})")


def litestream_asset(arch: str) -> tuple[str, str]:
    """(download URL, pinned SHA-256). Refuses when the checksum has not been pinned."""
    name = f"litestream-{LITESTREAM_VERSION}-{LITESTREAM_ASSETS[arch]}.tar.gz"
    sha = LITESTREAM_SHA256.get(arch, "")
    if not SHA256_HEX.fullmatch(sha):
        raise BackupError(f"no pinned SHA-256 for {name} in deploy/backups.py (LITESTREAM_SHA256[{arch!r}]). "
                          "Fill it in from the official release's checksums before turning backups on; "
                          "nothing was downloaded")
    return LITESTREAM_URL.format(version=LITESTREAM_VERSION, name=name), sha


def installed_version(binary: str = BINARY) -> str | None:
    try:
        out = subprocess.run([binary, "version"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def download_verified(url: str, sha: str, dest: str, opener=urllib.request.urlopen) -> None:
    digest = hashlib.sha256()
    size = 0
    with opener(url, timeout=60) as resp, open(dest, "wb") as out:
        while True:
            chunk = resp.read(1 << 16)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_DOWNLOAD:
                raise BackupError(f"{url} is larger than expected; stopped")
            digest.update(chunk)
            out.write(chunk)
    if not hmac.compare_digest(digest.hexdigest(), sha):
        os.remove(dest)
        raise BackupError(f"the SHA-256 of {url} does not match the pinned one: not installed")


def install_litestream(log, dry_run: bool = False, binary: str = BINARY, opener=urllib.request.urlopen,
                       arch: str | None = None) -> None:
    """Download the pinned release for this processor, check it, put the binary in place."""
    if installed_version(binary) == LITESTREAM_VERSION:
        log(f"   litestream {LITESTREAM_VERSION} is already installed")
        return
    import platform
    arch = arch or litestream_arch(platform.machine(), sys.maxsize > 2 ** 32)
    url, sha = litestream_asset(arch)
    if dry_run:
        log(f"   would download {url}, check SHA-256 {sha[:12]}… and install {binary}")
        return
    log(f"   downloading {url}")
    tmp = tempfile.mkdtemp(prefix="litestream-")
    try:
        archive = os.path.join(tmp, "litestream.tar.gz")
        download_verified(url, sha, archive, opener)
        with tarfile.open(archive, "r:gz") as tar:
            member = next((m for m in tar.getmembers() if m.isfile() and os.path.basename(m.name) == "litestream"),
                          None)
            if member is None or member.size > MAX_DOWNLOAD * 4:
                raise BackupError("the archive has no litestream program in it")
            data = tar.extractfile(member).read()
        new = binary + ".new"
        with open(new, "wb") as fh:
            fh.write(data)
        os.chmod(new, 0o755)
        if os.geteuid() == 0:
            os.chown(new, 0, 0)
        os.replace(new, binary)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    version = installed_version(binary)
    if version != LITESTREAM_VERSION:
        raise BackupError(f"{binary} does not run on this machine (wrong build for {arch}?)")
    log(f"   litestream {version} installed in {binary} (SHA-256 checked)")


# ----------------------------------------------------------------------------- generated files

def render_config(db_path: str, env: dict) -> str:
    """litestream.yml. The keys come from the environment (LITESTREAM_ACCESS_KEY_ID/SECRET), not from here."""
    env = validate_env(env)
    return "\n".join([
        "# Written by deploy/install.py. Edit the installer, not this file: an update rewrites it.",
        "# The access keys come from /etc/chesslab/backup.env through the unit's EnvironmentFile=.",
        "dbs:",
        f"  - path: {db_path}",
        "    replicas:",
        "      - type: s3",
        f"        bucket: {env['CHESSLAB_BACKUP_BUCKET']}",
        f"        path: {REPLICA_PATH}",
        f"        endpoint: {env['CHESSLAB_BACKUP_ENDPOINT']}",
        "        region: auto",
        "        force-path-style: true",
        f"        sync-interval: {SYNC_INTERVAL}",
        f"        snapshot-interval: {SNAPSHOT_INTERVAL}",
        f"        retention: {RETENTION}",
        f"        retention-check-interval: {RETENTION_CHECK_INTERVAL}",
        "",
    ])


def render_backup_unit(sandbox: list[str], user: str, data_dir: str, quote, server_unit: str) -> str:
    return "\n".join([
        "# Written by deploy/install.py. Edit the installer, not this file: an update rewrites it.",
        "[Unit]",
        "Description=ChessLab database backup to Cloudflare R2 (Litestream)",
        "After=network-online.target",
        "Wants=network-online.target",
        # Started before the server and so stopped after it: the server never closes the last connection to
        # the database, so SQLite does not checkpoint and delete the WAL behind Litestream's back.
        f"Before={server_unit}",
        f"ConditionPathExists={ENV_PATH}",
        f"ConditionPathExists=!{OVER_LIMIT_FLAG}",
        "",
        "[Service]",
        "Type=simple",
        f"User={user}",
        f"Group={user}",
        f"EnvironmentFile={ENV_PATH}",
        "ExecStart=" + " ".join(quote(a) for a in (BINARY, "replicate", "-config", CONFIG_PATH)),
        "Restart=on-failure",
        "RestartSec=60",
        "TimeoutStopSec=30",
        "Nice=10",
        f"ReadWritePaths={data_dir}",
        "CapabilityBoundingSet=",
        "AmbientCapabilities=",
        *sandbox,
        "",
        "[Install]",
        "WantedBy=multi-user.target",
        "",
    ])


def render_guard_unit(python: str, script: str, quote) -> str:
    return "\n".join([
        "# Written by deploy/install.py. Edit the installer, not this file: an update rewrites it.",
        "[Unit]",
        "Description=ChessLab backup guard: keeps the R2 bucket under 10 GB",
        "After=network-online.target",
        "Wants=network-online.target",
        "",
        "[Service]",
        "Type=oneshot",
        "ExecStart=" + " ".join(quote(a) for a in (python, "-I", script, "backup-guard")),
        "TimeoutStartSec=300",
        "Nice=10",
        # Root, because it reads the secret and stops the backup unit; everything else is read-only for it.
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "ProtectHome=yes",
        "PrivateTmp=yes",
        "PrivateDevices=yes",
        "ProtectKernelTunables=yes",
        "ProtectKernelModules=yes",
        "ProtectControlGroups=yes",
        "RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX",
        "RestrictNamespaces=yes",
        "LockPersonality=yes",
        f"ReadWritePaths={STATUS_DIR}",
        "",
    ])


def render_guard_timer() -> str:
    return "\n".join([
        "# Written by deploy/install.py.",
        "[Unit]",
        "Description=Hourly check of the ChessLab backup bucket size",
        "",
        "[Timer]",
        "OnBootSec=10min",
        "OnUnitActiveSec=1h",
        "RandomizedDelaySec=5min",
        "",
        "[Install]",
        "WantedBy=timers.target",
        "",
    ])


# ----------------------------------------------------------------------------- the guard

ACTIVE = ("active", "activating", "reloading")


def assess(used: int | None, error: str | None, prev: dict | None, service: str, over_flag: bool,
           now: float, newest: float | None = None, objects: int | None = None) -> dict:
    """The new status after one measurement. Pure: the caller stops the unit when `action` is 'stop'.

    Levels: ok; warn (above WARN_BYTES); stop (above STOP_BYTES, or stopped by an earlier check and not
    switched on again); error (the unit is not running, or three measurements in a row failed)."""
    prev = prev or {}
    failures = 0 if used is not None else int(prev.get("failures", 0)) + 1
    known = used if used is not None else prev.get("bytes")
    action = None
    if used is not None and used >= STOP_BYTES:
        level, action = "stop", ("stop" if not over_flag or service in ACTIVE else None)
    elif over_flag:
        level = "stop"
    elif used is None:
        level = "error" if failures >= FAILURES_BEFORE_ALARM else prev.get("level", "ok")
        if level == "stop":
            level = "error"
    elif used >= WARN_BYTES:
        level = "warn"
    else:
        level = "ok"
    if level in ("ok", "warn") and service not in ACTIVE:
        level = "error"
        error = error or f"{UNIT} is {service}"
    return {"version": 1, "checkedAt": now, "level": level, "action": action, "bytes": known,
            "objects": objects if used is not None else prev.get("objects"),
            "lastUpload": newest if used is not None else prev.get("lastUpload"),
            "measuredAt": now if used is not None else prev.get("measuredAt"),
            "failures": failures, "error": error, "service": service, "stoppedByGuard": over_flag or action == "stop",
            "warnBytes": WARN_BYTES, "stopBytes": STOP_BYTES, "limitBytes": LIMIT_BYTES,
            "retentionHours": int(RETENTION.rstrip("h")), "snapshotHours": int(SNAPSHOT_INTERVAL.rstrip("h"))}


def read_status(path: str | None = None) -> dict | None:
    path = path or STATUS_PATH
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def write_status(status: dict, gid: int = 0, path: str | None = None) -> None:
    path = path or STATUS_PATH
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o755, exist_ok=True)
    if os.geteuid() == 0:
        os.chmod(folder, 0o755)
    # Readable by everyone on the Pi: the chess server (user chesslab) shows it on the admin page, and it holds
    # no secret (sizes, times, levels and redacted error text). Group-only access was not enough on a real Pi.
    write_private(path, json.dumps(status, indent=1) + "\n", mode=0o644, uid=0, gid=gid)


def redact(text: str, env: dict) -> str:
    for key in ("LITESTREAM_SECRET_ACCESS_KEY", "LITESTREAM_ACCESS_KEY_ID"):
        if env.get(key):
            text = text.replace(env[key], "***")
    return text


def is_error_line(line: str) -> bool:
    """A Litestream log line that reports a real failure. Lines carry level=INFO/WARN/ERROR; a WARN such as
    "init: cannot determine last wal position, clearing generation" (an empty WAL after the server restarted)
    is normal and Litestream carries on with a new generation, so only ERROR counts. A line without a level
    (a crash, systemd's own messages) counts when it says error."""
    low = line.lower()
    if "level=" in low:
        return "level=error" in low
    return "error" in low or "failed" in low


def last_log_error(run, env: dict) -> str | None:
    """The newest Litestream line of the last hour that reports an error, if any."""
    out = run(["journalctl", "-u", UNIT, "--since", "-1h", "-o", "cat", "--no-pager", "-n", "300"], check=False)
    lines = [ln for ln in (out.stdout or "").splitlines() if is_error_line(ln)]
    return redact(lines[-1].strip(), env)[:300] if lines else None


def run_guard(run, log, gid: int, env: dict | None = None, quiet: bool = False, opener=urllib.request.urlopen,
              status_path: str | None = None, flag_path: str | None = None) -> dict | None:
    """Measure the bucket, write the status file for the admin page, stop the backup when it is too big."""
    status_path, flag_path = status_path or STATUS_PATH, flag_path or OVER_LIMIT_FLAG
    if env is None:
        env = read_env()
    if env is None:
        if os.path.exists(status_path):
            os.remove(status_path)      # backups are off: the admin page says so
        return None
    prev = read_status(status_path)
    try:
        used, objects, newest = list_bucket(env, opener=opener)
        error = None
    except BackupError as exc:
        used = objects = newest = None
        error = str(exc)
    service = (run(["systemctl", "is-active", UNIT], check=False).stdout or "").strip() or "unknown"
    status = assess(used, error, prev, service, os.path.exists(flag_path), time.time(), newest, objects)
    if status["action"] == "stop":
        os.makedirs(os.path.dirname(flag_path), mode=0o755, exist_ok=True)
        with open(flag_path, "w", encoding="utf-8") as fh:
            fh.write(f"bucket reached {used} bytes at {datetime.datetime.now().isoformat(timespec='seconds')}\n")
        run(["systemctl", "disable", "--now", UNIT], check=False)
        status["service"] = (run(["systemctl", "is-active", UNIT], check=False).stdout or "").strip() or "inactive"
        log(f"backups STOPPED: the bucket holds {used / GB:.2f} GB (stop at {STOP_BYTES / GB:.0f} GB, "
            f"hard limit {LIMIT_BYTES / GB:.0f} GB)")
    status["recentError"] = last_log_error(run, env)
    write_status(status, gid, status_path)
    if not quiet:
        size = f"{status['bytes'] / GB:.3f} GB" if status["bytes"] is not None else "unknown"
        log(f"bucket {env['CHESSLAB_BACKUP_BUCKET']}: {size} in {status['objects']} objects; level {status['level']}; "
            f"{UNIT} {status['service']}" + (f"; {status['error']}" if status["error"] else ""))
    return status


# ----------------------------------------------------------------------------- restore

def check_database(path: str) -> dict:
    """Integrity check and a few counts of a restored copy. Raises BackupError when it is not usable."""
    try:
        conn = sqlite3.connect(path)
        try:
            result = [r[0] for r in conn.execute("PRAGMA integrity_check").fetchall()]
            if result != ["ok"]:
                raise BackupError("the restored database fails the integrity check: " + "; ".join(result[:5]))
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if version < 1 or "users" not in tables or "games" not in tables:
                raise BackupError("the restored file is not a ChessLab database")
            users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            games = conn.execute("SELECT COUNT(*) FROM games").fetchone()[0]
            last = conn.execute("SELECT MAX(COALESCE(ended_at, created_at)) FROM games").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        raise BackupError(f"the restored file cannot be read as a database: {exc}") from None
    return {"schema": version, "users": users, "games": games, "lastGame": last}


def sidecars(db_path: str) -> list[str]:
    return [db_path + s for s in ("", "-wal", "-shm")]


def shadow_dir(db_path: str) -> str:
    """Litestream's own working directory next to the database."""
    return os.path.join(os.path.dirname(db_path), "." + os.path.basename(db_path) + "-litestream")


def set_aside(db_path: str, stamp: str, tag: str = "before-restore") -> str:
    """Rename the database and its -wal/-shm out of the way (kept, not copied). Returns the new name."""
    base = f"{db_path}.{tag}-{stamp}"
    for path, suffix in zip(sidecars(db_path), ("", "-wal", "-shm")):
        if os.path.lexists(path):
            os.rename(path, base + suffix)
    return base


def swap_in(restored: str, db_path: str, stamp: str, uid: int, gid: int) -> str:
    """Put a restored copy in place of the database; the old one is kept beside it. Returns its name."""
    old = set_aside(db_path, stamp)
    shutil.rmtree(shadow_dir(db_path), ignore_errors=True)   # Litestream starts a new generation from here
    if os.geteuid() == 0:
        os.chown(restored, uid, gid)
    os.chmod(restored, 0o640)
    try:
        os.rename(restored, db_path)
    except OSError:
        shutil.move(restored, db_path)
    return old


def swap_back(db_path: str, old: str, stamp: str) -> None:
    """Undo swap_in: the restored copy goes aside as failed, the old database comes back."""
    set_aside(db_path, stamp, tag="failed-restore")
    for path, suffix in zip(sidecars(db_path), ("", "-wal", "-shm")):
        if os.path.lexists(old + suffix):
            os.rename(old + suffix, path)


def litestream_env(env: dict) -> dict:
    out = dict(os.environ)
    out.update({k: env[k] for k in ("LITESTREAM_ACCESS_KEY_ID", "LITESTREAM_SECRET_ACCESS_KEY")})
    return out


def restore_to(env: dict, db_path: str, out_path: str, at: str | None = None, run=subprocess.run) -> None:
    """`litestream restore` of the newest (or a past) state into out_path, which must not exist yet."""
    cmd = [BINARY, "restore", "-config", CONFIG_PATH, "-o", out_path]
    if at:
        cmd += ["-timestamp", at]
    cmd.append(db_path)
    result = run(cmd, capture_output=True, text=True, env=litestream_env(env))
    if result.returncode != 0 or not os.path.exists(out_path):
        detail = redact((result.stderr or result.stdout or "").strip(), env)[-500:]
        raise BackupError(f"litestream restore failed: {detail or 'no output'}")
