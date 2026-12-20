import asyncio
import json
import time

from aiohttp.test_utils import TestClient, TestServer

from pipbridge.core import Bridge
from pipbridge.server import make_app
from pipbridge.transport import FakeTransport

REQ = {
    "session_id": "s",
    "cwd": "/tmp/proj",
    "hook_event_name": "PermissionRequest",
    "tool_name": "Bash",
    "tool_input": {"command": "ls"},
}


async def client_for(bridge):
    c = TestClient(TestServer(make_app(bridge)))
    await c.start_server()
    return c


def test_no_device_empty_fast():
    async def go():
        b = Bridge(FakeTransport())
        c = await client_for(b)
        await c.post("/permission", data=json.dumps(REQ))  # warm-up
        t0 = time.perf_counter()
        r = await c.post("/permission", data=json.dumps(REQ))
        body = await r.read()
        dt = time.perf_counter() - t0
        assert r.status == 200 and body == b""
        assert dt < 0.05, dt
        await c.close()

    asyncio.run(go())


def test_garbage_and_unknown_paths_empty_200():
    async def go():
        b = Bridge(FakeTransport())
        c = await client_for(b)
        for path, data in (("/permission", b"{not json"), ("/permission", b""), ("/nope", b"x")):
            r = await c.post(path, data=data)
            assert r.status == 200 and await r.read() == b""
        r = await c.get("/permission")
        assert r.status == 200 and await r.read() == b""
        await c.close()

    asyncio.run(go())


def test_allow_via_http_and_status():
    async def go():
        t = FakeTransport()
        b = Bridge(t)
        t.connect()
        t.inject("@hello\t1\t1.0\t1")
        t.auto_reply = lambda line: "@ans\t1\tallow" if line.startswith("ask\t1\t") else None
        c = await client_for(b)
        r = await c.post("/permission", data=json.dumps(REQ))
        out = json.loads(await r.read())
        assert out["hookSpecificOutput"]["decision"]["behavior"] == "allow"
        st = await (await c.get("/status")).json()
        assert st["connected"] is True and st["mode"] == 1 and st["pending"] == 0
        assert st["last"][0]["result"] == "allow"
        await c.close()

    asyncio.run(go())


def test_handler_exception_is_empty():
    async def go():
        class Boom(Bridge):
            async def handle(self, payload):
                raise RuntimeError("x")

        c = await client_for(Boom(FakeTransport()))
        r = await c.post("/permission", data=json.dumps(REQ))
        assert r.status == 200 and await r.read() == b""
        await c.close()

    asyncio.run(go())
