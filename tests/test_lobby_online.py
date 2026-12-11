"""The lobby tells how many people (not bots) are online, so the search can say when it is lonely."""

import asyncio

from tests.helpers import http
from tests.test_server import ServerTestCase


class PeopleOnlineTest(ServerTestCase):
    async def test_people_online_leaves_out_bots_and_counts_each_person_once(self):
        ta, _ = await self.register("alice")
        tb, _ = await self.register("bob")
        tbot, _ = await self.register("engine")
        await http(self.port, "POST", "/api/account/bot", {}, token=tbot)
        a = await self.ws(ta)
        snap = await a.request({"t": "subscribe", "room": "lobby"})
        self.assertEqual(snap["people"], 1)
        await self.ws(ta)            # a second tab is still one person
        await self.ws(tbot)          # a bot is not a person to play
        await self.ws()              # nor is a visitor who has not signed in
        self.assertEqual(self.server._lobby_snapshot()["people"], 1)
        b = await self.ws(tb)
        self.assertEqual(self.server._lobby_snapshot()["people"], 2)
        await b.close()
        self.clients.remove(b)
        for _ in range(50):
            if self.server._lobby_snapshot()["people"] == 1:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(self.server._lobby_snapshot()["people"], 1)
        self.assertEqual((await http(self.port, "GET", "/api/lobby")).json()["people"], 1)
