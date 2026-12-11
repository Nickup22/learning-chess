"""Seeks (matchmaking pool) and direct challenges."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field

from .auth import new_id
from .game import TimeControl

MAX_SEEKS_PER_USER = 3
CHALLENGE_TTL = 600.0  # seconds
CORRESPONDENCE_CHALLENGE_TTL = 3 * 86400.0  # a friend may only look in once a day (kept in memory only)


@dataclass
class Seek:
    user_id: int
    username: str
    rating: int
    provisional: bool
    tc: TimeControl | None
    rated: bool
    color: str = "random"                      # random | white | black
    rating_range: tuple[int, int] | None = None  # absolute bounds for the opponent's rating
    profile: dict | None = None                # bot seeks: the profile the bot plays as
    id: str = field(default_factory=lambda: new_id(6))
    created: float = field(default_factory=time.monotonic)

    @property
    def perf(self) -> str:
        return self.tc.perf if self.tc else "correspondence"

    def window(self, now: float) -> float:
        """How far from our rating we accept opponents; widens while waiting."""
        return min(800.0, 200.0 + 30.0 * (now - self.created))

    def accepts(self, other: "Seek", now: float) -> bool:
        if self.rating_range is not None:
            lo, hi = self.rating_range
            if not lo <= other.rating <= hi:
                return False
        return abs(self.rating - other.rating) <= self.window(now)

    def compatible(self, other: "Seek", now: float) -> bool:
        if self.user_id == other.user_id or self.tc != other.tc or self.rated != other.rated:
            return False
        if self.color != "random" and self.color == other.color:
            return False
        return self.accepts(other, now) and other.accepts(self, now)

    def to_json(self) -> dict:
        return {"id": self.id, "user": {"id": self.user_id, "name": self.username, "rating": self.rating,
                                        "provisional": self.provisional, "profile": self.profile},
                "tc": self.tc.to_json() if self.tc else None, "rated": self.rated, "color": self.color,
                "perf": self.perf}


def assign_colors(a_pref: str, b_pref: str) -> bool:
    """True if the first party gets white."""
    if a_pref == "white" or b_pref == "black":
        return True
    if a_pref == "black" or b_pref == "white":
        return False
    return random.random() < 0.5


class SeekPool:
    def __init__(self):
        self.seeks: dict[str, Seek] = {}

    def add(self, seek: Seek) -> Seek:
        mine = [s for s in self.seeks.values() if s.user_id == seek.user_id]
        for s in mine:
            if s.tc == seek.tc and s.rated == seek.rated and s.profile == seek.profile:
                return s  # already seeking this exact game
        if len(mine) >= MAX_SEEKS_PER_USER:
            oldest = min(mine, key=lambda s: s.created)
            self.seeks.pop(oldest.id, None)
        self.seeks[seek.id] = seek
        return seek

    def get(self, seek_id: str) -> Seek | None:
        return self.seeks.get(seek_id)

    def remove(self, seek_id: str) -> Seek | None:
        return self.seeks.pop(seek_id, None)

    def remove_user(self, user_id: int) -> bool:
        ids = [sid for sid, s in self.seeks.items() if s.user_id == user_id]
        for sid in ids:
            del self.seeks[sid]
        return bool(ids)

    def find_pairs(self, now: float | None = None) -> list[tuple[Seek, Seek]]:
        """Greedy pairing: oldest seeks first, each with the closest-rated compatible opponent."""
        now = now if now is not None else time.monotonic()
        pairs = []
        used: set[int] = set()
        for seek in sorted(self.seeks.values(), key=lambda s: s.created):
            if seek.user_id in used:
                continue
            best = None
            for other in self.seeks.values():
                if other.user_id in used or not seek.compatible(other, now):
                    continue
                if best is None or abs(other.rating - seek.rating) < abs(best.rating - seek.rating):
                    best = other
            if best is not None:
                used.add(seek.user_id)
                used.add(best.user_id)
                pairs.append((seek, best))
        for a, b in pairs:
            self.remove_user(a.user_id)
            self.remove_user(b.user_id)
        return pairs

    def to_json(self) -> list[dict]:
        return [s.to_json() for s in sorted(self.seeks.values(), key=lambda s: (s.tc.sort_key if s.tc else 1e12, s.created))]


@dataclass
class Challenge:
    challenger_id: int
    challenger_name: str
    challenger_rating: int | None
    dest_id: int
    dest_name: str
    tc: TimeControl | None
    rated: bool
    color: str = "random"   # the challenger's color: random | white | black
    fen: str | None = None
    rematch_of: str | None = None
    dest_profile: dict | None = None        # profile the challenged bot is asked to play
    challenger_profile: dict | None = None  # profile of a challenging bot
    assists: bool = False                   # hints and takebacks (casual games against bots)
    id: str = field(default_factory=lambda: new_id(8))
    created: float = field(default_factory=time.time)

    @property
    def expired(self) -> bool:
        ttl = CORRESPONDENCE_CHALLENGE_TTL if self.tc is not None and self.tc.correspondence else CHALLENGE_TTL
        return time.time() - self.created > ttl

    def to_json(self) -> dict:
        return {"id": self.id,
                "challenger": {"id": self.challenger_id, "name": self.challenger_name,
                               "rating": self.challenger_rating, "profile": self.challenger_profile},
                "dest": {"id": self.dest_id, "name": self.dest_name, "profile": self.dest_profile},
                "tc": self.tc.to_json() if self.tc else None, "rated": self.rated, "color": self.color,
                "fen": self.fen, "rematchOf": self.rematch_of, "assists": self.assists,
                "perf": self.tc.perf if self.tc else "correspondence",
                "createdAt": int(self.created * 1000)}
