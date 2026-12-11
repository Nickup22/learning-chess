"""Fair play: a simple, forgiving anti-cheat.

Two signals, both cheap enough for a Raspberry Pi:

* **Same device.** A rated game between two accounts that were used in the same browser (the signed device
  cookie, see identity.py) is most likely one person farming rating. Its rating effect is taken back at
  once. Families that share a computer only lose the rating of those games; a ban comes when one account
  keeps gaining rating this way (SAME_DEVICE_LIMIT games in SAME_DEVICE_WINDOW).
* **Engine-like play.** When a rated game between people is reviewed by the engine (on request, or by the
  server itself while the review queue is idle), each side that did not lose is checked: the average
  accuracy of its own moves, leaving out book moves, forced moves and moves in positions that were
  already decided. ENGINE_ACCURACY or more over at least ENGINE_MIN_MOVES moves is a flag. One flag
  alone does nothing: a strong player can have one great game. ENGINE_LIMIT flags in ENGINE_WINDOW
  take back the rating of the flagged games and close matchmaking for a while.

Nothing here is permanent. A matchmaking ban lasts BAN_FIRST, or BAN_REPEAT when the account already had
one in the last REPEAT_WINDOW, and an admin can lift it at any time. While it lasts the account can still
play bots, casual games with friends, puzzles and analysis; it cannot search the lobby, accept lobby
seeks, send or accept rated challenges or join tournaments.
"""

from __future__ import annotations

import json
import logging
import time
from collections import deque

from ..core.board import BLACK, WHITE
from .analysis import eval_cp
from .game import GameError, row_extra

log = logging.getLogger("chesslab.fairplay")

DAY = 86400.0

SAME_DEVICE_LOOKBACK = 30 * DAY   # devices seen on both accounts within this time count as shared
SAME_DEVICE_LIMIT = 3             # voided same-device games that bring a ban to the account that gained
SAME_DEVICE_WINDOW = 7 * DAY

ENGINE_MIN_MOVES = 20             # own moves that count (not book, not forced, position not yet decided)
ENGINE_ACCURACY = 97.0            # average accuracy of those moves
ENGINE_DECIDED_CP = 400           # a position this far ahead for either side no longer counts
ENGINE_LIMIT = 2                  # flags that bring a rollback and a ban
ENGINE_WINDOW = 30 * DAY

AUTO_REVIEW_MIN_PLIES = 40        # shorter games say too little to be worth the engine time
AUTO_REVIEW_QUEUE = 50

BAN_FIRST = 1 * DAY
BAN_REPEAT = 7 * DAY
REPEAT_WINDOW = 90 * DAY
BAN_MAX = 30 * DAY                # the longest ban an admin can set by hand

BANNED_MESSAGE = "поиск соперника временно закрыт для вашего аккаунта"
SKIPPED_CLASSES = ("book", "forced")


def engine_signal(data: dict, color: int, first_turn: int = WHITE) -> dict:
    """Accuracy of one side's own moves in a reviewed game, leaving out what says nothing about the player."""
    moves = data.get("moves") or []
    evals = data.get("evals") or []
    accuracies = []
    for i, info in enumerate(moves):
        mover = first_turn if i % 2 == 0 else (BLACK if first_turn == WHITE else WHITE)
        if mover != color or not isinstance(info, dict):
            continue
        if info.get("class") in SKIPPED_CLASSES or info.get("accuracy") is None:
            continue
        if i < len(evals) and isinstance(evals[i], dict) and abs(eval_cp(evals[i])) >= ENGINE_DECIDED_CP:
            continue
        accuracies.append(float(info["accuracy"]))
    n = len(accuracies)
    return {"moves": n, "accuracy": round(sum(accuracies) / n, 1) if n else None}


def looks_like_engine(signal: dict) -> bool:
    return signal["moves"] >= ENGINE_MIN_MOVES and signal["accuracy"] is not None \
        and signal["accuracy"] >= ENGINE_ACCURACY


def _outcome(result: str, color: int) -> str:
    if result == "1/2-1/2":
        return "draw"
    white_won = result == "1-0"
    return "win" if white_won == (color == WHITE) else "loss"


class FairPlay:
    def __init__(self, server):
        self.s = server
        self.db = server.db
        self.review_queue: deque[str] = deque(maxlen=AUTO_REVIEW_QUEUE)

    # -- bans ------------------------------------------------------------------

    def active_ban(self, user_id: int | None):
        return self.db.active_matchmaking_ban(user_id) if user_id is not None else None

    def ban_json(self, row) -> dict | None:
        if row is None:
            return None
        return {"id": row["id"], "until": int(row["until"] * 1000), "createdAt": int(row["created_at"] * 1000),
                "reason": row["reason"], "byAdmin": row["by_admin"],
                "liftedAt": int(row["lifted_at"] * 1000) if row["lifted_at"] else None, "liftedBy": row["lifted_by"]}

    def check(self, user) -> None:
        """Raise when the account may not use matchmaking now. Bots are never checked."""
        if user is None or user["is_bot"]:
            return
        if self.active_ban(user["id"]) is not None:
            raise GameError("matchmaking_banned", BANNED_MESSAGE)

    def ban_length(self, user_id: int, now: float) -> float:
        earlier = [b for b in self.db.matchmaking_bans(user_id) if b["created_at"] > now - REPEAT_WINDOW]
        return BAN_REPEAT if earlier else BAN_FIRST

    async def ban(self, user_id: int, reason: str, seconds: float | None = None, by_admin: str | None = None):
        now = time.time()
        current = self.active_ban(user_id)
        if current is not None and by_admin is None:
            return current     # already banned; automatic signals do not stack
        length = seconds if seconds is not None else self.ban_length(user_id, now)
        self.db.add_matchmaking_ban(user_id, now + length, reason, by_admin)
        row = self.active_ban(user_id)
        user = self.db.get_user(user_id)
        if self.s.seeks.remove_user(user_id):
            self.s._lobby_dirty = True
        for ch in [c for c in self.s.challenges.values() if c.rated and user_id in (c.challenger_id, c.dest_id)]:
            self.s.challenges.pop(ch.id, None)
            for uid in (ch.challenger_id, ch.dest_id):
                await self.s.hub.to_user(uid, {"t": "challengeCanceled", "id": ch.id, "reason": "canceled"})
        self.s.watch.record("matchmaking_ban", user_id=user_id, username=user["username"] if user else None,
                            data={"until": int(row["until"] * 1000), "reason": reason, "by": by_admin})
        await self.s.hub.to_user(user_id, {"t": "matchmakingBan", "ban": self.ban_json(row)})
        log.info("matchmaking ban for user %s until %s: %s", user_id, time.ctime(row["until"]), reason)
        return row

    async def lift(self, user_id: int, by: str) -> int:
        n = self.db.lift_matchmaking_bans(user_id, by)
        if n:
            await self.s.hub.to_user(user_id, {"t": "matchmakingBan", "ban": None})
        return n

    # -- rollback --------------------------------------------------------------

    async def void_game(self, game_id: str, reason: str) -> bool:
        """Take a finished rated game's rating effect back from both players. Done once per game."""
        row = self.db.get_game(game_id)
        if row is None or not row["rated"] or row["white_diff"] is None:
            return False
        extra = row_extra(row)
        if extra.get("voided"):
            return False
        diffs = {"white": row["white_diff"], "black": row["black_diff"]}
        with self.db.transaction():
            for color, key in ((WHITE, "white"), (BLACK, "black")):
                uid = row[f"{key}_id"]
                if uid is None or diffs[key] is None:
                    continue
                self.db.undo_rating(uid, row["perf"], diffs[key], _outcome(row["result"], color))
            extra["voided"] = {"reason": reason, "ts": int(time.time() * 1000), "diffs": diffs}
            self.db.update_game(game_id, rated=0, white_diff=None, black_diff=None,
                                extra=json.dumps(extra, ensure_ascii=False))
        for key in ("white", "black"):
            uid = row[f"{key}_id"]
            if uid is not None:
                await self.s.hub.to_user(uid, {"t": "gameVoided", "game": game_id, "reason": reason})
        log.info("rating of game %s taken back: %s", game_id, reason)
        return True

    # -- signals ---------------------------------------------------------------

    def _people_game(self, row) -> bool:
        if row is None or row["source"] != "live" or row["white_id"] is None or row["black_id"] is None:
            return False
        white, black = self.db.get_user(row["white_id"]), self.db.get_user(row["black_id"])
        return white is not None and black is not None and not white["is_bot"] and not black["is_bot"]

    async def on_game_end(self, game_id: str) -> None:
        """Called once a game is stored. Rated games between people get the same-device check at once and
        a place in the review queue."""
        row = self.db.get_game(game_id)
        if not self._people_game(row) or not row["rated"] or row["white_diff"] is None:
            return
        since = time.time() - SAME_DEVICE_LOOKBACK
        if self.db.share_device(row["white_id"], row["black_id"], since):
            await self._same_device(row)
            return
        if len((row["moves"] or "").split()) >= AUTO_REVIEW_MIN_PLIES and game_id not in self.review_queue:
            self.review_queue.append(game_id)

    async def _same_device(self, row) -> None:
        diffs = {row["white_id"]: row["white_diff"], row["black_id"]: row["black_diff"]}
        for uid in diffs:
            other = row["black_id"] if uid == row["white_id"] else row["white_id"]
            self.db.add_flag(uid, "same_device", row["id"], {"with": other, "diff": diffs[uid]})
        await self.void_game(row["id"], "same_device")
        gainer = max(diffs, key=lambda uid: diffs[uid] or 0)
        if (diffs[gainer] or 0) <= 0:
            return
        recent = [f for f in self.db.flags(gainer, "same_device", time.time() - SAME_DEVICE_WINDOW)
                  if (json.loads(f["data"] or "{}").get("diff") or 0) > 0]
        if len(recent) >= SAME_DEVICE_LIMIT:
            await self.ban(gainer, "same_device")

    async def on_analysis(self, game_id: str, data: dict) -> None:
        """Called when a review finishes, whoever asked for it."""
        row = self.db.get_game(game_id)
        if not self._people_game(row) or not row["rated"]:
            return
        for color, key in ((WHITE, "white"), (BLACK, "black")):
            uid = row[f"{key}_id"]
            if _outcome(row["result"], color) == "loss" or self.db.game_flagged(game_id, uid, "engine"):
                continue
            signal = engine_signal(data, color)
            if not looks_like_engine(signal):
                continue
            self.db.add_flag(uid, "engine", game_id, signal)
            await self._engine_verdict(uid)

    async def _engine_verdict(self, user_id: int) -> None:
        flags = self.db.flags(user_id, "engine", time.time() - ENGINE_WINDOW)
        if len(flags) < ENGINE_LIMIT:
            return
        for f in flags:
            if f["game_id"]:
                await self.void_game(f["game_id"], "engine")
        await self.ban(user_id, "engine")

    def pump_reviews(self) -> None:
        """Start one queued review when nobody else is waiting for the engine."""
        analysis = self.s.analysis
        if analysis.running:
            return
        while self.review_queue:
            game_id = self.review_queue.popleft()
            row = self.db.get_game(game_id)
            if row is None or not row["rated"] or self.db.get_analysis(game_id) is not None:
                continue
            analysis.start(game_id, row["initial_fen"], (row["moves"] or "").split(), self.s._analysis_progress,
                           self.s._analysis_done)
            return

    # -- admin -----------------------------------------------------------------

    def flag_json(self, f) -> dict:
        return {"id": f["id"], "ts": int(f["ts"] * 1000), "user": f["username"], "game": f["game_id"],
                "kind": f["kind"], "data": json.loads(f["data"]) if f["data"] else None}

    def dossier(self, user_id: int) -> dict:
        return {"ban": self.ban_json(self.active_ban(user_id)),
                "bans": [self.ban_json(b) for b in self.db.matchmaking_bans(user_id, limit=20)],
                "flags": [self.flag_json(f) for f in self.db.flags(user_id, limit=50)]}
