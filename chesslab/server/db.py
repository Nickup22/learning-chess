"""SQLite storage (stdlib sqlite3). All calls are synchronous and fast; the server
runs them on the event loop thread, which keeps the code simple for a single-node server."""

from __future__ import annotations

import json
import os
import sqlite3
import time

from ..rating import DEFAULT_RATING, DEFAULT_RD, DEFAULT_VOL, Glicko

MIGRATIONS = [
    # 1: initial schema
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY,
        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
        password_hash TEXT,
        created_at REAL NOT NULL,
        last_seen REAL,
        is_bot INTEGER NOT NULL DEFAULT 0,
        builtin INTEGER NOT NULL DEFAULT 0,
        title TEXT,
        bio TEXT NOT NULL DEFAULT '',
        disabled INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE ratings (
        user_id INTEGER NOT NULL REFERENCES users(id),
        perf TEXT NOT NULL,
        rating REAL NOT NULL,
        rd REAL NOT NULL,
        vol REAL NOT NULL,
        games INTEGER NOT NULL DEFAULT 0,
        wins INTEGER NOT NULL DEFAULT 0,
        losses INTEGER NOT NULL DEFAULT 0,
        draws INTEGER NOT NULL DEFAULT 0,
        updated_at REAL,
        PRIMARY KEY (user_id, perf)
    );
    CREATE INDEX ratings_perf ON ratings(perf, rating);
    CREATE TABLE tokens (
        id INTEGER PRIMARY KEY,
        token_hash TEXT NOT NULL UNIQUE,
        user_id INTEGER NOT NULL REFERENCES users(id),
        kind TEXT NOT NULL,
        name TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL,
        expires_at REAL,
        last_used REAL
    );
    CREATE TABLE games (
        id TEXT PRIMARY KEY,
        source TEXT NOT NULL,
        white_id INTEGER,
        black_id INTEGER,
        white_name TEXT NOT NULL,
        black_name TEXT NOT NULL,
        white_rating INTEGER,
        black_rating INTEGER,
        white_diff INTEGER,
        black_diff INTEGER,
        rated INTEGER NOT NULL DEFAULT 0,
        perf TEXT,
        tc_base INTEGER,
        tc_inc INTEGER,
        initial_fen TEXT NOT NULL,
        moves TEXT NOT NULL DEFAULT '',
        clock_log TEXT NOT NULL DEFAULT '',
        clock_white INTEGER,
        clock_black INTEGER,
        status TEXT NOT NULL,
        result TEXT NOT NULL DEFAULT '*',
        headers TEXT,
        owner_id INTEGER,
        created_at REAL NOT NULL,
        ended_at REAL,
        updated_at REAL
    );
    CREATE INDEX games_white ON games(white_id, created_at);
    CREATE INDEX games_black ON games(black_id, created_at);
    CREATE INDEX games_owner ON games(owner_id, created_at);
    CREATE INDEX games_status ON games(status);
    CREATE TABLE chat (
        id INTEGER PRIMARY KEY,
        room TEXT NOT NULL,
        user_id INTEGER,
        username TEXT NOT NULL,
        text TEXT NOT NULL,
        ts REAL NOT NULL
    );
    CREATE INDEX chat_room ON chat(room, id);
    CREATE TABLE analysis (
        game_id TEXT PRIMARY KEY,
        engine TEXT,
        depth INTEGER,
        data TEXT NOT NULL,
        created_at REAL NOT NULL
    );
    CREATE TABLE puzzles (
        id INTEGER PRIMARY KEY,
        ext_id TEXT UNIQUE,
        fen TEXT NOT NULL,
        moves TEXT NOT NULL,
        setup INTEGER NOT NULL DEFAULT 1,
        rating REAL NOT NULL,
        rd REAL NOT NULL,
        vol REAL NOT NULL,
        plays INTEGER NOT NULL DEFAULT 0,
        themes TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL,
        game_id TEXT,
        owner_id INTEGER,
        created_at REAL NOT NULL
    );
    CREATE INDEX puzzles_rating ON puzzles(source, rating);
    CREATE INDEX puzzles_owner ON puzzles(owner_id, source);
    CREATE TABLE puzzle_attempts (
        user_id INTEGER NOT NULL,
        puzzle_id INTEGER NOT NULL,
        win INTEGER NOT NULL,
        ts REAL NOT NULL,
        PRIMARY KEY (user_id, puzzle_id)
    );
    """,
    # 2: bot profiles (one bot account, several levels/versions, each with its own rating),
    #    admins and server settings
    """
    CREATE TABLE ratings_v2 (
        user_id INTEGER NOT NULL REFERENCES users(id),
        perf TEXT NOT NULL,
        profile TEXT NOT NULL DEFAULT '',
        rating REAL NOT NULL,
        rd REAL NOT NULL,
        vol REAL NOT NULL,
        games INTEGER NOT NULL DEFAULT 0,
        wins INTEGER NOT NULL DEFAULT 0,
        losses INTEGER NOT NULL DEFAULT 0,
        draws INTEGER NOT NULL DEFAULT 0,
        updated_at REAL,
        PRIMARY KEY (user_id, perf, profile)
    );
    INSERT INTO ratings_v2 (user_id, perf, profile, rating, rd, vol, games, wins, losses, draws, updated_at)
        SELECT user_id, perf, '', rating, rd, vol, games, wins, losses, draws, updated_at FROM ratings;
    DROP TABLE ratings;
    ALTER TABLE ratings_v2 RENAME TO ratings;
    CREATE INDEX ratings_perf ON ratings(perf, rating);
    CREATE TABLE bot_profiles (
        user_id INTEGER NOT NULL REFERENCES users(id),
        pid TEXT NOT NULL,
        name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        rating_hint INTEGER,
        position INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (user_id, pid)
    );
    ALTER TABLE games ADD COLUMN white_profile TEXT;
    ALTER TABLE games ADD COLUMN black_profile TEXT;
    ALTER TABLE games ADD COLUMN extra TEXT;
    ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0;
    UPDATE users SET is_admin = 1 WHERE id = (
        SELECT id FROM users WHERE is_bot = 0 AND password_hash IS NOT NULL ORDER BY created_at, id LIMIT 1);
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
    # 3: engine tournaments (entrants and pairings are small JSON lists)
    """
    CREATE TABLE tournaments (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        kind TEXT NOT NULL,
        tc_base INTEGER,
        tc_inc INTEGER,
        rated INTEGER NOT NULL DEFAULT 0,
        rounds INTEGER NOT NULL,
        concurrency INTEGER NOT NULL DEFAULT 1,
        openings INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL,
        owner_id INTEGER,
        created_at REAL NOT NULL,
        started_at REAL,
        ended_at REAL,
        entrants TEXT NOT NULL DEFAULT '[]',
        pairings TEXT NOT NULL DEFAULT '[]'
    );
    CREATE INDEX tournaments_status ON tournaments(status, created_at);
    """,
    # 4: what administrators can see: an event log (sign-ins, addresses, profile changes), where and on what
    #    each session was used, notes about users and an audit log of what administrators themselves did
    """
    CREATE TABLE events (
        id INTEGER PRIMARY KEY,
        ts REAL NOT NULL,
        user_id INTEGER,
        username TEXT,
        kind TEXT NOT NULL,
        ip TEXT,
        ua TEXT,
        data TEXT
    );
    CREATE INDEX events_user ON events(user_id, id);
    CREATE INDEX events_kind ON events(kind, id);
    CREATE INDEX events_ip ON events(ip, id);
    CREATE INDEX chat_user ON chat(user_id, id);
    ALTER TABLE tokens ADD COLUMN ip TEXT;
    ALTER TABLE tokens ADD COLUMN ua TEXT;
    ALTER TABLE tokens ADD COLUMN last_ip TEXT;
    ALTER TABLE tokens ADD COLUMN last_ua TEXT;
    ALTER TABLE users ADD COLUMN last_ip TEXT;
    ALTER TABLE users ADD COLUMN last_ua TEXT;
    ALTER TABLE users ADD COLUMN disabled_reason TEXT;
    ALTER TABLE users ADD COLUMN disabled_at REAL;
    CREATE TABLE notes (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL,
        admin_id INTEGER,
        admin_name TEXT NOT NULL,
        text TEXT NOT NULL,
        ts REAL NOT NULL
    );
    CREATE INDEX notes_user ON notes(user_id, id);
    CREATE TABLE audit (
        id INTEGER PRIMARY KEY,
        ts REAL NOT NULL,
        admin_id INTEGER,
        admin_name TEXT NOT NULL,
        action TEXT NOT NULL,
        target TEXT,
        data TEXT
    );
    CREATE INDEX audit_id ON audit(id);
    """,
    # 5: announcements shown to everyone (one text per language)
    """
    CREATE TABLE announcements (
        id INTEGER PRIMARY KEY,
        created_at REAL NOT NULL,
        admin_name TEXT NOT NULL,
        texts TEXT NOT NULL,
        level TEXT NOT NULL DEFAULT 'info',
        expires_at REAL,
        active INTEGER NOT NULL DEFAULT 1
    );
    CREATE TABLE announcement_seen (
        announcement_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        ts REAL NOT NULL,
        PRIMARY KEY (announcement_id, user_id)
    );
    """,
    # 6: the device each event and session came from: a signed cookie, because behind a tunnel every
    #    visitor has the same address (see server/identity.py)
    """
    ALTER TABLE events ADD COLUMN device TEXT;
    CREATE INDEX events_device ON events(device, id);
    ALTER TABLE tokens ADD COLUMN device TEXT;
    """,
    # 7: fair play: suspicious games and temporary matchmaking bans (see server/fairplay.py)
    """
    CREATE TABLE fair_play_flags (
        id INTEGER PRIMARY KEY,
        ts REAL NOT NULL,
        user_id INTEGER NOT NULL,
        game_id TEXT,
        kind TEXT NOT NULL,
        data TEXT
    );
    CREATE INDEX fair_play_flags_user ON fair_play_flags(user_id, ts);
    CREATE INDEX fair_play_flags_game ON fair_play_flags(game_id);
    CREATE TABLE matchmaking_bans (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL,
        created_at REAL NOT NULL,
        until REAL NOT NULL,
        reason TEXT NOT NULL,
        by_admin TEXT,
        lifted_at REAL,
        lifted_by TEXT
    );
    CREATE INDEX matchmaking_bans_user ON matchmaking_bans(user_id, until);
    """,
    # 8: profile pictures, redrawn by the server (see server/avatars.py); users.avatar_at tells clients
    #    whether there is one and when it changed
    """
    CREATE TABLE avatars (
        user_id INTEGER PRIMARY KEY,
        png BLOB NOT NULL,
        updated_at REAL NOT NULL
    );
    ALTER TABLE users ADD COLUMN avatar_at REAL;
    """,
    # correspondence games: days per move, and the wall-clock time (epoch seconds) by which the side to
    # move must move, so the deadline survives a restart (tc_base stays empty: older code sees no clock)
    """
    ALTER TABLE games ADD COLUMN tc_days INTEGER;
    ALTER TABLE games ADD COLUMN deadline REAL;
    """,
    # web push subscriptions, one per browser (see server/push.py)
    """
    CREATE TABLE push_subscriptions (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        endpoint TEXT NOT NULL UNIQUE,
        lang TEXT,
        device TEXT,
        created_at REAL NOT NULL
    );
    CREATE INDEX push_subscriptions_user ON push_subscriptions(user_id);
    """,
    # challenge links: a friend who opens /c/<token> starts a game with the sender (see server/invites.py)
    """
    CREATE TABLE invites (
        token TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        base INTEGER,
        inc INTEGER,
        days INTEGER,
        rated INTEGER NOT NULL DEFAULT 0,
        color TEXT NOT NULL DEFAULT 'random',
        status TEXT NOT NULL DEFAULT 'open',
        used_by INTEGER,
        used_at REAL,
        game_id TEXT
    );
    CREATE INDEX invites_user ON invites(user_id, status);
    """,
    # reports about players, messages to the administrators and password resets through an administrator
    # (see server/support.py)
    """
    CREATE TABLE reports (
        id INTEGER PRIMARY KEY,
        ts REAL NOT NULL,
        reporter_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        game_id TEXT,
        reason TEXT NOT NULL,
        text TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'new',
        resolved_at REAL,
        resolved_by TEXT,
        resolution TEXT
    );
    CREATE INDEX reports_status ON reports(status, id);
    CREATE INDEX reports_user ON reports(user_id, id);
    CREATE INDEX reports_reporter ON reports(reporter_id, ts);
    CREATE TABLE tickets (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,
        user_id INTEGER,
        username TEXT,
        contact TEXT,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        status TEXT NOT NULL DEFAULT 'open',
        closed_at REAL,
        closed_by TEXT,
        user_unread INTEGER NOT NULL DEFAULT 0,
        ip TEXT,
        device TEXT
    );
    CREATE INDEX tickets_status ON tickets(status, updated_at);
    CREATE INDEX tickets_user ON tickets(user_id, id);
    CREATE TABLE ticket_messages (
        id INTEGER PRIMARY KEY,
        ticket_id INTEGER NOT NULL,
        ts REAL NOT NULL,
        author_id INTEGER,
        author TEXT NOT NULL,
        from_admin INTEGER NOT NULL DEFAULT 0,
        text TEXT NOT NULL
    );
    CREATE INDEX ticket_messages_ticket ON ticket_messages(ticket_id, id);
    CREATE INDEX ticket_messages_author ON ticket_messages(author_id, ts);
    CREATE TABLE password_resets (
        id INTEGER PRIMARY KEY,
        token_hash TEXT NOT NULL UNIQUE,
        user_id INTEGER NOT NULL,
        ticket_id INTEGER,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        admin_id INTEGER,
        admin_name TEXT NOT NULL,
        used_at REAL
    );
    CREATE INDEX password_resets_user ON password_resets(user_id, id);
    """,
]


class Database:
    def __init__(self, path: str):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        # timeout: wait up to 5 s for a lock. Litestream (off-site backups, deploy/backups.py) takes the write
        # lock for a moment when it checkpoints. Leave checkpoints to SQLite's automatic PASSIVE ones and to
        # Litestream: no wal_checkpoint(RESTART/TRUNCATE), no deleting or replacing the -wal file or the database
        # while the server runs, or Litestream loses its place and uploads a full snapshot again.
        self.conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=5.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
            self.conn.execute("PRAGMA synchronous = NORMAL")
        self._migrate()

    def _migrate(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        for i, sql in enumerate(MIGRATIONS[version:], start=version + 1):
            with self.transaction():
                for stmt in _split_sql(sql):
                    self.conn.execute(stmt)
                self.conn.execute(f"PRAGMA user_version = {i}")

    def transaction(self):
        return _Transaction(self.conn)

    def close(self) -> None:
        self.conn.close()

    def _one(self, sql: str, args=()):
        return self.conn.execute(sql, args).fetchone()

    def _all(self, sql: str, args=()):
        return self.conn.execute(sql, args).fetchall()

    # -- users -------------------------------------------------------------------

    def create_user(self, username: str, password_hash: str | None, is_bot: bool = False,
                    builtin: bool = False, bio: str = "", title: str | None = None, is_admin: bool = False) -> int:
        cur = self.conn.execute(
            """INSERT INTO users (username, password_hash, created_at, is_bot, builtin, bio, title, is_admin)
               VALUES (?,?,?,?,?,?,?,?)""",
            (username, password_hash, time.time(), int(is_bot), int(builtin), bio, title, int(is_admin)))
        return cur.lastrowid

    def count_admins(self) -> int:
        return self._one("SELECT COUNT(*) FROM users WHERE is_admin = 1 AND disabled = 0")[0]

    def get_user(self, user_id: int):
        return self._one("SELECT * FROM users WHERE id = ?", (user_id,))

    def get_user_by_name(self, username: str):
        return self._one("SELECT * FROM users WHERE username = ?", (username,))

    def update_user(self, user_id: int, **fields) -> None:
        allowed = {"password_hash", "last_seen", "is_bot", "builtin", "title", "bio", "disabled", "is_admin",
                   "disabled_reason", "disabled_at", "last_ip", "last_ua"}
        keys = [k for k in fields if k in allowed]
        if keys:
            self.conn.execute(f"UPDATE users SET {', '.join(k + ' = ?' for k in keys)} WHERE id = ?",
                              [fields[k] for k in keys] + [user_id])

    def list_bots(self):
        return self._all("SELECT * FROM users WHERE is_bot = 1 AND disabled = 0 ORDER BY builtin DESC, username")

    def search_users(self, prefix: str, limit: int = 10):
        return self._all("SELECT * FROM users WHERE username LIKE ? ESCAPE '\\' ORDER BY username LIMIT ?",
                         (prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%", limit))

    def count_user_games(self, user_id: int) -> int:
        return self._one("SELECT COUNT(*) FROM games WHERE (white_id = ? OR black_id = ?) AND source = 'live'",
                         (user_id, user_id))[0]

    # -- ratings -------------------------------------------------------------------
    # A rating belongs to (user, perf, profile); profile is '' except for bot profiles.

    def get_rating(self, user_id: int, perf: str, profile: str = "", default: float | None = None,
                   default_rd: float | None = None):
        row = self._one("SELECT * FROM ratings WHERE user_id = ? AND perf = ? AND profile = ?",
                        (user_id, perf, profile or ""))
        if row is None:
            return {"perf": perf, "profile": profile or "", "rating": default or DEFAULT_RATING,
                    "rd": default_rd or DEFAULT_RD, "vol": DEFAULT_VOL, "games": 0, "wins": 0, "losses": 0,
                    "draws": 0, "updated_at": None}
        return dict(row)

    def get_ratings(self, user_id: int, profile: str = "") -> dict:
        return {row["perf"]: dict(row) for row in
                self._all("SELECT * FROM ratings WHERE user_id = ? AND profile = ?", (user_id, profile or ""))}

    def get_profile_ratings(self, user_id: int) -> dict:
        """{profile: {perf: row}} for every profile of a user that has ratings."""
        result: dict[str, dict] = {}
        for row in self._all("SELECT * FROM ratings WHERE user_id = ?", (user_id,)):
            result.setdefault(row["profile"], {})[row["perf"]] = dict(row)
        return result

    def save_rating(self, user_id: int, perf: str, glicko: Glicko, score: float | None, profile: str = "") -> None:
        win, loss, draw = (score == 1.0), (score == 0.0), (score == 0.5)
        self.conn.execute(
            """INSERT INTO ratings (user_id, perf, profile, rating, rd, vol, games, wins, losses, draws, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(user_id, perf, profile) DO UPDATE SET rating=excluded.rating, rd=excluded.rd,
                 vol=excluded.vol, games=games+excluded.games, wins=wins+excluded.wins,
                 losses=losses+excluded.losses, draws=draws+excluded.draws, updated_at=excluded.updated_at""",
            (user_id, perf, profile or "", glicko.rating, glicko.rd, glicko.vol, int(score is not None), int(win),
             int(loss), int(draw), time.time()))

    def leaderboard(self, perf: str, limit: int = 50, bots: bool | None = None):
        sql = """SELECT u.username, u.is_bot, u.title, r.*, bp.name AS profile_name
                 FROM ratings r JOIN users u ON u.id = r.user_id
                 LEFT JOIN bot_profiles bp ON bp.user_id = r.user_id AND bp.pid = r.profile
                 WHERE r.perf = ? AND r.games > 0 AND u.disabled = 0"""
        args: list = [perf]
        if bots is not None:
            sql += " AND u.is_bot = ?"
            args.append(int(bots))
        return self._all(sql + " ORDER BY r.rating DESC LIMIT ?", args + [limit])

    # -- bot profiles ----------------------------------------------------------------

    def set_bot_profiles(self, user_id: int, profiles: list[dict]) -> None:
        with self.transaction():
            self.conn.execute("DELETE FROM bot_profiles WHERE user_id = ?", (user_id,))
            for i, p in enumerate(profiles):
                self.conn.execute(
                    "INSERT INTO bot_profiles (user_id, pid, name, description, rating_hint, position) "
                    "VALUES (?,?,?,?,?,?)",
                    (user_id, p["id"], p["name"], p.get("description", ""), p.get("ratingHint"), i))

    def bot_profiles(self, user_id: int):
        return self._all("SELECT * FROM bot_profiles WHERE user_id = ? ORDER BY position", (user_id,))

    def get_bot_profile(self, user_id: int, pid: str):
        return self._one("SELECT * FROM bot_profiles WHERE user_id = ? AND pid = ?", (user_id, pid))

    # -- tournaments -----------------------------------------------------------------

    def save_tournament(self, row: dict) -> None:
        keys = list(row)
        self.conn.execute(
            f"INSERT INTO tournaments ({', '.join(keys)}) VALUES ({', '.join('?' for _ in keys)}) "
            f"ON CONFLICT(id) DO UPDATE SET {', '.join(k + ' = excluded.' + k for k in keys if k != 'id')}",
            [row[k] for k in keys])

    def get_tournament(self, tournament_id: str):
        return self._one("SELECT * FROM tournaments WHERE id = ?", (tournament_id,))

    def list_tournaments(self, statuses=None, limit: int = 50):
        if statuses:
            marks = ", ".join("?" for _ in statuses)
            return self._all(f"SELECT * FROM tournaments WHERE status IN ({marks}) ORDER BY created_at DESC LIMIT ?",
                             list(statuses) + [limit])
        return self._all("SELECT * FROM tournaments ORDER BY created_at DESC LIMIT ?", (limit,))

    def games_by_ids(self, ids: list[str]):
        if not ids:
            return []
        marks = ", ".join("?" for _ in ids)
        return self._all(f"SELECT * FROM games WHERE id IN ({marks})", ids)

    # -- settings --------------------------------------------------------------------

    def get_setting(self, key: str, default=None):
        row = self._one("SELECT value FROM settings WHERE key = ?", (key,))
        return json.loads(row["value"]) if row is not None else default

    def set_setting(self, key: str, value) -> None:
        self.conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                          "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, json.dumps(value)))

    # -- tokens --------------------------------------------------------------------

    def add_token(self, token_hash: str, user_id: int, kind: str, name: str = "", expires_at: float | None = None,
                  ip: str | None = None, ua: str | None = None, device: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO tokens (token_hash, user_id, kind, name, created_at, expires_at, ip, ua, last_ip, last_ua, "
            "device) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (token_hash, user_id, kind, name, time.time(), expires_at, ip, ua, ip, ua, device))
        return cur.lastrowid

    def user_for_token(self, token_hash: str):
        row = self._one(
            """SELECT u.*, t.id AS token_id, t.kind AS token_kind, t.expires_at AS token_expires,
                      t.last_used AS token_last_used, t.last_ip AS token_last_ip
               FROM tokens t JOIN users u ON u.id = t.user_id WHERE t.token_hash = ?""", (token_hash,))
        if row is None or row["disabled"]:
            return None
        if row["token_expires"] is not None and row["token_expires"] < time.time():
            self.conn.execute("DELETE FROM tokens WHERE id = ?", (row["token_id"],))
            return None
        return row

    def touch_token(self, token_id: int, user_id: int | None = None, ip: str | None = None,
                    ua: str | None = None) -> None:
        now = time.time()
        self.conn.execute("UPDATE tokens SET last_used = ?, last_ip = COALESCE(?, last_ip), "
                          "last_ua = COALESCE(?, last_ua) WHERE id = ?", (now, ip, ua, token_id))
        if user_id is not None:
            self.conn.execute("UPDATE users SET last_seen = ?, last_ip = COALESCE(?, last_ip), "
                              "last_ua = COALESCE(?, last_ua) WHERE id = ?", (now, ip, ua, user_id))

    def delete_token_hash(self, token_hash: str) -> None:
        self.conn.execute("DELETE FROM tokens WHERE token_hash = ?", (token_hash,))

    def delete_user_tokens(self, user_id: int) -> None:
        self.conn.execute("DELETE FROM tokens WHERE user_id = ?", (user_id,))

    def list_tokens(self, user_id: int, kind: str = "api"):
        return self._all("SELECT id, name, created_at, last_used FROM tokens WHERE user_id = ? AND kind = ? ORDER BY id",
                         (user_id, kind))

    def delete_token(self, user_id: int, token_id: int) -> bool:
        return self.conn.execute("DELETE FROM tokens WHERE id = ? AND user_id = ?", (token_id, user_id)).rowcount > 0

    # -- games ---------------------------------------------------------------------

    def insert_game(self, row: dict) -> None:
        keys = list(row)
        self.conn.execute(f"INSERT INTO games ({', '.join(keys)}) VALUES ({', '.join('?' for _ in keys)})",
                          [row[k] for k in keys])

    def update_game(self, game_id: str, **fields) -> None:
        fields["updated_at"] = time.time()
        keys = list(fields)
        self.conn.execute(f"UPDATE games SET {', '.join(k + ' = ?' for k in keys)} WHERE id = ?",
                          [fields[k] for k in keys] + [game_id])

    def get_game(self, game_id: str):
        return self._one("SELECT * FROM games WHERE id = ?", (game_id,))

    def game_exists(self, game_id: str) -> bool:
        return self._one("SELECT 1 FROM games WHERE id = ?", (game_id,)) is not None

    def user_games(self, user_id: int, limit: int = 20, offset: int = 0, include_imported: bool = True):
        sql = """SELECT * FROM games WHERE (white_id = ? OR black_id = ?) AND status != 'started'"""
        args = [user_id, user_id]
        if include_imported:
            sql = """SELECT * FROM games WHERE ((white_id = ? OR black_id = ?) AND status != 'started')
                     OR owner_id = ?"""
            args.append(user_id)
        sql += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        return self._all(sql, args + [limit, offset])

    def started_games(self):
        return self._all("SELECT * FROM games WHERE status = 'started'")

    def recent_games(self, limit: int = 20):
        return self._all("SELECT * FROM games WHERE source = 'live' AND status NOT IN ('started', 'aborted') "
                         "ORDER BY ended_at DESC LIMIT ?", (limit,))

    # -- chat ----------------------------------------------------------------------

    def add_chat(self, room: str, user_id: int | None, username: str, text: str, ts: float) -> int:
        return self.conn.execute("INSERT INTO chat (room, user_id, username, text, ts) VALUES (?,?,?,?,?)",
                                 (room, user_id, username, text, ts)).lastrowid

    def chat_history(self, room: str, limit: int = 50):
        rows = self._all("SELECT * FROM chat WHERE room = ? ORDER BY id DESC LIMIT ?", (room, limit))
        return list(reversed(rows))

    def dm_partners(self, user_id: int):
        prefix = "dm:"
        rows = self._all("SELECT room, MAX(ts) AS ts FROM chat WHERE room LIKE ? AND (room LIKE ? OR room LIKE ?) "
                         "GROUP BY room ORDER BY ts DESC LIMIT 50",
                         (prefix + "%", f"dm:{user_id}:%", f"dm:%:{user_id}"))
        return rows

    # -- analysis ------------------------------------------------------------------

    def save_analysis(self, game_id: str, engine: str, depth: int, data: dict) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO analysis (game_id, engine, depth, data, created_at) VALUES (?,?,?,?,?)",
            (game_id, engine, depth, json.dumps(data, separators=(",", ":")), time.time()))

    def analysed_ids(self, ids: list[str]) -> set[str]:
        if not ids:
            return set()
        marks = ", ".join("?" for _ in ids)
        return {r["game_id"] for r in self._all(f"SELECT game_id FROM analysis WHERE game_id IN ({marks})", ids)}

    def get_analysis(self, game_id: str):
        row = self._one("SELECT * FROM analysis WHERE game_id = ?", (game_id,))
        if row is None:
            return None
        return {"engine": row["engine"], "depth": row["depth"], "createdAt": int(row["created_at"] * 1000),
                **json.loads(row["data"])}

    # -- puzzles -------------------------------------------------------------------

    def add_puzzle(self, fen: str, moves: str, rating: float, source: str, themes: str = "", setup: bool = True,
                   ext_id: str | None = None, game_id: str | None = None, owner_id: int | None = None,
                   rd: float = 150.0) -> int | None:
        cur = self.conn.execute(
            """INSERT OR IGNORE INTO puzzles (ext_id, fen, moves, setup, rating, rd, vol, themes, source, game_id,
               owner_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (ext_id, fen, moves, int(setup), rating, rd, DEFAULT_VOL, themes, source, game_id, owner_id, time.time()))
        return cur.lastrowid if cur.rowcount else None

    def get_puzzle(self, puzzle_id: int):
        return self._one("SELECT * FROM puzzles WHERE id = ?", (puzzle_id,))

    def puzzle_candidates(self, user_id: int | None, low: float, high: float, limit: int = 40):
        if user_id is None:
            return self._all("SELECT * FROM puzzles WHERE source != 'mistake' AND rating BETWEEN ? AND ? LIMIT ?",
                             (low, high, limit))
        return self._all(
            """SELECT * FROM puzzles WHERE source != 'mistake' AND rating BETWEEN ? AND ?
               AND id NOT IN (SELECT puzzle_id FROM puzzle_attempts WHERE user_id = ?) LIMIT ?""",
            (low, high, user_id, limit))

    def mistake_puzzles(self, user_id: int, unsolved_only: bool = True, limit: int = 100):
        sql = "SELECT * FROM puzzles WHERE source = 'mistake' AND owner_id = ?"
        if unsolved_only:
            sql += " AND id NOT IN (SELECT puzzle_id FROM puzzle_attempts WHERE user_id = ? AND win = 1)"
            return self._all(sql + " ORDER BY id DESC LIMIT ?", (user_id, user_id, limit))
        return self._all(sql + " ORDER BY id DESC LIMIT ?", (user_id, limit))

    def count_puzzles(self) -> int:
        return self._one("SELECT COUNT(*) FROM puzzles WHERE source != 'mistake'")[0]

    def get_attempt(self, user_id: int, puzzle_id: int):
        return self._one("SELECT * FROM puzzle_attempts WHERE user_id = ? AND puzzle_id = ?", (user_id, puzzle_id))

    def record_attempt(self, user_id: int, puzzle_id: int, win: bool) -> None:
        self.conn.execute(
            """INSERT INTO puzzle_attempts (user_id, puzzle_id, win, ts) VALUES (?,?,?,?)
               ON CONFLICT(user_id, puzzle_id) DO UPDATE SET win = MAX(win, excluded.win), ts = excluded.ts""",
            (user_id, puzzle_id, int(win), time.time()))

    def update_puzzle_rating(self, puzzle_id: int, glicko: Glicko) -> None:
        self.conn.execute("UPDATE puzzles SET rating = ?, rd = ?, vol = ?, plays = plays + 1 WHERE id = ?",
                          (glicko.rating, glicko.rd, glicko.vol, puzzle_id))

    # -- what administrators see: events, addresses, messages, notes, audit -------------------

    def add_event(self, kind: str, user_id: int | None = None, username: str | None = None, ip: str | None = None,
                  ua: str | None = None, data: dict | None = None, device: str | None = None) -> int:
        return self.conn.execute(
            "INSERT INTO events (ts, user_id, username, kind, ip, ua, data, device) VALUES (?,?,?,?,?,?,?,?)",
            (time.time(), user_id, username, kind, ip, (ua or "")[:300] or None,
             json.dumps(data, ensure_ascii=False, separators=(",", ":")) if data else None, device)).lastrowid

    def events(self, user_id: int | None = None, kinds=None, ip: str | None = None, before: int | None = None,
               since: float | None = None, limit: int = 100, before_ts: float | None = None):
        sql, args = "SELECT * FROM events WHERE 1=1", []
        if user_id is not None:
            sql += " AND user_id = ?"
            args.append(user_id)
        if kinds:
            sql += f" AND kind IN ({', '.join('?' for _ in kinds)})"
            args += list(kinds)
        if ip:
            sql += " AND ip = ?"
            args.append(ip)
        if before:
            sql += " AND id < ?"
            args.append(before)
        if since:
            sql += " AND ts > ?"
            args.append(since)
        if before_ts:
            sql += " AND ts < ?"
            args.append(before_ts)
        return self._all(sql + " ORDER BY id DESC LIMIT ?", args + [limit])

    def user_addresses(self, user_id: int):
        """Every address the account was seen from: first and last time and how often."""
        return self._all(
            """SELECT ip, COUNT(*) AS n, MIN(ts) AS first, MAX(ts) AS last FROM events
               WHERE user_id = ? AND ip IS NOT NULL AND kind != 'login_failed' GROUP BY ip ORDER BY last DESC""",
            (user_id,))

    def accounts_on_addresses(self, user_id: int, ips: list[str]):
        """Other accounts seen from any of these addresses."""
        if not ips:
            return []
        marks = ", ".join("?" for _ in ips)
        return self._all(
            f"""SELECT u.id, u.username, u.disabled, u.last_seen, GROUP_CONCAT(DISTINCT e.ip) AS ips, COUNT(*) AS n
                FROM events e JOIN users u ON u.id = e.user_id
                WHERE e.ip IN ({marks}) AND e.user_id != ? AND e.kind != 'login_failed' AND u.is_bot = 0
                GROUP BY u.id ORDER BY MAX(e.ts) DESC LIMIT 50""", list(ips) + [user_id])

    def accounts_on_address(self, ip: str):
        return self._all(
            """SELECT u.id, u.username, u.disabled, u.last_seen, COUNT(*) AS n, MIN(e.ts) AS first, MAX(e.ts) AS last
               FROM events e JOIN users u ON u.id = e.user_id WHERE e.ip = ? AND u.is_bot = 0
               GROUP BY u.id ORDER BY last DESC LIMIT 100""", (ip,))

    def user_devices(self, user_id: int):
        """Every device (browser) the account was used on: first and last time and how often."""
        return self._all(
            """SELECT device, COUNT(*) AS n, MIN(ts) AS first, MAX(ts) AS last FROM events
               WHERE user_id = ? AND device IS NOT NULL AND kind != 'login_failed'
               GROUP BY device ORDER BY last DESC LIMIT 50""", (user_id,))

    def accounts_on_devices(self, user_id: int, devices: list[str]):
        """Other accounts used on any of these devices: on one browser, so most likely the same person
        (or a family sharing a computer)."""
        if not devices:
            return []
        marks = ", ".join("?" for _ in devices)
        return self._all(
            f"""SELECT u.id, u.username, u.disabled, u.last_seen, GROUP_CONCAT(DISTINCT e.device) AS devices,
                       COUNT(*) AS n
                FROM events e JOIN users u ON u.id = e.user_id
                WHERE e.device IN ({marks}) AND e.user_id != ? AND e.kind != 'login_failed' AND u.is_bot = 0
                GROUP BY u.id ORDER BY MAX(e.ts) DESC LIMIT 50""", list(devices) + [user_id])

    def share_device(self, a: int, b: int, since: float = 0.0) -> bool:
        """Have two accounts been used on the same device (since a time)?"""
        return self._one(
            """SELECT 1 FROM events x JOIN events y ON y.device = x.device
               WHERE x.user_id = ? AND y.user_id = ? AND x.device IS NOT NULL AND x.ts > ? AND y.ts > ?
                 AND x.kind != 'login_failed' AND y.kind != 'login_failed' LIMIT 1""",
            (a, b, since, since)) is not None

    # -- avatars -----------------------------------------------------------------

    def set_avatar(self, user_id: int, png: bytes | None) -> None:
        now = time.time()
        with self.transaction():
            if png is None:
                self.conn.execute("DELETE FROM avatars WHERE user_id = ?", (user_id,))
                self.conn.execute("UPDATE users SET avatar_at = NULL WHERE id = ?", (user_id,))
            else:
                self.conn.execute("INSERT INTO avatars (user_id, png, updated_at) VALUES (?,?,?) "
                                  "ON CONFLICT(user_id) DO UPDATE SET png = excluded.png, "
                                  "updated_at = excluded.updated_at", (user_id, png, now))
                self.conn.execute("UPDATE users SET avatar_at = ? WHERE id = ?", (now, user_id))

    def get_avatar(self, user_id: int):
        return self._one("SELECT png, updated_at FROM avatars WHERE user_id = ?", (user_id,))

    # -- fair play ---------------------------------------------------------------

    def add_flag(self, user_id: int, kind: str, game_id: str | None = None, data: dict | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO fair_play_flags (ts, user_id, game_id, kind, data) VALUES (?,?,?,?,?)",
            (time.time(), user_id, game_id, kind, json.dumps(data, ensure_ascii=False) if data else None))
        return cur.lastrowid

    def flags(self, user_id: int | None = None, kind: str | None = None, since: float = 0.0, limit: int = 100):
        sql = """SELECT f.*, u.username FROM fair_play_flags f LEFT JOIN users u ON u.id = f.user_id
                 WHERE f.ts > ?"""
        args: list = [since]
        if user_id is not None:
            sql += " AND f.user_id = ?"
            args.append(user_id)
        if kind is not None:
            sql += " AND f.kind = ?"
            args.append(kind)
        return self._all(sql + " ORDER BY f.id DESC LIMIT ?", args + [limit])

    def game_flagged(self, game_id: str, user_id: int, kind: str) -> bool:
        return self._one("SELECT 1 FROM fair_play_flags WHERE game_id = ? AND user_id = ? AND kind = ?",
                         (game_id, user_id, kind)) is not None

    def add_matchmaking_ban(self, user_id: int, until: float, reason: str, by_admin: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO matchmaking_bans (user_id, created_at, until, reason, by_admin) VALUES (?,?,?,?,?)",
            (user_id, time.time(), until, reason, by_admin))
        return cur.lastrowid

    def active_matchmaking_ban(self, user_id: int, now: float | None = None):
        return self._one(
            """SELECT * FROM matchmaking_bans WHERE user_id = ? AND lifted_at IS NULL AND until > ?
               ORDER BY until DESC LIMIT 1""", (user_id, time.time() if now is None else now))

    def matchmaking_bans(self, user_id: int | None = None, active: bool = False, limit: int = 100):
        sql = """SELECT b.*, u.username FROM matchmaking_bans b LEFT JOIN users u ON u.id = b.user_id WHERE 1"""
        args: list = []
        if user_id is not None:
            sql += " AND b.user_id = ?"
            args.append(user_id)
        if active:
            sql += " AND b.lifted_at IS NULL AND b.until > ?"
            args.append(time.time())
        return self._all(sql + " ORDER BY b.id DESC LIMIT ?", args + [limit])

    def lift_matchmaking_bans(self, user_id: int, by: str) -> int:
        cur = self.conn.execute(
            "UPDATE matchmaking_bans SET lifted_at = ?, lifted_by = ? WHERE user_id = ? AND lifted_at IS NULL "
            "AND until > ?", (time.time(), by, user_id, time.time()))
        return cur.rowcount

    def undo_rating(self, user_id: int, perf: str, diff: int, outcome: str, profile: str = "") -> None:
        """Take one game's effect back from a rating: its points and its line in the win/loss/draw count."""
        col = {"win": "wins", "loss": "losses", "draw": "draws"}[outcome]
        self.conn.execute(
            f"""UPDATE ratings SET rating = rating - ?, games = MAX(games - 1, 0), {col} = MAX({col} - 1, 0)
                WHERE user_id = ? AND perf = ? AND profile = ?""", (diff, user_id, perf, profile or ""))

    def user_sessions(self, user_id: int):
        return self._all("SELECT id, kind, name, created_at, expires_at, last_used, ip, ua, last_ip, last_ua, device "
                         "FROM tokens WHERE user_id = ? ORDER BY COALESCE(last_used, created_at) DESC", (user_id,))

    def user_stats(self, user_id: int) -> dict:
        row = self._one(
            """SELECT
                 (SELECT COUNT(*) FROM games WHERE (white_id = ?1 OR black_id = ?1) AND source = 'live') AS games,
                 (SELECT COUNT(*) FROM games WHERE (white_id = ?1 OR black_id = ?1) AND source = 'live'
                    AND status = 'started') AS live,
                 (SELECT COUNT(*) FROM games WHERE owner_id = ?1 AND source != 'live') AS imported,
                 (SELECT COUNT(*) FROM chat WHERE user_id = ?1 AND room NOT LIKE 'dm:%') AS public_messages,
                 (SELECT COUNT(*) FROM chat WHERE user_id = ?1 AND room LIKE 'dm:%') AS private_messages,
                 (SELECT COUNT(*) FROM puzzle_attempts WHERE user_id = ?1) AS puzzles,
                 (SELECT COUNT(*) FROM events WHERE user_id = ?1 AND kind = 'login') AS logins,
                 (SELECT COUNT(*) FROM events WHERE user_id = ?1 AND kind = 'login_failed') AS failed_logins""",
            (user_id,))
        return dict(row)

    def admin_user_list(self, q: str = "", flt: str = "all", sort: str = "seen", bots: bool = False,
                        limit: int = 50, offset: int = 0, online_ids=()):
        where, args = ["1=1"], []
        where.append("u.is_bot = ?")
        args.append(int(bots))
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where.append("(u.username LIKE ? ESCAPE '\\' OR u.last_ip LIKE ? ESCAPE '\\' OR u.id IN "
                         "(SELECT user_id FROM events WHERE ip LIKE ? ESCAPE '\\'))")
            args += [like, like, like]
        if flt == "banned":
            where.append("u.disabled = 1")
        elif flt == "admins":
            where.append("u.is_admin = 1")
        elif flt == "new":
            where.append("u.created_at > ?")
            args.append(time.time() - 86400)
        elif flt == "online":
            ids = list(online_ids)
            where.append(f"u.id IN ({', '.join('?' for _ in ids) or 'NULL'})")
            args += ids
        order = {"seen": "COALESCE(u.last_seen, 0) DESC", "created": "u.created_at DESC",
                 "games": "games DESC", "messages": "messages DESC", "ips": "ips DESC"}.get(sort, "u.id DESC")
        total = self._one(f"SELECT COUNT(*) FROM users u WHERE {' AND '.join(where)}", args)[0]
        rows = self._all(
            f"""SELECT u.*,
                  (SELECT COUNT(*) FROM games g WHERE (g.white_id = u.id OR g.black_id = u.id) AND g.source = 'live')
                    AS games,
                  (SELECT COUNT(*) FROM chat c WHERE c.user_id = u.id) AS messages,
                  (SELECT COUNT(DISTINCT e.ip) FROM events e WHERE e.user_id = u.id AND e.ip IS NOT NULL
                    AND e.kind != 'login_failed') AS ips
                FROM users u WHERE {' AND '.join(where)} ORDER BY {order}, u.id DESC LIMIT ? OFFSET ?""",
            args + [limit, offset])
        return total, rows

    def user_chat(self, user_id: int, private: bool | None = None, before: int | None = None, limit: int = 100):
        sql, args = "SELECT * FROM chat WHERE user_id = ?", [user_id]
        if private is True:
            sql += " AND room LIKE 'dm:%'"
        elif private is False:
            sql += " AND room NOT LIKE 'dm:%'"
        if before:
            sql += " AND id < ?"
            args.append(before)
        return self._all(sql + " ORDER BY id DESC LIMIT ?", args + [limit])

    def user_threads(self, user_id: int):
        """Private conversations of a user: room, message count, first and last message."""
        return self._all(
            """SELECT room, COUNT(*) AS n, MIN(ts) AS first, MAX(ts) AS last FROM chat
               WHERE room LIKE 'dm:%' AND (room LIKE ? OR room LIKE ?) GROUP BY room ORDER BY last DESC""",
            (f"dm:{user_id}:%", f"dm:%:{user_id}"))

    def chat_search(self, q: str = "", scope: str = "public", user_id: int | None = None, room: str | None = None,
                    before: int | None = None, limit: int = 100, before_ts: float | None = None,
                    since_ts: float | None = None):
        where, args = ["1=1"], []
        if scope == "public":
            where.append("room NOT LIKE 'dm:%'")
        elif scope == "private":
            where.append("room LIKE 'dm:%'")
        if q:
            where.append("text LIKE ? ESCAPE '\\'")
            args.append("%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        if user_id is not None:
            where.append("user_id = ?")
            args.append(user_id)
        if room:
            where.append("room = ?")
            args.append(room)
        if before:
            where.append("id < ?")
            args.append(before)
        if before_ts:
            where.append("ts < ?")
            args.append(before_ts)
        if since_ts:
            where.append("ts > ?")
            args.append(since_ts)
        return self._all(f"SELECT * FROM chat WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?", args + [limit])

    def games_between(self, since: float | None, before: float | None, limit: int = 40):
        """Live games whose start or end falls in the interval (newest first)."""
        when = "COALESCE(ended_at, created_at)"
        sql, args = f"SELECT * FROM games WHERE source = 'live' AND status != 'aborted'", []
        if since:
            sql += f" AND {when} > ?"
            args.append(since)
        if before:
            sql += f" AND {when} < ?"
            args.append(before)
        return self._all(sql + f" ORDER BY {when} DESC LIMIT ?", args + [limit])

    def games_of(self, user_id: int, limit: int = 60):
        return self._all("SELECT * FROM games WHERE white_id = ?1 OR black_id = ?1 OR owner_id = ?1 "
                         "ORDER BY created_at DESC LIMIT ?2", (user_id, limit))

    def count_users(self) -> dict:
        row = self._one(
            """SELECT COUNT(*) AS total, SUM(disabled) AS banned, SUM(created_at > ?1) AS new_day,
                      SUM(created_at > ?2) AS new_week, SUM(COALESCE(last_seen, 0) > ?1) AS active_day,
                      SUM(is_admin) AS admins FROM users WHERE is_bot = 0""",
            (time.time() - 86400, time.time() - 7 * 86400))
        return {k: row[k] or 0 for k in row.keys()}

    def add_note(self, user_id: int, admin_id: int, admin_name: str, text: str) -> int:
        return self.conn.execute("INSERT INTO notes (user_id, admin_id, admin_name, text, ts) VALUES (?,?,?,?,?)",
                                 (user_id, admin_id, admin_name, text, time.time())).lastrowid

    def notes(self, user_id: int):
        return self._all("SELECT * FROM notes WHERE user_id = ? ORDER BY id DESC", (user_id,))

    def delete_note(self, user_id: int, note_id: int) -> bool:
        return self.conn.execute("DELETE FROM notes WHERE id = ? AND user_id = ?", (note_id, user_id)).rowcount > 0

    def add_audit(self, admin_id: int, admin_name: str, action: str, target: str | None = None,
                  data: dict | None = None) -> int:
        return self.conn.execute(
            "INSERT INTO audit (ts, admin_id, admin_name, action, target, data) VALUES (?,?,?,?,?,?)",
            (time.time(), admin_id, admin_name, action, target,
             json.dumps(data, ensure_ascii=False, separators=(",", ":")) if data else None)).lastrowid

    def audit(self, target: str | None = None, before: int | None = None, limit: int = 100):
        sql, args = "SELECT * FROM audit WHERE 1=1", []
        if target:
            sql += " AND target = ?"
            args.append(target)
        if before:
            sql += " AND id < ?"
            args.append(before)
        return self._all(sql + " ORDER BY id DESC LIMIT ?", args + [limit])

    # -- announcements ---------------------------------------------------------------------

    def add_announcement(self, admin_name: str, texts: dict, level: str, expires_at: float | None) -> int:
        return self.conn.execute(
            "INSERT INTO announcements (created_at, admin_name, texts, level, expires_at) VALUES (?,?,?,?,?)",
            (time.time(), admin_name, json.dumps(texts, ensure_ascii=False), level, expires_at)).lastrowid

    def announcements(self, live_only: bool = False, limit: int = 50):
        if live_only:
            return self._all("SELECT * FROM announcements WHERE active = 1 AND (expires_at IS NULL OR expires_at > ?) "
                             "ORDER BY id DESC LIMIT ?", (time.time(), limit))
        return self._all("SELECT * FROM announcements ORDER BY id DESC LIMIT ?", (limit,))

    def announcements_for(self, user_id: int, joined_at: float):
        """Announcements this person has not seen yet: live ones published after the account existed."""
        return self._all(
            """SELECT * FROM announcements a WHERE a.active = 1 AND (a.expires_at IS NULL OR a.expires_at > ?1)
               AND a.created_at > ?2 AND NOT EXISTS
                 (SELECT 1 FROM announcement_seen s WHERE s.announcement_id = a.id AND s.user_id = ?3)
               ORDER BY a.id LIMIT 5""", (time.time(), joined_at, user_id))

    def mark_announcement_seen(self, announcement_id: int, user_id: int) -> None:
        self.conn.execute("INSERT OR IGNORE INTO announcement_seen (announcement_id, user_id, ts) VALUES (?,?,?)",
                          (announcement_id, user_id, time.time()))

    def announcement_reach(self, announcement_id: int, created_at: float) -> tuple[int, int]:
        """(people who have seen it, people it is meant for)."""
        seen = self._one("SELECT COUNT(*) FROM announcement_seen WHERE announcement_id = ?", (announcement_id,))[0]
        meant = self._one("SELECT COUNT(*) FROM users WHERE is_bot = 0 AND created_at < ?", (created_at,))[0]
        return seen, meant

    def get_announcement(self, announcement_id: int):
        return self._one("SELECT * FROM announcements WHERE id = ?", (announcement_id,))

    def set_announcement_active(self, announcement_id: int, active: bool) -> bool:
        return self.conn.execute("UPDATE announcements SET active = ? WHERE id = ?",
                                 (int(active), announcement_id)).rowcount > 0

    def delete_announcement(self, announcement_id: int) -> bool:
        self.conn.execute("DELETE FROM announcement_seen WHERE announcement_id = ?", (announcement_id,))
        return self.conn.execute("DELETE FROM announcements WHERE id = ?", (announcement_id,)).rowcount > 0

    # -- challenge links -----------------------------------------------------------

    def add_invite(self, token: str, user_id: int, created_at: float, expires_at: float, base: int | None,
                   inc: int | None, rated: bool, color: str, days: int | None = None) -> None:
        self.conn.execute("INSERT INTO invites (token, user_id, created_at, expires_at, base, inc, days, rated, color) "
                          "VALUES (?,?,?,?,?,?,?,?,?)",
                          (token, user_id, created_at, expires_at, base, inc, days or None, int(rated), color))

    def get_invite(self, token: str):
        return self._one("SELECT * FROM invites WHERE token = ?", (token,))

    def user_invites(self, user_id: int):
        return self._all("SELECT * FROM invites WHERE user_id = ? AND status = 'open' ORDER BY created_at DESC",
                         (user_id,))

    def claim_invite(self, token: str, user_id: int, now: float) -> bool:
        """Mark an open, unexpired link used; False if someone else got there first."""
        cur = self.conn.execute("UPDATE invites SET status = 'used', used_by = ?, used_at = ? "
                                "WHERE token = ? AND status = 'open' AND expires_at > ?", (user_id, now, token, now))
        return cur.rowcount == 1

    def reopen_invite(self, token: str) -> None:
        self.conn.execute("UPDATE invites SET status = 'open', used_by = NULL, used_at = NULL WHERE token = ?",
                          (token,))

    def set_invite_game(self, token: str, game_id: str) -> None:
        self.conn.execute("UPDATE invites SET game_id = ? WHERE token = ?", (game_id, token))

    def close_invite(self, token: str, status: str) -> None:
        self.conn.execute("UPDATE invites SET status = ? WHERE token = ? AND status = 'open'", (status, token))

    def prune_invites(self, before: float) -> None:
        """Forget links that ran out before `before`, used or not."""
        self.conn.execute("DELETE FROM invites WHERE expires_at < ?", (before,))


class _Transaction:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self):
        self.conn.execute("BEGIN")
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        self.conn.execute("ROLLBACK" if exc_type else "COMMIT")
        return False


def _split_sql(script: str) -> list[str]:
    return [stmt.strip() for stmt in script.split(";") if stmt.strip()]
