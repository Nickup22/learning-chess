import asyncio
import os
import tempfile
import unittest

from chesslab.net.http import HttpError, HttpServer, Response, Router, StaticFiles
from chesslab.net.websocket import accept_key, connect
from tests.helpers import http


class RouterTest(unittest.TestCase):
    def test_match(self):
        router = Router()

        async def handler(req):
            return Response("x")

        router.add("GET", "/api/users/{name}", handler)
        router.add("GET", "/static/{path:path}", handler)
        self.assertEqual(router.match("GET", "/api/users/bob"), (handler, {"name": "bob"}))
        self.assertEqual(router.match("HEAD", "/api/users/bob")[1], {"name": "bob"})
        self.assertEqual(router.match("GET", "/static/js/app.js")[1], {"path": "js/app.js"})
        with self.assertRaises(HttpError) as cm:
            router.match("GET", "/api/users/bob/extra")
        self.assertEqual(cm.exception.status, 404)
        with self.assertRaises(HttpError) as cm:
            router.match("POST", "/api/users/bob")
        self.assertEqual(cm.exception.status, 405)

    def test_accept_key(self):
        # Example from RFC 6455, section 1.3.
        self.assertEqual(accept_key("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")


class ServerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = os.path.join(self.tmp.name, "static")
        os.makedirs(root)
        with open(os.path.join(root, "a.js"), "w") as fh:
            fh.write("console.log(1)")
        with open(os.path.join(self.tmp.name, "secret.txt"), "w") as fh:
            fh.write("secret")
        static = StaticFiles(root)
        router = Router()

        @router.route("GET", "/hello/{name}")
        async def hello(req):
            return Response.json({"hello": req.params["name"], "q": req.query.get("q")})

        @router.route("POST", "/echo")
        async def echo(req):
            return Response.json(req.json())

        @router.route("GET", "/boom")
        async def boom(req):
            raise RuntimeError("boom")

        @router.route("GET", "/static/{path:path}")
        async def files(req):
            return static.response(req.params["path"], req)

        async def ws_echo(req, ws):
            while True:
                msg = await ws.recv()
                if msg is None:
                    return
                await ws.send(msg)

        self.server = HttpServer(router, ws_echo, max_body=1024, ws_max_message=64 * 1024)
        await self.server.start("127.0.0.1", 0)
        self.port = self.server.port

    async def asyncTearDown(self):
        await self.server.close()
        self.tmp.cleanup()

    async def test_routes(self):
        res = await http(self.port, "GET", "/hello/w%C3%B6rld?q=1")
        self.assertEqual(res.status, 200)
        self.assertEqual(res.json(), {"hello": "wörld", "q": "1"})
        self.assertEqual(res.header("x-content-type-options"), "nosniff")
        self.assertEqual((await http(self.port, "GET", "/nope")).status, 404)
        self.assertEqual((await http(self.port, "DELETE", "/hello/x")).status, 405)
        with self.assertLogs("chesslab.http", "ERROR"):
            res = await http(self.port, "GET", "/boom")
        self.assertEqual(res.status, 500)
        self.assertEqual(res.json()["code"], "internal")

    async def test_json_bodies(self):
        res = await http(self.port, "POST", "/echo", {"a": [1, 2]})
        self.assertEqual(res.json(), {"a": [1, 2]})
        res = await http(self.port, "POST", "/echo", raw=b'{"a": 1}', headers={"Content-Type": "text/plain"})
        self.assertEqual(res.status, 415)
        res = await http(self.port, "POST", "/echo", raw=b"{oops", headers={"Content-Type": "application/json"})
        self.assertEqual(res.status, 400)
        res = await http(self.port, "POST", "/echo", raw=b"x" * 2000, headers={"Content-Type": "application/json"})
        self.assertEqual(res.status, 413)

    async def test_keep_alive(self):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        for name in ("a", "b"):
            writer.write(f"GET /hello/{name} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
            await writer.drain()
            head = await reader.readuntil(b"\r\n\r\n")
            length = int([line for line in head.decode().split("\r\n")
                          if line.lower().startswith("content-length")][0].split(":")[1])
            body = await reader.readexactly(length)
            self.assertIn(name.encode(), body)
        writer.close()

    async def test_static(self):
        res = await http(self.port, "GET", "/static/a.js")
        self.assertEqual(res.status, 200)
        self.assertTrue(res.header("content-type").startswith("text/javascript"))
        etag = res.header("etag")
        res = await http(self.port, "GET", "/static/a.js", headers={"If-None-Match": etag})
        self.assertEqual(res.status, 304)
        for path in ("/static/../secret.txt", "/static/%2e%2e/secret.txt", "/static/..%2fsecret.txt",
                     "/static/missing.js"):
            with self.subTest(path=path):
                self.assertEqual((await http(self.port, "GET", path)).status, 404)

    async def test_websocket_echo(self):
        ws = await connect(f"ws://127.0.0.1:{self.port}/ws")
        await ws.send("привет")
        self.assertEqual(await ws.recv(), "привет")
        await ws.send(b"\x00\x01\x02")
        self.assertEqual(await ws.recv(), b"\x00\x01\x02")
        big = "x" * 70000
        await ws.send_json({"n": 1})
        self.assertEqual(await ws.recv_json(), {"n": 1})
        await ws.ping(b"hi")
        await ws.send(big[:60000])
        self.assertEqual(len(await ws.recv()), 60000)
        await ws.send(big)  # over the server's limit: it must close with 1009
        self.assertIsNone(await ws.recv())
        self.assertTrue(ws.closed)

    async def test_bad_handshake(self):
        res = await http(self.port, "GET", "/ws", headers={"Upgrade": "websocket", "Connection": "Upgrade"})
        self.assertEqual(res.status, 400)


if __name__ == "__main__":
    unittest.main()
