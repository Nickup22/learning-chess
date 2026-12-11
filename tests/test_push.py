"""Web Push: ES256 and VAPID, the endpoint allow-list, subscriptions, when people are told, coalescing
and the clean-up of dead subscriptions. Nothing here touches the network: a fake sender stands in."""

import asyncio
import hashlib
import json
import re
import threading
import time
import unittest
from unittest import mock

from chesslab.server import es256, push
from chesslab.server.db import MIGRATIONS
from chesslab.server.identity import DEVICE_COOKIE
from tests.helpers import http
from tests.test_server import ServerTestCase

# RFC 6979, appendix A.2.5: ECDSA on P-256 with SHA-256.
RFC_KEY = 0xC9AFA9D845BA75166B5C215767B1D6934E50C3DB36E89B127B8A622B120F6721
RFC_PUBLIC = (0x60FED4BA255A9D31C961EB74C6356D68C049B8923B61FA6CE669622E60F29FB6,
              0x7903FE1008B8BC99A41AE9E95628BC64F2F1B20C2D7E9F5177A3C294D4462299)
RFC_VECTORS = {
    b"sample": (0xA6E3C57DD01ABE90086538398355DD4C3B17AA873382B0F24D6129493D8AAD60,
                0xEFD48B2AACB6A8FD1140DD9CD45E81D69D2C877B56AAF991C34D0EA84EAF3716,
                0xF7CB1C942D657C41D436C7A1B6E29F65F3E900DBB9AFF4064DC4AB2F843ACDA8),
    b"test": (0xD16B6AE827F17175E040871A1C7EC3500192C4C92677336EC2537ACAEE0008E0,
              0xF1ABB023518351CD71D881567B1EA663ED3EFCF6C5132B354F28D3B0B7D38367,
              0x019F4113742A2B14BD25926B49C649155F267E60D3814B4C0CC84250E46F0083),
}
FCM = "https://fcm.googleapis.com/fcm/send/abc:def"


class Es256Test(unittest.TestCase):
    def test_rfc6979_vectors(self):
        self.assertEqual(es256.public_key(RFC_KEY), RFC_PUBLIC)
        for message, (k, r, s) in RFC_VECTORS.items():
            self.assertEqual(next(es256._nonces(RFC_KEY, hashlib.sha256(message).digest())), k)
            self.assertEqual(es256.sign(RFC_KEY, message), (r, s))
            self.assertTrue(es256.verify(RFC_PUBLIC, message, r, s))

    def test_sign_and_verify_own_signatures(self):
        for _ in range(3):
            d = es256.generate_key()
            q = es256.public_key(d)
            self.assertTrue(es256.on_curve(q))
            self.assertEqual(es256.decode_point(es256.encode_point(q)), q)
            r, s = es256.sign(d, b"hello")
            self.assertTrue(es256.verify(q, b"hello", r, s))
            self.assertFalse(es256.verify(q, b"hellp", r, s))
            self.assertFalse(es256.verify(q, b"hello", r, (s + 1) % es256.N))
            self.assertFalse(es256.verify(es256.public_key(d + 1), b"hello", r, s))
            self.assertFalse(es256.verify(q, b"hello", 0, s))

    def test_bad_points_are_refused(self):
        with self.assertRaises(ValueError):
            es256.decode_point(b"\x04" + b"\x01" * 64)
        with self.assertRaises(ValueError):
            es256.decode_point(b"\x02" + b"\x00" * 32)

    def test_vapid_jwt_shape(self):
        d = es256.generate_key()
        token = es256.vapid_jwt(d, "https://fcm.googleapis.com", "https://chess.example", now=1000)
        header, body, sig = token.split(".")
        self.assertNotIn("=", token)
        self.assertEqual(json.loads(es256.b64url_decode(header)), {"typ": "JWT", "alg": "ES256"})
        claims = json.loads(es256.b64url_decode(body))
        self.assertEqual(claims, {"aud": "https://fcm.googleapis.com", "exp": 1000 + 12 * 3600,
                                  "sub": "https://chess.example"})
        self.assertEqual(len(es256.b64url_decode(sig)), 64)
        self.assertEqual(es256.verify_jwt(es256.public_key(d), token), claims)
        self.assertIsNone(es256.verify_jwt(es256.public_key(d + 1), token))


class EndpointTest(unittest.TestCase):
    def test_allow_list(self):
        good = [FCM, "https://updates.push.services.mozilla.com/wpush/v2/gAAAA",
                "https://web.push.apple.com/QGuQyavXutnMH", "https://wns2-par02p.notify.windows.com/w/?token=AwYAAA",
                "https://FCM.googleapis.com:443/fcm/send/x"]
        bad = [None, 42, "", "http://fcm.googleapis.com/fcm/send/x", "https://fcm.googleapis.com.evil.com/x",
               "https://evilfcm.googleapis.com/x", "https://push.apple.com.evil/x", "https://127.0.0.1/x",
               "https://localhost/x", "https://fcm.googleapis.com:8443/x", "https://user@fcm.googleapis.com/x",
               "https://evil.com\\@fcm.googleapis.com/x", "https://fcm.googleapis.com/x y",
               "https://fcm.googleapis.com/x\r\nHost: evil", "file:///etc/passwd", "https://notify.windows.com.evil/x",
               "https://fcm.googleapis.com/" + "a" * 2000, "https://[::1]/x", "javascript:alert(1)"]
        for url in good:
            self.assertTrue(push.endpoint_allowed(url), url)
        for url in bad:
            self.assertFalse(push.endpoint_allowed(url), url)

    def test_translation_uses_the_client_tables(self):
        self.assertEqual(push.translate("en", "Ваш ход в партии с {name}", {"name": "bob"}),
                         "Your move in the game with bob")
        self.assertEqual(push.translate("ru", "Соперник сыграл {move}", {"move": "e4"}), "Соперник сыграл e4")
        self.assertEqual(push.translate("sr", "10+0"), "10+0")


class FakeSender:
    def __init__(self, status=201):
        self.status = status
        self.calls = []
        self.lock = threading.Lock()

    def __call__(self, endpoint, headers, timeout):
        with self.lock:
            self.calls.append((endpoint, headers))
        return self.status(endpoint) if callable(self.status) else self.status


class PushServerTest(ServerTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.sender = FakeSender()
        self.server.push.sender = self.sender

    async def subscribe(self, token, endpoint=FCM, lang="ru", **kw):
        return await http(self.port, "POST", "/api/push/subscription", {"endpoint": endpoint, "lang": lang},
                          token=token, **kw)

    def subs(self, user_id):
        return [r["endpoint"] for r in self.server.push._subscriptions(user_id)]

    async def wait_calls(self, n, timeout=5.0):
        deadline = time.monotonic() + timeout
        while len(self.sender.calls) < n:
            if time.monotonic() > deadline:
                self.fail(f"expected {n} pushes, got {len(self.sender.calls)}")
            await asyncio.sleep(0.02)

    async def quiet(self, seconds=0.3):
        await asyncio.sleep(seconds)

    async def go_offline(self, client, user_id):
        self.clients.remove(client)
        await client.close()
        for _ in range(200):
            if not self.server.hub.is_online(user_id):
                return
            await asyncio.sleep(0.01)
        self.fail("still online")

    async def pending(self, token, endpoint=FCM):
        res = await http(self.port, "POST", "/api/push/pending", {"endpoint": endpoint}, token=token)
        self.assertEqual(res.status, 200, res.text)
        return res.json()

    async def test_migration_and_key(self):
        version = self.server.db.conn.execute("PRAGMA user_version").fetchone()[0]
        self.assertEqual(version, len(MIGRATIONS))
        key = (await http(self.port, "GET", "/api/push/key")).json()["publicKey"]
        point = es256.decode_point(es256.b64url_decode(key))
        self.assertTrue(es256.on_curve(point))
        await self.server.stop()
        self.server = await self.start_server()
        self.assertEqual((await http(self.port, "GET", "/api/push/key")).json()["publicKey"], key)

    async def test_subscription_api(self):
        token, user = await self.register("alice")
        self.assertEqual((await self.subscribe(None)).status, 401)
        self.assertEqual((await self.subscribe(token, "https://169.254.169.254/latest")).status, 400)
        self.assertEqual((await self.subscribe(token, "http://fcm.googleapis.com/x")).status, 400)
        cookie = f"chesslab_session={token}"
        res = await http(self.port, "POST", "/api/push/subscription", {"endpoint": FCM},
                         headers={"Cookie": cookie, "Origin": "http://evil.example"})
        self.assertEqual(res.status, 403)
        res = await http(self.port, "POST", "/api/push/subscription", {"endpoint": FCM},
                         headers={"Cookie": cookie, "Origin": f"http://127.0.0.1:{self.port}"})
        self.assertEqual(res.status, 200, res.text)
        self.assertEqual(self.subs(user["id"]), [FCM])

        # capped: the oldest devices go
        for i in range(push.MAX_SUBSCRIPTIONS_PER_USER + 2):
            self.assertEqual((await self.subscribe(token, f"{FCM}{i}")).status, 200)
        subs = self.subs(user["id"])
        self.assertEqual(len(subs), push.MAX_SUBSCRIPTIONS_PER_USER)
        self.assertNotIn(FCM, subs)
        self.assertIn(f"{FCM}{push.MAX_SUBSCRIPTIONS_PER_USER + 1}", subs)

        # one subscription per browser: the same device cookie replaces its old endpoint
        device = {"Cookie": f"{DEVICE_COOKIE}={self.server.devices.new()[1]}"}
        await self.subscribe(token, f"{FCM}-a", headers=device)
        await self.subscribe(token, f"{FCM}-b", headers=device)
        subs = self.subs(user["id"])
        self.assertIn(f"{FCM}-b", subs)
        self.assertNotIn(f"{FCM}-a", subs)

        # an endpoint moves to whoever subscribes it last; others cannot delete it
        token2, user2 = await self.register("bob")
        await self.subscribe(token2, f"{FCM}3")
        self.assertIn(f"{FCM}3", self.subs(user2["id"]))
        self.assertNotIn(f"{FCM}3", self.subs(user["id"]))
        await http(self.port, "DELETE", "/api/push/subscription", {"endpoint": f"{FCM}3"}, token=token)
        self.assertIn(f"{FCM}3", self.subs(user2["id"]))
        await http(self.port, "DELETE", "/api/push/subscription", {"endpoint": f"{FCM}3"}, token=token2)
        self.assertEqual(self.subs(user2["id"]), [])

        # the service worker renews a subscription: the old one goes, the language stays
        await self.subscribe(token2, f"{FCM}old", lang="sr")
        res = await http(self.port, "POST", "/api/push/subscription", {"endpoint": f"{FCM}new", "replaces": f"{FCM}old"},
                         token=token2)
        self.assertEqual(res.status, 200)
        rows = self.server.push._subscriptions(user2["id"])
        self.assertEqual([(r["endpoint"], r["lang"]) for r in rows], [(f"{FCM}new", "sr")])

    async def test_subscribe_rate_limit(self):
        token, _ = await self.register("alice")
        statuses = [(await self.subscribe(token, f"{FCM}{i}")).status for i in range(push.SUBSCRIBES_PER_HOUR + 1)]
        self.assertEqual(statuses[-1], 429)
        self.assertTrue(all(s == 200 for s in statuses[:-1]))

    async def test_challenge_to_someone_away(self):
        ta, _ = await self.register("alice")
        tb, ub = await self.register("bob")
        await self.subscribe(tb, lang="en")
        a = await self.ws(ta)
        await a.request({"t": "challenge", "to": "bob", "tc": "10+0", "rated": False})
        await self.wait_calls(1)
        endpoint, headers = self.sender.calls[0]
        self.assertEqual(endpoint, FCM)
        self.assertEqual(headers["Content-Length"], "0")
        self.assertEqual(headers["Urgency"], "high")
        self.assertLessEqual(int(headers["TTL"]), push.CHALLENGE_TTL)
        m = re.fullmatch(r"vapid t=([\w.-]+), k=([\w-]+)", headers["Authorization"])
        self.assertIsNotNone(m, headers["Authorization"])
        q = es256.decode_point(es256.b64url_decode(m.group(2)))
        claims = es256.verify_jwt(q, m.group(1))
        self.assertEqual(claims["aud"], "https://fcm.googleapis.com")
        self.assertLessEqual(claims["exp"], time.time() + 24 * 3600)
        data = await self.pending(tb)
        self.assertTrue(data["fresh"])
        item = data["items"][0]
        self.assertEqual(item["title"], "alice challenges you to a game")
        self.assertEqual(item["url"], "/#/")
        self.assertIn("10+0", item["body"])
        # asked again with nothing new: the latest again, marked as not fresh
        again = await self.pending(tb)
        self.assertFalse(again["fresh"])
        self.assertEqual(len(again["items"]), 1)
        # when bob opens the site the news is gone
        b = await self.ws(tb)
        self.assertEqual((await self.pending(tb))["items"], [])
        await b.close()

    async def test_nobody_is_told_while_looking(self):
        ta, _ = await self.register("alice")
        tb, ub = await self.register("bob")
        await self.subscribe(tb)
        a, b = await self.ws(ta), await self.ws(tb)
        game = await self.start_game(a, b, "bob", tc=None)
        await self.play(game["id"], [a, b], ["e2e4"])
        await self.quiet()
        self.assertEqual(self.sender.calls, [])
        # the tab goes to the background: the next move is announced
        await b.send({"t": "visibility", "hidden": True})
        await b.request({"t": "ping"})
        await b.send({"t": "move", "game": game["id"], "move": "e7e5"})
        await a.expect("gameMove", pred=lambda m: m["ply"] == 2)
        await a.send({"t": "move", "game": game["id"], "move": "g1f3"})
        await self.wait_calls(1)
        data = await self.pending(tb)
        self.assertEqual(data["items"][0]["title"], "Ваш ход в партии с alice")
        self.assertEqual(data["items"][0]["body"], "Соперник сыграл Nf3")
        self.assertEqual(data["items"][0]["url"], f"/#/game/{game['id']}")
        # back to the tab: what waited is no news any more
        await b.send({"t": "visibility", "hidden": False})
        await b.request({"t": "ping"})
        self.assertEqual((await self.pending(tb))["items"], [])

    async def test_moves_in_slow_and_fast_games(self):
        ta, _ = await self.register("alice")
        tb, ub = await self.register("bob")
        await self.subscribe(tb)
        a, b = await self.ws(ta), await self.ws(tb)
        blitz = await self.start_game(a, b, "bob", tc="3+2")
        slow = await self.start_game(a, b, "bob", tc="30+0")
        await self.play(blitz["id"], [a, b], ["e2e4", "e7e5"])
        await self.play(slow["id"], [a, b], ["d2d4", "d7d5"])
        await self.go_offline(b, ub["id"])
        await a.send({"t": "move", "game": blitz["id"], "move": "g1f3"})
        await a.expect("gameMove", pred=lambda m: m["game"] == blitz["id"] and m["ply"] == 3)
        await self.quiet()
        self.assertEqual(self.sender.calls, [])
        await a.send({"t": "move", "game": slow["id"], "move": "c2c4"})
        await self.wait_calls(1)
        items = (await self.pending(tb))["items"]
        self.assertEqual([i["url"] for i in items], [f"/#/game/{slow['id']}"])
        self.assertAlmostEqual(int(self.sender.calls[0][1]["TTL"]), push.GAME_TTL, delta=5)

    async def test_game_end_and_start(self):
        ta, ua = await self.register("alice")
        tb, ub = await self.register("bob")
        await self.subscribe(ta)
        a, b = await self.ws(ta), await self.ws(tb)
        # alice challenges and leaves; bob accepts: alice (white) is told that it is her move
        sent = await a.request({"t": "challenge", "to": "bob", "tc": None, "color": "white"})
        await self.go_offline(a, ua["id"])
        incoming = await b.expect("challenge")
        await b.send({"t": "acceptChallenge", "challenge": incoming["challenge"]["id"]})
        game = (await b.expect("gameStart"))["game"]
        self.assertEqual(sent["challenge"]["id"], incoming["challenge"]["id"])
        await self.wait_calls(1)
        item = (await self.pending(ta))["items"][0]
        self.assertEqual((item["title"], item["body"]), ("Ваш ход в партии с bob", "Вызов принят, партия началась"))
        a = await self.ws(ta)
        await self.play(game["id"], [a, b], ["e2e4", "e7e5"])
        await self.go_offline(a, ua["id"])
        with mock.patch.object(push, "PUSH_INTERVAL", 0.0):
            await b.send({"t": "resign", "game": game["id"]})
            await b.expect("gameEnd")
            await self.wait_calls(2)
        item = (await self.pending(ta))["items"][-1]
        self.assertEqual((item["title"], item["body"]), ("Партия с bob окончена", "Соперник сдался — вы победили"))

    async def test_coalescing(self):
        ta, _ = await self.register("alice")
        tb, ub = await self.register("bob")
        await self.subscribe(tb)
        a, b = await self.ws(ta), await self.ws(tb)
        g1 = await self.start_game(a, b, "bob", tc=None)
        g2 = await self.start_game(a, b, "bob", tc=None)
        await self.play(g1["id"], [a, b], ["e2e4", "e7e5"])
        await self.play(g2["id"], [a, b], ["e2e4", "e7e5"])
        await self.go_offline(b, ub["id"])
        with mock.patch.object(push, "PUSH_INTERVAL", 0.5):
            await a.send({"t": "move", "game": g1["id"], "move": "g1f3"})
            await self.wait_calls(1)            # the first goes at once
            await a.send({"t": "move", "game": g2["id"], "move": "g1f3"})
            await a.expect("gameMove", pred=lambda m: m["game"] == g2["id"] and m["ply"] == 3)
            await a.request({"t": "challenge", "to": "bob", "tc": None})
            await self.quiet(0.1)
            self.assertEqual(len(self.sender.calls), 1)   # the next two wait ...
            await self.wait_calls(2)                      # ... and go together once the interval is over
            await self.quiet(0.7)
            self.assertEqual(len(self.sender.calls), 2)
        items = (await self.pending(tb))["items"]
        self.assertEqual(sorted(i["url"] for i in items), sorted([f"/#/game/{g1['id']}", f"/#/game/{g2['id']}", "/#/"]))

    async def test_each_device_sees_each_event(self):
        ta, _ = await self.register("alice")
        tb, ub = await self.register("bob")
        phone, laptop = f"{FCM}phone", "https://updates.push.services.mozilla.com/wpush/v2/laptop"
        await self.subscribe(tb, phone)
        await self.subscribe(tb, laptop, lang="sr")
        a = await self.ws(ta)
        await a.request({"t": "challenge", "to": "bob", "tc": None})
        await self.wait_calls(2)
        self.assertEqual({c[0] for c in self.sender.calls}, {phone, laptop})
        first, second = await self.pending(tb, phone), await self.pending(tb, laptop)
        self.assertTrue(first["fresh"] and second["fresh"])
        self.assertEqual(first["items"][0]["title"], "alice вызывает вас на партию")
        self.assertNotEqual(second["items"][0]["title"], first["items"][0]["title"])

    async def test_dead_subscriptions_are_removed(self):
        ta, _ = await self.register("alice")
        tb, ub = await self.register("bob")
        gone, alive, broken = f"{FCM}gone", f"{FCM}alive", f"{FCM}broken"
        for e in (gone, alive, broken):
            await self.subscribe(tb, e)
        self.sender.status = lambda e: {gone: 410, broken: 500}.get(e, 201)
        a = await self.ws(ta)
        await a.request({"t": "challenge", "to": "bob", "tc": None})
        await self.wait_calls(3)
        for _ in range(100):
            if gone not in self.subs(ub["id"]):
                break
            await asyncio.sleep(0.02)
        self.assertEqual(sorted(self.subs(ub["id"])), sorted([alive, broken]))
        self.sender.status = 404
        await self.server.push.push_now(ub["id"], 60)
        self.assertEqual(self.subs(ub["id"]), [])

    async def test_no_subscription_no_work(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        a = await self.ws(ta)
        await a.request({"t": "challenge", "to": "bob", "tc": None})
        await self.quiet()
        self.assertEqual(self.sender.calls, [])
        self.assertEqual((await self.pending(tb))["items"], [])
        self.assertEqual((await http(self.port, "POST", "/api/push/pending", {})).status, 401)

    async def test_test_notification(self):
        token, user = await self.register("alice")
        res = await http(self.port, "POST", "/api/push/test", {}, token=token)
        self.assertEqual(res.status, 400)
        await self.subscribe(token)
        await self.ws(token)   # even with the site open
        res = await http(self.port, "POST", "/api/push/test", {}, token=token)
        self.assertEqual(res.status, 200, res.text)
        await self.wait_calls(1)
        self.assertEqual((await self.pending(token))["items"][0]["title"], "Уведомления работают")


if __name__ == "__main__":
    unittest.main()
