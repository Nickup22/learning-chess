"""What administrators can see: event log, addresses and devices, dossiers, feed, message search, audit."""

import asyncio
import unittest

from chesslab.server.watch import describe_ua
from tests.helpers import http
from tests.test_server import ServerTestCase

CHROME_ANDROID = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/124.0.0.0 Mobile Safari/537.36")
FIREFOX_WIN = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0"


class DescribeUaTest(unittest.TestCase):
    def test_browsers_and_programs(self):
        phone = describe_ua(CHROME_ANDROID)
        self.assertEqual((phone["browser"], phone["os"], phone["kind"]), ("Chrome 124", "Android", "phone"))
        desktop = describe_ua(FIREFOX_WIN)
        self.assertEqual((desktop["browser"], desktop["os"], desktop["kind"]), ("Firefox 125", "Windows", "computer"))
        self.assertEqual(describe_ua("python-requests/2.31")["kind"], "program")
        self.assertEqual(describe_ua(None)["kind"], "unknown")


class WatchTest(ServerTestCase):
    async def setUp_people(self):
        self.ta, _ = await self.register("alice")       # the first account is the administrator
        res = await http(self.port, "POST", "/api/register", {"username": "bob", "password": "secret1"},
                         headers={"User-Agent": CHROME_ANDROID, "X-Forwarded-For": "9.9.9.9"})
        self.tb = res.json()["token"]

    async def get(self, path, token=None):
        res = await http(self.port, "GET", path, token=token or self.ta)
        self.assertEqual(res.status, 200, res.text)
        return res.json()

    async def test_only_administrators(self):
        await self.setUp_people()
        for path in ("/api/admin/overview", "/api/admin/people", "/api/admin/people/bob", "/api/admin/feed",
                     "/api/admin/messages", "/api/admin/audit", "/api/admin/address/1.2.3.4"):
            self.assertEqual((await http(self.port, "GET", path, token=self.tb)).status, 403, path)
            self.assertEqual((await http(self.port, "GET", path)).status, 401, path)

    async def test_events_addresses_and_devices(self):
        await self.setUp_people()
        await http(self.port, "POST", "/api/login", {"username": "bob", "password": "nope"},
                   headers={"User-Agent": FIREFOX_WIN})
        await http(self.port, "POST", "/api/login", {"username": "nobody", "password": "x"})
        await http(self.port, "POST", "/api/login", {"username": "bob", "password": "secret1"},
                   headers={"User-Agent": FIREFOX_WIN})
        dossier = await self.get("/api/admin/people/bob")
        kinds = [e["kind"] for e in dossier["events"]]
        self.assertEqual(kinds[:3], ["login", "login_failed", "register"])
        failed = next(e for e in dossier["events"] if e["kind"] == "login_failed")
        self.assertEqual(failed["data"], {"reason": "password"})
        self.assertNotIn("nope", str(dossier))                   # attempted passwords are never kept
        self.assertEqual(dossier["stats"]["logins"], 1)
        self.assertEqual(dossier["stats"]["failed_logins"], 1)
        self.assertEqual({a["ip"] for a in dossier["addresses"]}, {"127.0.0.1"})
        devices = {(s["device"]["browser"], s["device"]["kind"]) for s in dossier["sessions"]}
        self.assertEqual(devices, {("Chrome 124", "phone"), ("Firefox 125", "computer")})
        self.assertEqual(dossier["user"]["lastIp"], "127.0.0.1")
        # unknown name typed at login shows up in the feed, without an account
        feed = await self.get("/api/admin/feed?kinds=login_failed")
        self.assertEqual(sorted(i["user"] for i in feed), ["bob", "nobody"])
        self.assertEqual(sorted(i["data"]["reason"] for i in feed), ["no_user", "password"])

    async def test_related_accounts_share_an_address(self):
        await self.setUp_people()
        await self.register("carol")
        dossier = await self.get("/api/admin/people/bob")
        self.assertEqual(sorted(r["name"] for r in dossier["related"]), ["alice", "carol"])
        shared = await self.get("/api/admin/address/127.0.0.1")
        self.assertEqual(sorted(a["name"] for a in shared["accounts"]), ["alice", "bob", "carol"])
        # the address is part of the search
        found = await self.get("/api/admin/people?q=127.0.0")
        self.assertEqual(found["total"], 3)

    async def test_proxy_headers_only_with_trust_proxy(self):
        await self.setUp_people()
        self.assertEqual((await self.get("/api/admin/people/bob"))["user"]["lastIp"], "127.0.0.1")
        self.server.config.trust_proxy = True
        res = await http(self.port, "POST", "/api/login", {"username": "bob", "password": "secret1"},
                         headers={"X-Forwarded-For": "1.1.1.1, 203.0.113.7"})
        self.assertEqual(res.status, 200)
        self.assertEqual((await self.get("/api/admin/people/bob"))["user"]["lastIp"], "203.0.113.7")

    async def test_sessions_follow_the_address(self):
        await self.setUp_people()
        self.server.config.trust_proxy = True
        await http(self.port, "GET", "/api/me", token=self.tb, headers={"X-Forwarded-For": "198.51.100.4"})
        dossier = await self.get("/api/admin/people/bob")
        change = next(e for e in dossier["events"] if e["kind"] == "ip_change")
        self.assertEqual(change["ip"], "198.51.100.4")
        self.assertEqual(dossier["user"]["lastIp"], "198.51.100.4")

    async def test_messages_and_private_threads_are_audited(self):
        await self.setUp_people()
        a, b = await self.ws(self.ta), await self.ws(self.tb)
        await a.request({"t": "subscribe", "room": "lobby"})
        await b.request({"t": "subscribe", "room": "lobby"})
        await a.send({"t": "chat", "room": "lobby", "text": "hello everyone"})
        await b.expect("chat")
        await b.send({"t": "chat", "room": "dm:alice", "text": "secret between us"})
        await a.expect("chat", pred=lambda m: m["room"].startswith("dm:"))
        dossier = await self.get("/api/admin/people/bob")
        self.assertEqual(dossier["stats"]["private_messages"], 1)
        self.assertEqual(dossier["messages"], [])                       # public list has no private text
        self.assertEqual([(t["with"], t["count"]) for t in dossier["threads"]], [("alice", 1)])
        self.assertNotIn("secret between us", str(dossier))
        audit = await self.get("/api/admin/audit")
        self.assertNotIn("read_private", [x["action"] for x in audit])
        thread = await self.get("/api/admin/people/bob/thread/alice")
        self.assertEqual([m["text"] for m in thread], ["secret between us"])
        audit = await self.get("/api/admin/audit")
        self.assertEqual([(x["admin"], x["action"], x["target"]) for x in audit if x["action"] == "read_private"],
                         [("alice", "read_private", "bob")])
        # public search never returns private messages; "all" does and is logged
        found = await self.get("/api/admin/messages?q=secret")
        self.assertEqual(found, [])
        found = await self.get("/api/admin/messages?q=secret&scope=private")
        self.assertEqual([(m["text"], m["between"]) for m in found], [("secret between us", ["alice", "bob"])])
        found = await self.get("/api/admin/messages?q=hello")
        self.assertEqual([m["user"] for m in found], ["alice"])
        feed = await self.get("/api/admin/feed?kinds=chat")
        self.assertEqual([i["message"]["text"] for i in feed], ["hello everyone"])
        feed = await self.get("/api/admin/feed?kinds=chat&private=1")
        self.assertEqual(len(feed), 2)

    async def test_overview_shows_who_is_online_and_where(self):
        await self.setUp_people()
        b = await self.ws(self.tb)
        guest = await self.ws()
        game = await self.start_game(await self.ws(self.ta), b, "bob")
        overview = await self.get("/api/admin/overview")
        names = {p["name"] for p in overview["online"]}
        self.assertEqual(names, {"alice", "bob"})
        bob = next(p for p in overview["online"] if p["name"] == "bob")
        self.assertEqual(bob["connections"][0]["ip"], "127.0.0.1")
        self.assertIn(game["id"], bob["connections"][0]["games"])
        self.assertEqual(len(overview["guests"]), 1)
        self.assertEqual(overview["counts"]["games"], 1)
        self.assertEqual([g["id"] for g in overview["live"]], [game["id"]])
        del guest

    async def test_people_list_filters_and_dossier_games(self):
        await self.setUp_people()
        a, b = await self.ws(self.ta), await self.ws(self.tb)
        game = await self.start_game(a, b, "bob")
        await self.play(game["id"], [a, b], ["f2f3", "e7e5", "g2g4", "d8h4"])
        online = await self.get("/api/admin/people?filter=online")
        self.assertEqual(sorted(p["name"] for p in online["people"]), ["alice", "bob"])
        banned = await self.get("/api/admin/people?filter=banned")
        self.assertEqual(banned["total"], 0)
        dossier = await self.get("/api/admin/people/bob")
        self.assertEqual([g["id"] for g in dossier["games"]], [game["id"]])
        self.assertEqual(dossier["stats"]["games"], 1)

    async def test_ban_notes_kick_and_audit(self):
        await self.setUp_people()
        res = await http(self.port, "POST", "/api/admin/users/bob", {"disabled": True, "reason": "spam"}, token=self.ta)
        self.assertEqual(res.status, 200)
        dossier = await self.get("/api/admin/people/bob")
        self.assertTrue(dossier["user"]["banned"])
        self.assertEqual(dossier["user"]["bannedReason"], "spam")
        self.assertEqual(dossier["events"][0]["kind"], "ban")
        self.assertEqual(dossier["events"][0]["data"], {"by": "alice", "reason": "spam"})
        listed = await self.get("/api/admin/people?filter=banned")
        self.assertEqual([p["name"] for p in listed["people"]], ["bob"])
        await http(self.port, "POST", "/api/admin/users/bob", {"disabled": False}, token=self.ta)
        self.assertFalse((await self.get("/api/admin/people/bob"))["user"]["banned"])
        # notes
        res = await http(self.port, "POST", "/api/admin/people/bob/notes", {"text": "  watch him  "}, token=self.ta)
        self.assertEqual(res.status, 201)
        note = res.json()
        self.assertEqual(note["text"], "watch him")
        self.assertEqual((await http(self.port, "POST", "/api/admin/people/bob/notes", {"text": " "},
                                     token=self.ta)).status, 400)
        self.assertEqual([n["text"] for n in (await self.get("/api/admin/people/bob"))["notes"]], ["watch him"])
        self.assertEqual((await http(self.port, "DELETE", f"/api/admin/people/bob/notes/{note['id']}",
                                     token=self.ta)).status, 200)
        # kick: sessions are gone, the account is not banned
        res = await http(self.port, "POST", "/api/login", {"username": "bob", "password": "secret1"})
        token = res.json()["token"]
        self.assertEqual((await http(self.port, "POST", "/api/admin/people/bob/kick", {}, token=self.ta)).status, 200)
        self.assertIsNone((await http(self.port, "GET", "/api/me", token=token)).json()["user"])
        self.assertEqual((await http(self.port, "POST", "/api/admin/people/alice/kick", {}, token=self.ta)).status, 400)
        actions = [a["action"] for a in await self.get("/api/admin/audit")]
        self.assertEqual(actions[:2], ["kick", "note_delete"])
        self.assertEqual({"ban", "unban", "note", "kick"} - set(actions), set())
        # one session can be revoked on its own
        token = (await http(self.port, "POST", "/api/login", {"username": "bob", "password": "secret1"})).json()["token"]
        sessions = (await self.get("/api/admin/people/bob"))["sessions"]
        self.assertEqual(len(sessions), 1)
        self.assertEqual((await http(self.port, "DELETE", f"/api/admin/sessions/{sessions[0]['id']}",
                                     token=self.ta)).status, 200)
        self.assertIsNone((await http(self.port, "GET", "/api/me", token=token)).json()["user"])
        self.assertEqual((await http(self.port, "DELETE", "/api/admin/sessions/99999", token=self.ta)).status, 404)

    async def test_profile_changes_and_tokens_are_logged(self):
        await self.setUp_people()
        await http(self.port, "POST", "/api/account/profile", {"bio": "chess fan"}, token=self.tb)
        await http(self.port, "POST", "/api/tokens", {"name": "my bot"}, token=self.tb)
        events = (await self.get("/api/admin/people/bob"))["events"]
        by_kind = {e["kind"]: e for e in events}
        self.assertEqual(by_kind["profile"]["data"], {"bio": "chess fan", "was": ""})
        self.assertEqual(by_kind["token_create"]["data"], {"name": "my bot"})


class AnnouncementsTest(ServerTestCase):
    async def test_shown_once_and_only_to_older_accounts(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        post = lambda body, token=ta: http(self.port, "POST", "/api/admin/announcements", body, token=token)
        self.assertEqual((await post({"texts": {"en": "Hi"}}, tb)).status, 403)
        self.assertEqual((await post({"texts": {"en": "  ", "sr": ""}})).status, 400)
        guest = await self.ws()
        bob = await self.ws(tb)
        await asyncio.sleep(0.02)
        res = await post({"texts": {"en": " Maintenance at 22:00 ", "ru": "Работы в 22:00", "de": "ignored"},
                          "level": "warning", "hours": 2})
        self.assertEqual(res.status, 201, res.text)
        item = res.json()
        self.assertEqual(item["texts"], {"en": "Maintenance at 22:00", "ru": "Работы в 22:00"})
        self.assertEqual((item["level"], item["seen"], item["audience"]), ("warning", 0, 2))
        self.assertGreater(item["expiresAt"], item["createdAt"])
        # people who are online get it at once; a guest does not
        pushed = await bob.expect("announcements")
        self.assertEqual([a["id"] for a in pushed["items"]], [item["id"]])
        self.assertFalse([m for m in guest.inbox if m.get("t") == "announcements"])
        # an account made after the announcement never sees it
        tc, _ = await self.register("carol")
        late = await self.ws(tc, welcome=False)
        self.assertEqual((await late.expect("welcome"))["announcements"], [])
        # bob opens the site again: still unseen, so it is there; after "seen" it is gone for good
        again = await self.ws(tb, welcome=False)
        self.assertEqual([a["id"] for a in (await again.expect("welcome"))["announcements"]], [item["id"]])
        self.assertEqual((await http(self.port, "POST", f"/api/announcements/{item['id']}/seen", {}, token=tb)).status, 200)
        third = await self.ws(tb, welcome=False)
        self.assertEqual((await third.expect("welcome"))["announcements"], [])
        self.assertEqual((await http(self.port, "POST", f"/api/announcements/{item['id']}/seen", {})).status, 401)
        listed = (await http(self.port, "GET", "/api/admin/announcements", token=ta)).json()
        self.assertEqual((listed[0]["seen"], listed[0]["audience"]), (1, 2))
        # alice has not seen it: switching off takes it away, with a push
        alice = await self.ws(ta)
        res = await http(self.port, "POST", f"/api/admin/announcements/{item['id']}", {"active": False}, token=ta)
        self.assertFalse(res.json()["active"])
        self.assertEqual((await alice.expect("announcements", pred=lambda m: not m["items"]))["items"], [])

    async def test_limit_delete_and_audit(self):
        ta, _ = await self.register("alice")
        post = lambda body: http(self.port, "POST", "/api/admin/announcements", body, token=ta)
        ids = [(await post({"texts": {"en": f"n{i}"}})).json()["id"] for i in range(5)]
        self.assertEqual((await post({"texts": {"en": "one too many"}})).status, 400)
        self.assertEqual((await http(self.port, "DELETE", f"/api/admin/announcements/{ids[0]}", token=ta)).status, 200)
        self.assertEqual((await http(self.port, "DELETE", "/api/admin/announcements/9999", token=ta)).status, 404)
        actions = [a["action"] for a in (await http(self.port, "GET", "/api/admin/audit", token=ta)).json()]
        self.assertIn("announce", actions)
        self.assertIn("announce_delete", actions)

    async def test_expired_announcements_are_not_shown(self):
        ta, alice = await self.register("alice")
        self.server.db.add_announcement("alice", {"en": "old"}, "info", 1.0)
        late = await self.ws(ta, welcome=False)
        self.assertEqual((await late.expect("welcome"))["announcements"], [])
        listed = (await http(self.port, "GET", "/api/admin/announcements", token=ta)).json()
        self.assertTrue(listed[0]["expired"])


if __name__ == "__main__":
    unittest.main()
