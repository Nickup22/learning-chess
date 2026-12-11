"""Challenge links: make a link, a friend opens it and lands in a game with the sender."""

import json
import shutil
import subprocess
import time
import unittest
from pathlib import Path

from chesslab.server import invites
from chesslab.server.db import MIGRATIONS
from tests.helpers import http
from tests.test_server import ServerTestCase


class InviteTest(ServerTestCase):
    async def make(self, token: str, **body) -> dict:
        res = await http(self.port, "POST", "/api/invites", body, token=token)
        self.assertEqual(res.status, 201, res.text)
        return res.json()

    async def accept(self, token: str | None, link: str):
        return await http(self.port, "POST", f"/api/invites/{link}/accept", {}, token=token)

    async def test_link_starts_a_game_for_both(self):
        ta, _ = await self.register("alice")
        tb, bob = await self.register("bobby")
        a = await self.ws(ta)
        link = await self.make(ta, tc="5+3", rated=False, color="black")
        self.assertRegex(link["token"], r"^[A-Za-z0-9]{16}$")
        self.assertEqual(link["path"], f"/c/{link['token']}")
        self.assertEqual((link["tc"]["name"], link["rated"], link["color"], link["state"]), ("5+3", False, "black", "open"))
        self.assertTrue(link["mine"])
        self.assertAlmostEqual(link["expiresAt"] - link["createdAt"], invites.LINK_TTL * 1000, delta=1000)

        # the address friends get goes into the site's router
        res = await http(self.port, "GET", link["path"])
        self.assertEqual(res.status, 302)
        self.assertEqual(res.header("location"), f"/#/c/{link['token']}")
        # a visitor who is not signed in sees who invites (and can sign in, then come back)
        res = await http(self.port, "GET", f"/api/invites/{link['token']}")
        self.assertEqual(res.status, 200)
        info = res.json()
        self.assertEqual((info["from"]["name"], info["state"], info["mine"]), ("alice", "open", False))
        self.assertNotIn("game", info)
        self.assertEqual((await self.accept(None, link["token"])).status, 401)

        b = await self.ws(tb)
        res = await self.accept(tb, link["token"])
        self.assertEqual(res.status, 200, res.text)
        game_id = res.json()["game"]
        for client in (a, b):
            game = (await client.expect("gameStart"))["game"]
            self.assertEqual(game["id"], game_id)
            self.assertEqual((game["white"]["name"], game["black"]["name"]), ("bobby", "alice"))
            self.assertEqual((game["tc"]["base"], game["tc"]["inc"], game["rated"]), (300, 3, False))

        # used: nobody else gets in, the friend can find the game again
        info = (await http(self.port, "GET", f"/api/invites/{link['token']}", token=tb)).json()
        self.assertEqual((info["state"], info["game"]), ("used", game_id))
        tc, _ = await self.register("carol")
        res = await self.accept(tc, link["token"])
        self.assertEqual((res.status, res.json()["code"]), (410, "link_closed"))
        self.assertNotIn("game", (await http(self.port, "GET", f"/api/invites/{link['token']}", token=tc)).json())
        self.assertEqual((await http(self.port, "GET", "/api/invites", token=ta)).json(), [])

    async def test_sender_offline_game_waits(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bobby")
        link = await self.make(ta, tc=None, color="white")
        self.assertIsNone(link["tc"])
        res = await self.accept(tb, link["token"])
        self.assertEqual(res.status, 200, res.text)
        game = self.server.games[res.json()["game"]]
        self.assertEqual((game.white.name, game.black.name, game.tc), ("alice", "bobby", None))
        a = await self.ws(ta, welcome=False)
        await a.expect("welcome")
        ongoing = await a.expect("ongoing")
        self.assertEqual([g["id"] for g in ongoing["games"]], [game.id])

    async def test_refusals(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bobby")
        link = await self.make(ta, tc="10+0")
        res = await self.accept(ta, link["token"])
        self.assertEqual((res.status, res.json()["code"]), (400, "own_link"))

        res = await self.accept(tb, "A" * 16)
        self.assertEqual(res.status, 404)
        self.assertEqual((await http(self.port, "GET", "/api/invites/bad%20token")).status, 404)
        res = await http(self.port, "GET", "/c/not-a-token")
        self.assertEqual(res.header("location"), "/#/c/0")

        # expired
        self.server.db.conn.execute("UPDATE invites SET expires_at = ? WHERE token = ?", (time.time() - 1, link["token"]))
        info = (await http(self.port, "GET", f"/api/invites/{link['token']}")).json()
        self.assertEqual(info["state"], "expired")
        res = await self.accept(tb, link["token"])
        self.assertEqual((res.status, res.json()["code"]), (410, "link_closed"))
        self.assertEqual((await http(self.port, "GET", "/api/invites", token=ta)).json(), [])

        # cancelled: only by its sender
        link = await self.make(ta, tc="10+0")
        self.assertEqual((await http(self.port, "DELETE", f"/api/invites/{link['token']}", token=tb)).status, 404)
        self.assertEqual(len((await http(self.port, "GET", "/api/invites", token=ta)).json()), 1)
        self.assertEqual((await http(self.port, "DELETE", f"/api/invites/{link['token']}", token=ta)).status, 200)
        self.assertEqual((await http(self.port, "GET", "/api/invites", token=ta)).json(), [])
        self.assertEqual((await http(self.port, "GET", f"/api/invites/{link['token']}")).json()["state"], "canceled")
        res = await self.accept(tb, link["token"])
        self.assertEqual((res.status, res.json()["code"]), (410, "link_closed"))

        # bad settings and signed-out senders
        res = await http(self.port, "POST", "/api/invites", {"tc": "99999+0"}, token=ta)
        self.assertEqual(res.status, 400)
        self.assertEqual((await http(self.port, "POST", "/api/invites", {"tc": "5+0"})).status, 401)

    async def test_caps_and_rate_limit(self):
        ta, _ = await self.register("alice")
        made = [await self.make(ta, tc="3+2") for _ in range(invites.MAX_OPEN_LINKS)]
        res = await http(self.port, "POST", "/api/invites", {"tc": "3+2"}, token=ta)
        self.assertEqual((res.status, res.json()["code"]), (400, "too_many_links"))
        listed = (await http(self.port, "GET", "/api/invites", token=ta)).json()
        self.assertEqual({x["token"] for x in listed}, {x["token"] for x in made})
        for link in made:
            await http(self.port, "DELETE", f"/api/invites/{link['token']}", token=ta)
        for _ in range(invites.LINKS_PER_HOUR - invites.MAX_OPEN_LINKS):
            link = await self.make(ta, tc="3+2")
            await http(self.port, "DELETE", f"/api/invites/{link['token']}", token=ta)
        res = await http(self.port, "POST", "/api/invites", {"tc": "3+2"}, token=ta)
        self.assertEqual(res.status, 429)

    async def test_cookie_writes_need_the_same_origin(self):
        res = await http(self.port, "POST", "/api/register", {"username": "alice", "password": "secret1"})
        session = res.header("set-cookie").split(";")[0]
        res = await http(self.port, "POST", "/api/invites", {"tc": "5+0"},
                         headers={"Cookie": session, "Origin": "http://evil.example"})
        self.assertEqual(res.status, 403)
        res = await http(self.port, "POST", "/api/invites", {"tc": "5+0"}, headers={"Cookie": session})
        self.assertEqual(res.status, 201)

    async def test_rated_links_respect_fair_play(self):
        ta, alice = await self.register("alice")
        tb, bob = await self.register("bobby")
        link = await self.make(ta, tc="5+0", rated=True)
        self.assertTrue(link["rated"])
        casual = await self.make(ta, tc="5+0", rated=False)

        # the friend is banned from rated play: no rated game, a casual one is still fine
        await self.server.fairplay.ban(bob["id"], "admin", 3600, by_admin="test")
        res = await self.accept(tb, link["token"])
        self.assertEqual((res.status, res.json()["code"]), (403, "matchmaking_banned"))
        self.assertEqual((await http(self.port, "GET", f"/api/invites/{link['token']}")).json()["state"], "open")
        res = await self.accept(tb, casual["token"])
        self.assertEqual(res.status, 200, res.text)
        self.assertFalse(self.server.games[res.json()["game"]].rated)

        # the sender is banned after making the link: the friend cannot play them rated
        self.server.db.lift_matchmaking_bans(bob["id"], "test")
        await self.server.fairplay.ban(alice["id"], "admin", 3600, by_admin="test")
        res = await self.accept(tb, link["token"])
        self.assertEqual((res.status, res.json()["code"]), (403, "opponent_matchmaking_banned"))
        # ... and cannot make a new rated link, only a casual one
        res = await http(self.port, "POST", "/api/invites", {"tc": "5+0", "rated": True}, token=ta)
        self.assertEqual((res.status, res.json()["code"]), (403, "matchmaking_banned"))
        await self.make(ta, tc="5+0", rated=False)

    async def test_rated_link_makes_a_rated_game(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bobby")
        link = await self.make(ta, tc="3+2", rated=True, color="white")
        res = await self.accept(tb, link["token"])
        game = self.server.games[res.json()["game"]]
        self.assertTrue(game.rated)
        self.assertEqual((game.white.name, game.black.name), ("alice", "bobby"))
        # no clock means no rating
        link = await self.make(ta, tc=None, rated=True)
        self.assertFalse(link["rated"])

    async def test_correspondence_link(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bobby")
        link = await self.make(ta, tc={"days": 3}, rated=True, color="white")
        self.assertEqual(link["tc"]["days"], 3)
        self.assertTrue(link["rated"])
        res = await self.accept(tb, link["token"])
        game = self.server.games[res.json()["game"]]
        self.assertEqual(game.tc.days, 3)
        self.assertEqual(game.perf, "correspondence")
        self.assertTrue(game.rated)

    async def test_links_survive_a_restart(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bobby")
        link = await self.make(ta, tc="5+0")
        await self.server.stop()
        self.server = await self.start_server()
        self.assertEqual(self.server.db.conn.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS))
        res = await self.accept(tb, link["token"])
        self.assertEqual(res.status, 200, res.text)

    async def test_old_links_are_pruned(self):
        ta, _ = await self.register("alice")
        link = await self.make(ta, tc="5+0")
        old = time.time() - invites.KEEP_CLOSED - 3600
        self.server.db.conn.execute("UPDATE invites SET expires_at = ? WHERE token = ?", (old, link["token"]))
        await self.make(ta, tc="5+0")
        self.assertIsNone(self.server.db.get_invite(link["token"]))


WEB = Path(__file__).resolve().parent.parent / "chesslab" / "web" / "js"

RETURN_SCRIPT = """
const store = new Map();
globalThis.sessionStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
};
const { rememberReturn, takeReturn } = await import(process.argv[1]);
const out = [];
rememberReturn('#/c/Ab12Cd34Ef56Gh78');
out.push(takeReturn(), takeReturn());          // the link, once
rememberReturn('#/admin');
out.push(takeReturn());                         // anything but a challenge link is ignored
rememberReturn('#/c/Ab12Cd34Ef56Gh78');
const saved = JSON.parse(store.get('chesslab.return'));
saved.at -= 31 * 60 * 1000;
store.set('chesslab.return', JSON.stringify(saved));
out.push(takeReturn());                         // too old
console.log(JSON.stringify(out));
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class ReturnAfterSignInTest(unittest.TestCase):
    def test_sign_in_comes_back_to_the_link(self):
        """A signed-out visitor who opened a link signs in (or up) and lands on the same link again."""
        res = subprocess.run(["node", "--input-type=module", "-e", RETURN_SCRIPT, (WEB / "return.js").as_uri()],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout), ["#/c/Ab12Cd34Ef56Gh78", None, None, None])

    def test_the_pages_use_it(self):
        self.assertIn("takeReturn()", (WEB / "pages" / "auth.js").read_text(encoding="utf8"))
        self.assertIn("rememberReturn(location.hash)", (WEB / "pages" / "invite.js").read_text(encoding="utf8"))
        self.assertIn(r"/^#\/c\/([\w-]+)$/", (WEB / "app.js").read_text(encoding="utf8"))
