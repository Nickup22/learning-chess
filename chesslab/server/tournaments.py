"""Engine tournaments: pairings, standings and the bookkeeping between games.

Formats:
    roundrobin  everyone plays everyone, `rounds` cycles with colors swapped each cycle
    gauntlet    the first entrant plays every other one `rounds` games, alternating colors
    swiss       `rounds` rounds; each round pairs players with similar scores, no rematches

Games are not played in lockstep: a pairing starts as soon as both entrants are free
and the tournament (and the server) has room for another game, so a fast pair of
engines does not wait for a slow one. Swiss rounds are the exception: a round is
paired only when the previous one has finished.
"""

from __future__ import annotations

from dataclasses import dataclass, field

KINDS = ("roundrobin", "gauntlet", "swiss")
KIND_NAMES = {"roundrobin": "Круговой", "gauntlet": "Один против всех", "swiss": "Швейцарская система"}
MAX_ENTRANTS = 32
MAX_GAMES = 600
MAX_TOURNAMENTS_PER_USER = 2   # open or running tournaments one (non-admin) account may create


@dataclass
class Pairing:
    round: int
    index: int
    white: int            # entrant index
    black: int            # entrant index (-1 = bye for white)
    game_id: str | None = None
    result: str | None = None   # "1-0", "0-1", "1/2-1/2"
    status: str = "pending"     # pending | playing | done
    note: str = ""              # forfeit, bye

    def to_json(self) -> dict:
        return {"round": self.round, "index": self.index, "white": self.white, "black": self.black,
                "game": self.game_id, "result": self.result, "status": self.status, "note": self.note}


def roundrobin_pairings(n: int, cycles: int) -> list[Pairing]:
    """Berger tables via the circle method; colors swap every cycle."""
    players = list(range(n)) + ([-1] if n % 2 else [])
    m = len(players)
    pairings = []
    rnd = 0
    for cycle in range(cycles):
        order = players[:]
        for r in range(m - 1):
            idx = 0
            for i in range(m // 2):
                a, b = order[i], order[m - 1 - i]
                if a == -1 or b == -1:
                    continue
                # Alternate who gets white so nobody has white every round.
                white, black = (a, b) if (r + i) % 2 == 0 else (b, a)
                if cycle % 2 == 1:
                    white, black = black, white
                pairings.append(Pairing(rnd, idx, white, black))
                idx += 1
            rnd += 1
            order = [order[0]] + [order[-1]] + order[1:-1]
    return pairings


def gauntlet_pairings(n: int, games: int) -> list[Pairing]:
    pairings = []
    for g in range(games):
        for j in range(1, n):
            white, black = (0, j) if g % 2 == 0 else (j, 0)
            pairings.append(Pairing(g, j - 1, white, black))
    return pairings


@dataclass
class Standing:
    index: int
    score: float = 0.0
    games: int = 0
    wins: int = 0
    draws: int = 0
    losses: int = 0
    tiebreak: float = 0.0
    opponents: list = field(default_factory=list)   # (opponent index, my points)
    whites: int = 0

    def to_json(self) -> dict:
        return {"index": self.index, "score": self.score, "games": self.games, "wins": self.wins,
                "draws": self.draws, "losses": self.losses, "tiebreak": round(self.tiebreak, 2)}


def standings(n: int, pairings: list[Pairing], kind: str) -> list[Standing]:
    """Table sorted by score, then tiebreak (Buchholz for swiss, Sonneborn-Berger otherwise)."""
    table = [Standing(i) for i in range(n)]
    for p in pairings:
        if p.status != "done" or p.result is None:
            continue
        if p.black < 0:  # bye
            table[p.white].score += 1.0
            continue
        points = {"1-0": (1.0, 0.0), "0-1": (0.0, 1.0)}.get(p.result, (0.5, 0.5))
        for idx, opp, pts in ((p.white, p.black, points[0]), (p.black, p.white, points[1])):
            s = table[idx]
            s.score += pts
            s.games += 1
            s.wins += pts == 1.0
            s.draws += pts == 0.5
            s.losses += pts == 0.0
            s.opponents.append((opp, pts))
        table[p.white].whites += 1
    for s in table:
        if kind == "swiss":
            s.tiebreak = sum(table[o].score for o, _ in s.opponents)
        else:
            s.tiebreak = sum(table[o].score * pts for o, pts in s.opponents)
    return sorted(table, key=lambda s: (-s.score, -s.tiebreak, s.index))


def swiss_round(n: int, pairings: list[Pairing], rnd: int) -> list[Pairing]:
    """Pair the next swiss round: score groups from the top, avoiding rematches; a bye for
    the lowest player who has not had one when the number of players is odd."""
    table = standings(n, pairings, "swiss")
    met = {(p.white, p.black) for p in pairings} | {(p.black, p.white) for p in pairings}
    had_bye = {p.white for p in pairings if p.black < 0}
    whites = {s.index: s.whites for s in table}
    games = {s.index: s.games for s in table}
    order = [s.index for s in table]
    bye = None
    if len(order) % 2:
        for idx in reversed(order):
            if idx not in had_bye:
                bye = idx
                break
        if bye is None:
            bye = order[-1]
        order.remove(bye)

    budget = [20000]   # backtracking steps; tight late rounds fall back to allowing rematches

    def pair(rest: list[int]) -> list[tuple[int, int]] | None:
        if not rest:
            return []
        budget[0] -= 1
        if budget[0] < 0:
            return None
        first = rest[0]
        for j in range(1, len(rest)):
            other = rest[j]
            if (first, other) in met:
                continue
            tail = pair(rest[1:j] + rest[j + 1:])
            if tail is not None:
                return [(first, other)] + tail
        return None

    pairs = pair(order)
    if pairs is None:   # everyone has met everyone: allow rematches
        pairs = [(order[i], order[i + 1]) for i in range(0, len(order), 2)]
    result = []
    for idx, (a, b) in enumerate(pairs):
        # Give white to whoever has had it less often (relative to games played).
        a_balance = whites[a] - (games[a] - whites[a])
        b_balance = whites[b] - (games[b] - whites[b])
        white, black = (a, b) if a_balance <= b_balance else (b, a)
        result.append(Pairing(rnd, idx, white, black))
    if bye is not None:
        result.append(Pairing(rnd, len(result), bye, -1, result="1-0", status="done", note="bye"))
    return result


def initial_pairings(kind: str, n: int, rounds: int) -> list[Pairing]:
    if kind == "roundrobin":
        return roundrobin_pairings(n, rounds)
    if kind == "gauntlet":
        return gauntlet_pairings(n, rounds)
    if kind == "swiss":
        return swiss_round(n, [], 0)
    raise ValueError(f"unknown tournament kind {kind!r}")


def planned_games(kind: str, n: int, rounds: int) -> int:
    if kind == "roundrobin":
        return n * (n - 1) // 2 * rounds
    if kind == "gauntlet":
        return (n - 1) * rounds
    return n // 2 * rounds


# -- the director: tournaments on a live server ----------------------------------------------

import json  # noqa: E402
import logging  # noqa: E402
import random  # noqa: E402
import time  # noqa: E402

from ..openings import _table as _opening_table  # noqa: E402
from .auth import new_id  # noqa: E402
from .game import GameError, TimeControl, color_name  # noqa: E402

log = logging.getLogger("chesslab.tournaments")
DEFAULT_ARENA_GAMES = 2   # tournament games at once on the whole server (admin setting "arena_games")


def opening_positions() -> list[str]:
    """Named opening variations (deeper than a first move) usable as start positions."""
    return sorted(f"{key} 0 1" for key, entry in _opening_table().items() if entry and ":" in entry[1])


class Tournament:
    def __init__(self, id: str, name: str, kind: str, tc: TimeControl | None, rated: bool, rounds: int,
                 concurrency: int, openings: bool, owner_id: int | None, status: str = "open",
                 created_at: float | None = None):
        self.id = id
        self.name = name
        self.kind = kind
        self.tc = tc
        self.rated = rated
        self.rounds = rounds
        self.concurrency = concurrency
        self.openings = openings
        self.owner_id = owner_id
        self.status = status            # open | running | finished | canceled
        self.created_at = created_at or time.time()
        self.started_at: float | None = None
        self.ended_at: float | None = None
        self.entrants: list[dict] = []  # {"userId", "name", "profile": {"id","name"}|None, "hosted"}
        self.pairings: list[Pairing] = []

    @classmethod
    def from_row(cls, row) -> "Tournament":
        tc = TimeControl(row["tc_base"], row["tc_inc"]) if row["tc_base"] is not None else None
        t = cls(row["id"], row["name"], row["kind"], tc, bool(row["rated"]), row["rounds"], row["concurrency"],
                bool(row["openings"]), row["owner_id"], row["status"], row["created_at"])
        t.started_at, t.ended_at = row["started_at"], row["ended_at"]
        t.entrants = json.loads(row["entrants"])
        t.pairings = [Pairing(p["round"], p["index"], p["white"], p["black"], p.get("game"), p.get("result"),
                              p.get("status", "pending"), p.get("note", "")) for p in json.loads(row["pairings"])]
        return t

    def row(self) -> dict:
        return {"id": self.id, "name": self.name, "kind": self.kind,
                "tc_base": self.tc.base if self.tc else None, "tc_inc": self.tc.inc if self.tc else None,
                "rated": int(self.rated), "rounds": self.rounds, "concurrency": self.concurrency,
                "openings": int(self.openings), "status": self.status, "owner_id": self.owner_id,
                "created_at": self.created_at, "started_at": self.started_at, "ended_at": self.ended_at,
                "entrants": json.dumps(self.entrants, ensure_ascii=False),
                "pairings": json.dumps([p.to_json() for p in self.pairings])}

    @property
    def planned(self) -> int:
        return planned_games(self.kind, len(self.entrants), self.rounds)

    def entrant_index(self, user_id: int, profile_id: str = "") -> int | None:
        for i, e in enumerate(self.entrants):
            if e["userId"] == user_id and ((e["profile"] or {}).get("id", "") == (profile_id or "")):
                return i
        return None

    def busy(self, index: int) -> bool:
        return any(p.status == "playing" and index in (p.white, p.black) for p in self.pairings)

    def to_json(self, detail: bool = False) -> dict:
        done = sum(1 for p in self.pairings if p.status == "done" and p.black >= 0)
        data = {"id": self.id, "name": self.name, "kind": self.kind, "kindName": KIND_NAMES[self.kind],
                "tc": self.tc.to_json() if self.tc else None, "rated": self.rated, "rounds": self.rounds,
                "concurrency": self.concurrency, "openings": self.openings, "status": self.status,
                "ownerId": self.owner_id, "createdAt": int(self.created_at * 1000),
                "startedAt": int(self.started_at * 1000) if self.started_at else None,
                "endedAt": int(self.ended_at * 1000) if self.ended_at else None,
                "entrants": len(self.entrants), "planned": self.planned if self.entrants else 0, "played": done}
        if detail:
            data["players"] = self.entrants
            data["pairings"] = [p.to_json() for p in self.pairings]
            data["standings"] = [s.to_json() for s in standings(len(self.entrants), self.pairings, self.kind)]
        return data


class TournamentDirector:
    """Creates tournaments, starts their games when there is room and records results."""

    def __init__(self, server):
        self.server = server
        self.db = server.db
        self.tournaments: dict[str, Tournament] = {}   # open and running ones
        self._openings: list[str] | None = None

    def load(self) -> None:
        for row in self.db.list_tournaments(("open", "running"), limit=1000):
            self.tournaments[row["id"]] = Tournament.from_row(row)

    def get(self, tournament_id: str) -> Tournament:
        t = self.tournaments.get(tournament_id)
        if t is None:
            row = self.db.get_tournament(tournament_id)
            if row is None:
                raise GameError("not_found", "турнир не найден")
            t = Tournament.from_row(row)
        return t

    def save(self, t: Tournament) -> None:
        self.db.save_tournament(t.row())

    async def notify(self, t: Tournament) -> None:
        await self.server.hub.to_room(f"tournament:{t.id}", {"t": "tournament", "tournament": t.to_json(True)})
        await self.server.hub.to_room("arena", {"t": "tournamentList", "tournament": t.to_json()})

    # -- lifecycle

    async def create(self, owner, name, kind, tc_value, rated, rounds, concurrency, openings) -> Tournament:
        if kind not in KINDS:
            raise GameError("bad_request", "вид турнира: roundrobin, gauntlet или swiss")
        if not self.server.is_admin(owner):
            mine = sum(1 for t in self.tournaments.values() if t.owner_id == owner["id"])
            if mine >= MAX_TOURNAMENTS_PER_USER:
                raise GameError("too_many_tournaments",
                                f"не больше {MAX_TOURNAMENTS_PER_USER} открытых турниров на аккаунт")
        tc = TimeControl.parse(tc_value)
        if tc is not None and tc.correspondence:
            raise GameError("bad_time_control", "турниры движков не бывают заочными")
        name = (name or "").strip()[:60] or f"Турнир движков · {KIND_NAMES[kind]}"
        rounds = max(1, min(int(rounds or 1), 50))
        concurrency = max(1, min(int(concurrency or 1), 8))
        t = Tournament(new_id(8), name, kind, tc, bool(rated) and tc is not None and not openings, rounds,
                       concurrency, bool(openings), owner["id"])
        self.tournaments[t.id] = t
        self.save(t)
        await self.notify(t)
        for conn in list(self.server.hub.conns):   # bots decide for themselves whether to join
            if conn.user is not None and conn.user["is_bot"] and not conn.user["builtin"]:
                await conn.send({"t": "tournamentOpen", "tournament": t.to_json()})
        return t

    def _can_manage(self, t: Tournament, user) -> bool:
        return user is not None and (user["id"] == t.owner_id or self.server.is_admin(user))

    async def join(self, t: Tournament, actor, bot_row, profile_id=None) -> dict:
        """A bot joins by itself; hosted bots (and bots of the server) are added by the organiser."""
        if t.status != "open":
            raise GameError("closed", "турнир уже начался")
        if not bot_row["is_bot"]:
            raise GameError("bot_only", "в турнирах движков играют только бот-аккаунты")
        hosted = self.server.bots.spec_for(bot_row["username"]) is not None
        if hosted:
            if not self._can_manage(t, actor):
                raise GameError("forbidden", "ботов сервера добавляет организатор турнира")
        elif actor["id"] != bot_row["id"]:
            raise GameError("forbidden", "бот присоединяется к турниру сам")
        if len(t.entrants) >= MAX_ENTRANTS:
            raise GameError("full", f"в турнире не больше {MAX_ENTRANTS} участников")
        profile = self.server._profile_for(bot_row, profile_id)
        pid = profile["id"] if profile else ""
        if t.entrant_index(bot_row["id"], pid) is not None:
            raise GameError("already", "уже участвует")
        if not hosted and any(e["userId"] == bot_row["id"] for e in t.entrants):
            raise GameError("already", "бот уже участвует с другим профилем")
        if planned_games(t.kind, len(t.entrants) + 1, t.rounds) > MAX_GAMES:
            raise GameError("too_big", f"слишком много партий (больше {MAX_GAMES})")
        entrant = {"userId": bot_row["id"], "name": bot_row["username"], "hosted": hosted,
                   "profile": {"id": profile["id"], "name": profile["name"]} if profile else None}
        t.entrants.append(entrant)
        self.save(t)
        await self.notify(t)
        return entrant

    async def leave(self, t: Tournament, actor, user_id: int, profile_id: str = "") -> None:
        if t.status != "open":
            raise GameError("closed", "турнир уже начался")
        idx = t.entrant_index(user_id, profile_id)
        if idx is None:
            raise GameError("not_found", "такого участника нет")
        if actor["id"] != user_id and not self._can_manage(t, actor):
            raise GameError("forbidden", "нельзя убрать чужого участника")
        t.entrants.pop(idx)
        self.save(t)
        await self.notify(t)

    async def start(self, t: Tournament, actor) -> None:
        if not self._can_manage(t, actor):
            raise GameError("forbidden", "запустить турнир может организатор")
        if t.status != "open":
            raise GameError("closed", "турнир уже начался")
        if len(t.entrants) < 2:
            raise GameError("too_small", "нужно хотя бы два участника")
        t.pairings = initial_pairings(t.kind, len(t.entrants), t.rounds)
        t.status = "running"
        t.started_at = time.time()
        self.save(t)
        await self.notify(t)
        await self.tick()

    async def cancel(self, t: Tournament, actor) -> None:
        if not self._can_manage(t, actor):
            raise GameError("forbidden", "отменить турнир может организатор")
        if t.status not in ("open", "running"):
            raise GameError("closed", "турнир уже закончен")
        t.status = "canceled"
        t.ended_at = time.time()
        self.tournaments.pop(t.id, None)
        self.save(t)
        for p in t.pairings:
            game = self.server.games.get(p.game_id) if p.game_id else None
            if game is not None:
                await self.server.end_game(game, "aborted", None)
        await self.notify(t)

    # -- running games

    def running_games(self) -> int:
        return sum(1 for t in self.tournaments.values() for p in t.pairings if p.status == "playing")

    def _available(self, t: Tournament, index: int) -> bool:
        entrant = t.entrants[index]
        if t.busy(index):
            return False
        if entrant["hosted"]:
            return self.server.bots.can_accept(entrant["name"])
        return self.server.hub.is_online(entrant["userId"])

    def _opening(self, t: Tournament, p: Pairing) -> str | None:
        if not t.openings:
            return None
        if self._openings is None:
            self._openings = opening_positions()
        if not self._openings:
            return None
        a, b = sorted((p.white, p.black))
        # The same opening for both colors of a pair, a new one for each pair of games.
        cycle = p.round // max(1, len(t.entrants) - 1) if t.kind == "roundrobin" else p.round
        rng = random.Random(f"{t.id}:{a}:{b}:{cycle // 2}")
        return rng.choice(self._openings)

    async def tick(self) -> None:
        """Start whatever can start; pair swiss rounds; finish tournaments."""
        limit = self.server.db.get_setting("arena_games", DEFAULT_ARENA_GAMES)
        for t in list(self.tournaments.values()):
            if t.status != "running":
                continue
            self._reconcile(t)
            if t.kind == "swiss" and all(p.status == "done" for p in t.pairings):
                rounds_done = max((p.round for p in t.pairings), default=-1) + 1
                if rounds_done < t.rounds:
                    t.pairings.extend(swiss_round(len(t.entrants), t.pairings, rounds_done))
                    self.save(t)
                    await self.notify(t)
            if all(p.status == "done" for p in t.pairings):
                t.status = "finished"
                t.ended_at = time.time()
                self.tournaments.pop(t.id, None)
                self.save(t)
                await self.notify(t)
                continue
            playing = sum(1 for p in t.pairings if p.status == "playing")
            for p in t.pairings:
                if playing >= t.concurrency or self.running_games() >= limit:
                    break
                if p.status != "pending" or not (self._available(t, p.white) and self._available(t, p.black)):
                    continue
                if await self._start_game(t, p):
                    playing += 1

    def _reconcile(self, t: Tournament) -> None:
        """After a restart: a game that is no longer live has ended (or was lost)."""
        for p in t.pairings:
            if p.status == "playing" and p.game_id and p.game_id not in self.server.games:
                row = self.db.get_game(p.game_id)
                if row is None or row["status"] == "started":
                    p.status, p.game_id = "pending", None
                else:
                    self._record(t, p, row["status"], row["result"], None, len((row["moves"] or "").split()))

    async def _start_game(self, t: Tournament, p: Pairing) -> bool:
        white_e, black_e = t.entrants[p.white], t.entrants[p.black]
        white, black = self.db.get_user(white_e["userId"]), self.db.get_user(black_e["userId"])
        if white is None or black is None:
            return False
        try:
            profiles = tuple(self.server._profile_for(row, (e["profile"] or {}).get("id"))
                             for row, e in ((white, white_e), (black, black_e)))
            game = await self.server.create_game(
                white, black, t.tc, t.rated, self._opening(t, p), profiles=profiles,
                extra={"tournament": t.id, "round": p.round, "pairing": p.index})
        except GameError as exc:
            log.warning("tournament %s: cannot start game: %s", t.id, exc.message)
            return False
        p.status, p.game_id = "playing", game.id
        self.save(t)
        await self.notify(t)
        return True

    def _record(self, t: Tournament, p: Pairing, status: str, result: str, turn: int | None, ply: int) -> None:
        if status == "aborted" or result == "*":
            # Nobody moved in time (or the game was dropped): the side to move forfeits.
            loser = turn if turn is not None else (0 if ply % 2 == 0 else 1)
            p.result = "0-1" if loser == 0 else "1-0"
            p.note = "forfeit"
        else:
            p.result = result
        p.status = "done"

    async def on_game_end(self, game) -> None:
        tid = game.extra.get("tournament")
        t = self.tournaments.get(tid) if tid else None
        if t is None:
            return
        for p in t.pairings:
            if p.game_id == game.id and p.status == "playing":
                self._record(t, p, game.status, game.result, game.turn, game.ply)
                self.save(t)
                await self.notify(t)
                break
        await self.tick()

    def pgn(self, t: Tournament, site: str) -> str:
        from .game import row_to_pgn
        ids = [p.game_id for p in t.pairings if p.game_id]
        rows = {row["id"]: row for row in self.db.games_by_ids(ids)}
        chunks = []
        for p in t.pairings:
            row = rows.get(p.game_id) if p.game_id else None
            if row is not None and row["status"] not in ("started", "aborted"):
                chunks.append(row_to_pgn(row, site, None, event=t.name, round_=f"{p.round + 1}.{p.index + 1}"))
        return "\n".join(chunks)


__all__ = ["KINDS", "KIND_NAMES", "Pairing", "Standing", "Tournament", "TournamentDirector", "color_name",
           "gauntlet_pairings", "initial_pairings", "planned_games", "roundrobin_pairings", "standings",
           "swiss_round"]
