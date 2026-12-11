"""Reports, messages to the administrators and password resets through an administrator."""

import time
import unittest

from chesslab.server import support
from chesslab.server.db import MIGRATIONS
from tests.helpers import http
from tests.test_server import ServerTestCase


class SupportTestCase(ServerTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.admin, _ = await self.register("boss")        # the first account is the administrator
        self.alice, self.alice_user = await self.register("alice")
        self.bob, _ = await self.register("bob")

    async def post(self, path, body=None, token=None, headers=None):
        return await http(self.port, "POST", path, body if body is not None else {}, token=token, headers=headers)

    async def get(self, path, token=None):
        return await http(self.port, "GET", path, token=token)

    def audit_actions(self, target=None):
        return [a["action"] for a in self.server.db.audit(target)]


class ReportTest(SupportTestCase):
    async def finished_game(self):
        a, b = await self.ws(self.alice), await self.ws(self.bob)
        game = await self.start_game(a, b, "bob")
        await a.send({"t": "resign", "game": game["id"]})
        await self.game_end(a, game["id"])
        return game["id"]

    async def test_report_and_resolve(self):
        game_id = await self.finished_game()
        res = await self.post("/api/reports", {"user": "bob", "game": game_id, "reason": "engine",
                                               "text": "слишком точно\x00" + "x" * 900}, self.alice)
        self.assertEqual(res.status, 201, res.text)
        res = await self.post("/api/reports", {"user": "bob", "game": game_id, "reason": "abuse"}, self.alice)
        self.assertEqual(res.status, 409)           # one open report per game

        self.assertEqual((await self.get("/api/admin/reports", self.alice)).status, 403)
        data = (await self.get("/api/admin/reports", self.admin)).json()
        self.assertEqual(data["open"], 1)
        report = data["reports"][0]
        self.assertEqual((report["reporter"], report["user"], report["game"], report["reason"]),
                         ("alice", "bob", game_id, "engine"))
        self.assertEqual(len(report["text"]), support.REPORT_TEXT_MAX)
        self.assertNotIn("\x00", report["text"])

        self.assertEqual((await self.post(f"/api/admin/reports/{report['id']}/resolve", {}, self.alice)).status, 403)
        res = await self.post(f"/api/admin/reports/{report['id']}/resolve", {"note": "проверил"}, self.admin)
        self.assertEqual(res.json()["status"], "resolved")
        self.assertEqual(res.json()["resolvedBy"], "boss")
        self.assertIn("report_resolve", self.audit_actions("bob"))
        self.assertEqual((await self.get("/api/admin/reports", self.admin)).json()["open"], 0)

        dossier = (await self.get("/api/admin/people/bob", self.admin)).json()
        self.assertEqual(dossier["support"]["reports"][0]["id"], report["id"])
        # Once resolved, the same game can be reported again.
        self.assertEqual((await self.post("/api/reports", {"user": "bob", "game": game_id, "reason": "abuse"},
                                          self.alice)).status, 201)

    async def test_report_checks(self):
        game_id = await self.finished_game()
        carol, _ = await self.register("carol")
        bad = [
            ({"user": "bob", "reason": "nonsense"}, 400),
            ({"user": "alice", "reason": "other"}, 400),          # not yourself
            ({"user": "nobody", "reason": "other"}, 404),
            ({"user": "carol", "game": game_id, "reason": "other"}, 400),   # carol did not play it
            ({"user": "bob", "game": "nogame", "reason": "other"}, 404),
        ]
        for body, status in bad:
            with self.subTest(body):
                self.assertEqual((await self.post("/api/reports", body, self.alice)).status, status)
        self.assertEqual((await self.post("/api/reports", {"user": "bob", "reason": "other"})).status, 401)
        # a spectator can report a player of the game
        self.assertEqual((await self.post("/api/reports", {"user": "bob", "game": game_id, "reason": "unfair"},
                                          carol)).status, 201)

    async def test_daily_limit(self):
        names = []
        for i in range(support.REPORTS_PER_DAY + 1):
            names.append(f"p{i}")
            await self.register(f"p{i}")
        for name in names[:support.REPORTS_PER_DAY]:
            self.assertEqual((await self.post("/api/reports", {"user": name, "reason": "other"}, self.alice)).status, 201)
        res = await self.post("/api/reports", {"user": names[-1], "reason": "other"}, self.alice)
        self.assertEqual(res.status, 429)


class TicketTest(SupportTestCase):
    async def test_conversation(self):
        res = await self.post("/api/support/tickets", {"text": "Как сменить имя?"}, self.alice)
        self.assertEqual(res.status, 201, res.text)
        ticket = res.json()
        self.assertEqual(ticket["messages"][0]["text"], "Как сменить имя?")

        inbox = (await self.get("/api/admin/support", self.admin)).json()
        self.assertEqual(inbox["open"], 1)
        self.assertEqual(inbox["tickets"][0]["user"], "alice")
        self.assertTrue(inbox["tickets"][0]["waiting"])

        ws = await self.ws(self.alice)
        res = await self.post(f"/api/admin/support/{ticket['id']}/messages", {"text": "Никак, имя постоянное."}, self.admin)
        self.assertEqual(res.status, 200, res.text)
        note = await ws.expect("supportReply")
        self.assertEqual(note["ticket"], ticket["id"])

        mine = (await self.get("/api/support/tickets", self.alice)).json()
        self.assertTrue(mine[0]["unread"])
        thread = (await self.get(f"/api/support/tickets/{ticket['id']}", self.alice)).json()
        self.assertEqual([m["admin"] for m in thread["messages"]], [False, True])
        self.assertIsNone(thread["messages"][1]["author"])     # who answered is not shown
        self.assertFalse((await self.get("/api/support/tickets", self.alice)).json()[0]["unread"])

        res = await self.post(f"/api/admin/support/{ticket['id']}/status", {"status": "closed"}, self.admin)
        self.assertEqual(res.json()["status"], "closed")
        res = await self.post(f"/api/support/tickets/{ticket['id']}/messages", {"text": "Спасибо!"}, self.alice)
        self.assertEqual(res.json()["status"], "open")
        self.assertEqual(len(res.json()["messages"]), 3)
        self.assertEqual((await self.post(f"/api/support/tickets/{ticket['id']}/close", {}, self.alice)).status, 200)
        self.assertEqual((await self.get("/api/admin/support?status=closed", self.admin)).json()["closed"], 1)
        actions = self.audit_actions("alice")
        self.assertIn("support_reply", actions)
        self.assertIn("support_close", actions)

    async def test_privacy_and_access(self):
        ticket = (await self.post("/api/support/tickets", {"text": "Вопрос"}, self.alice)).json()
        tid = ticket["id"]
        self.assertEqual((await self.get(f"/api/support/tickets/{tid}", self.bob)).status, 404)
        self.assertEqual((await self.post(f"/api/support/tickets/{tid}/messages", {"text": "hi"}, self.bob)).status, 404)
        self.assertEqual((await self.post(f"/api/support/tickets/{tid}/close", {}, self.bob)).status, 404)
        self.assertEqual((await self.get("/api/support/tickets", self.bob)).json(), [])
        self.assertEqual((await self.get(f"/api/admin/support/{tid}", self.bob)).status, 403)
        self.assertEqual((await self.get("/api/admin/support", self.bob)).status, 403)
        self.assertEqual((await self.post(f"/api/admin/support/{tid}/messages", {"text": "x"}, self.bob)).status, 403)
        self.assertEqual((await self.post("/api/support/tickets", {"text": "x"})).status, 401)

    async def test_limits(self):
        self.assertEqual((await self.post("/api/support/tickets", {"text": "  "}, self.alice)).status, 400)
        too_long = "я" * (support.TICKET_TEXT_MAX + 1)
        self.assertEqual((await self.post("/api/support/tickets", {"text": too_long}, self.alice)).status, 400)
        ids = []
        for i in range(support.OPEN_TICKETS_MAX):
            ids.append((await self.post("/api/support/tickets", {"text": f"вопрос {i}"}, self.alice)).json()["id"])
        self.assertEqual((await self.post("/api/support/tickets", {"text": "ещё"}, self.alice)).status, 429)
        sent = support.OPEN_TICKETS_MAX
        while sent < support.TICKET_MESSAGES_PER_DAY:
            res = await self.post(f"/api/support/tickets/{ids[0]}/messages", {"text": "и ещё"}, self.alice)
            self.assertEqual(res.status, 200)
            sent += 1
        res = await self.post(f"/api/support/tickets/{ids[0]}/messages", {"text": "и ещё"}, self.alice)
        self.assertEqual(res.status, 429)


class PasswordResetTest(SupportTestCase):
    async def request_reset(self, name, contact="telegram @alice", headers=None):
        return await self.post("/api/support/password-reset", {"username": name, "contact": contact}, headers=headers)

    async def make_link(self, name="alice", ticket=None):
        res = await self.post(f"/api/admin/users/{name}/password-reset", {"ticket": ticket} if ticket else {}, self.admin)
        return res

    async def test_request_does_not_tell_whether_the_name_exists(self):
        real = await self.request_reset("alice")
        fake = await self.request_reset("nobody-here")
        self.assertEqual((real.status, real.body), (fake.status, fake.body))
        self.assertEqual(real.status, 201)
        inbox = (await self.get("/api/admin/support", self.admin)).json()["tickets"]
        states = {t["username"]: t["account"] for t in inbox}
        self.assertEqual(states, {"alice": "ok", "nobody-here": "missing"})
        self.assertTrue(all(t["kind"] == "password_reset" and t["contact"] == "telegram @alice" for t in inbox))
        # a second request for the same name joins the open ticket
        await self.request_reset("ALICE", "почта alice@example.org")
        inbox = (await self.get("/api/admin/support", self.admin)).json()["tickets"]
        self.assertEqual(len(inbox), 2)
        alice_ticket = next(t for t in inbox if t["username"] == "alice")
        self.assertEqual(alice_ticket["contact"], "почта alice@example.org")
        self.assertEqual((await self.request_reset("", "x")).status, 400)
        # nobody signed in can read these tickets
        self.assertEqual((await self.get("/api/support/tickets", self.alice)).json(), [])

    async def test_request_limit(self):
        # Without a device cookie or a real address everyone shares one bucket with a larger allowance.
        for i in range(support.RESET_REQUESTS_ANONYMOUS):
            self.assertEqual((await self.request_reset(f"name{i}")).status, 201)
        self.assertEqual((await self.request_reset("one-more")).status, 429)

    async def test_link_resets_password_once(self):
        await self.request_reset("alice")
        ticket = (await self.get("/api/admin/support", self.admin)).json()["tickets"][0]
        self.assertEqual((await self.post("/api/admin/users/alice/password-reset", {}, self.alice)).status, 403)
        res = await self.make_link(ticket=ticket["id"])
        self.assertEqual(res.status, 201, res.text)
        token = res.json()["path"].rsplit("/", 1)[1]
        self.assertTrue(res.json()["path"].startswith("/#/reset/"))
        # only a hash is stored
        stored = self.server.db._all("SELECT token_hash FROM password_resets")
        self.assertNotIn(token, [r[0] for r in stored])

        ws = await self.ws(self.alice)
        api_token = (await self.post("/api/tokens", {"name": "script"}, self.alice)).json()["token"]
        self.server._login_failures["alice"].extend([time.time()] * 30)   # locked out by failed logins

        check = await self.post("/api/password-reset/check", {"token": token})
        self.assertEqual(check.json(), {"user": "alice"})
        self.assertEqual((await self.post("/api/password-reset", {"token": token, "password": "123"})).status, 400)
        res = await self.post("/api/password-reset", {"token": token, "password": "new-secret"})
        self.assertEqual(res.status, 200, res.text)
        self.assertEqual(res.json()["user"]["name"], "alice")

        # every old session and token is gone, the socket closed
        self.assertEqual((await self.get("/api/support/tickets", self.alice)).status, 401)
        self.assertEqual((await self.get("/api/support/tickets", api_token)).status, 401)
        await ws._reader
        # the lockout is cleared and the new password works, the old one does not
        login = await self.post("/api/login", {"username": "alice", "password": "new-secret"})
        self.assertEqual(login.status, 200, login.text)
        self.assertEqual((await self.post("/api/login", {"username": "alice", "password": "secret1"})).status, 401)
        # single use
        self.assertEqual((await self.post("/api/password-reset", {"token": token, "password": "other-pass"})).status, 404)
        self.assertEqual((await self.post("/api/password-reset/check", {"token": token})).status, 404)

        actions = self.audit_actions("alice")
        self.assertIn("password_reset_link", actions)
        self.assertIn("password_reset_used", actions)
        admin_ticket = (await self.get(f"/api/admin/support/{ticket['id']}", self.admin)).json()
        self.assertEqual(admin_ticket["status"], "closed")
        self.assertTrue(admin_ticket["links"][0]["usedAt"])
        dossier = (await self.get("/api/admin/people/alice", self.admin)).json()
        self.assertTrue(dossier["support"]["links"][0]["usedAt"])
        self.assertIn("password_reset", [e["kind"] for e in dossier["events"]])

    async def test_expiry_and_newest_link_only(self):
        first = (await self.make_link()).json()["path"].rsplit("/", 1)[1]
        second = (await self.make_link()).json()["path"].rsplit("/", 1)[1]
        self.assertEqual((await self.post("/api/password-reset/check", {"token": first})).status, 404)
        self.assertEqual((await self.post("/api/password-reset/check", {"token": second})).status, 200)
        self.server.db.conn.execute("UPDATE password_resets SET expires_at = ?", (time.time() - 1,))
        self.assertEqual((await self.post("/api/password-reset", {"token": second, "password": "new-secret"})).status, 404)
        self.assertEqual((await self.post("/api/password-reset/check", {"token": "x" * 43})).status, 404)

    async def test_disabled_accounts_and_bots(self):
        link = (await self.make_link()).json()["path"].rsplit("/", 1)[1]
        await self.post("/api/admin/users/alice", {"disabled": True}, self.admin)
        self.assertEqual((await self.post("/api/password-reset", {"token": link, "password": "new-secret"})).status, 404)
        self.assertEqual((await self.make_link()).status, 400)
        bot = self.server.db.list_bots()[0]["username"]
        self.assertEqual((await self.make_link(bot)).status, 400)
        self.assertEqual((await self.make_link("nobody")).status, 404)


class MigrationTest(unittest.TestCase):
    def test_tables_exist(self):
        from chesslab.server.db import Database
        db = Database(":memory:")
        self.assertEqual(db.conn.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS))
        for table in ("reports", "tickets", "ticket_messages", "password_resets"):
            db.conn.execute(f"SELECT * FROM {table}")


if __name__ == "__main__":
    unittest.main()
