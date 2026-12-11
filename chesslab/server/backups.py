"""Backup status for the admin page.

The backups themselves run outside the server: Litestream (chesslab-backup.service) streams the database to a
Cloudflare R2 bucket, and an hourly root timer (`deploy/install.py backup-guard`) measures the bucket and writes
STATUS_PATH. The server holds no keys and cannot reach the bucket; it only reads that file, shows it to the
admins and leaves one event in the admin feed when the state turns bad (or good again), so the warning about
the 10 GB limit reaches someone who looks at the site rather than at the Pi's logs.
"""

from __future__ import annotations

import json
import logging
import os
import time

log = logging.getLogger("chesslab.server")

STATUS_PATH = "/var/lib/chesslab-backup/status.json"     # written by deploy/backups.py (root), read here
CHECK_EVERY = 300          # seconds between looks at the file for the feed events
STALE_AFTER = 3 * 3600     # the guard runs hourly; three hours without a check means it does not run
ALERT_SETTING = "backup_alert"
ALARMS = ("warn", "stop", "error", "stale")


def _ms(ts) -> int | None:
    return int(ts * 1000) if isinstance(ts, (int, float)) and ts > 0 else None


def _int(value) -> int | None:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _text(value, limit: int = 300) -> str | None:
    return value[:limit] if isinstance(value, str) and value else None


class BackupMonitor:
    def __init__(self, server, path: str = STATUS_PATH):
        self.s = server
        self.path = path
        self._cache: tuple[float, int, dict | None] | None = None
        self._next_check = 0.0

    def read(self) -> dict | None:
        """The guard's status file, re-read only when it changed. None when there is no file (backups off).
        A file that is there but cannot be read gives {"_problem": why}, so the page does not say "off"."""
        try:
            st = os.stat(self.path)
        except FileNotFoundError:
            self._cache = None
            return None
        except OSError as exc:
            self._cache = None
            return {"_problem": f"the server cannot read {self.path}: {exc.strerror or exc}"}
        key = (st.st_mtime, st.st_size)
        if self._cache is None or self._cache[:2] != key:
            try:
                with open(self.path, encoding="utf-8") as fh:
                    data = json.load(fh) if st.st_size < 65536 else None
                if not isinstance(data, dict):
                    data = {"_problem": f"{self.path} is not a status file"}
            except OSError as exc:
                data = {"_problem": f"the server cannot read {self.path}: {exc.strerror or exc}"}
            except ValueError:
                data = {"_problem": f"{self.path} is not a status file"}
            self._cache = (*key, data)
        return self._cache[2]

    def to_json(self, now: float | None = None) -> dict:
        data = self.read()
        if data is None:
            return {"enabled": False}
        if "_problem" in data:
            log.warning("backup status: %s", data["_problem"])
            return {"enabled": True, "level": "error", "error": data["_problem"]}
        now = time.time() if now is None else now
        checked = data.get("checkedAt")
        stale = not isinstance(checked, (int, float)) or now - checked > STALE_AFTER
        level = data.get("level") if data.get("level") in ("ok", "warn", "stop", "error") else "error"
        return {"enabled": True, "level": "stale" if stale and level != "stop" else level,
                "bytes": _int(data.get("bytes")), "objects": _int(data.get("objects")),
                "limitBytes": _int(data.get("limitBytes")), "warnBytes": _int(data.get("warnBytes")),
                "stopBytes": _int(data.get("stopBytes")), "lastUpload": _ms(data.get("lastUpload")),
                "checkedAt": _ms(checked), "service": _text(data.get("service"), 40),
                "error": _text(data.get("error")), "recentError": _text(data.get("recentError")),
                "retentionHours": _int(data.get("retentionHours"))}

    def tick(self, now: float | None = None) -> None:
        """Called by the housekeeping loop: one feed event when the backup state changes for the worse or
        recovers. The last state is kept in the settings, so a restart does not repeat the event."""
        now = time.time() if now is None else now
        if now < self._next_check:
            return
        self._next_check = now + CHECK_EVERY
        try:
            self._check(now)
        except Exception:  # noqa: BLE001 - runs in the housekeeping loop, which must keep going
            log.exception("backup status check failed")

    def _check(self, now: float) -> None:
        status = self.to_json(now)
        level = status["level"] if status["enabled"] else "off"
        before = self.s.db.get_setting(ALERT_SETTING, "ok")
        if level == before:
            return
        self.s.db.set_setting(ALERT_SETTING, level)
        if level in ALARMS:
            kind = f"backup_{level}"
        elif level == "ok" and before in ALARMS:
            kind = "backup_ok"
        else:
            return          # turned on or off by the owner: not news
        self.s.watch.record(kind, data={"bytes": status.get("bytes"), "limit": status.get("limitBytes"),
                                        "error": status.get("error")})
