"""HTTP side: 127.0.0.1 only. Any error -> 200 with an empty body."""

from __future__ import annotations

import asyncio
import json
import logging

from aiohttp import web

from .core import Bridge

log = logging.getLogger("pipbridge.server")

HOST = "127.0.0.1"
PORT = 8770
MAX_BODY = 1 << 20  # tool_input can be large (Write content)


def _empty() -> web.Response:
    return web.Response(status=200, body=b"")


def make_app(bridge: Bridge) -> web.Application:
    app = web.Application(client_max_size=MAX_BODY * 4)

    async def permission(request: web.Request) -> web.Response:
        try:
            raw = await request.read()
            payload = json.loads(raw.decode("utf-8")) if raw else None
        except Exception as e:  # noqa: BLE001
            log.warning("bad request body: %s", e)
            return _empty()
        try:
            out = await bridge.handle(payload)
        except asyncio.CancelledError:
            log.info("hook request went away")
            raise
        except Exception:  # noqa: BLE001
            log.exception("handle failed")
            return _empty()
        if out is None:
            return _empty()
        return web.Response(
            status=200, body=json.dumps(out, ensure_ascii=False).encode("utf-8"),
            content_type="application/json",
        )

    async def status(request: web.Request) -> web.Response:
        try:
            return web.json_response(bridge.status(), dumps=lambda o: json.dumps(o, ensure_ascii=False))
        except Exception:  # noqa: BLE001
            log.exception("status failed")
            return _empty()

    @web.middleware
    async def never_fail(request: web.Request, handler):
        try:
            return await handler(request)
        except web.HTTPException:  # 404, 405, 413...: still "no decision"
            return _empty()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("unexpected error")
            return _empty()

    app.middlewares.append(never_fail)
    app.router.add_post("/permission", permission)
    app.router.add_get("/status", status)
    return app


async def start_server(bridge: Bridge, host: str = HOST, port: int = PORT) -> web.AppRunner:
    # handler_cancellation: when curl/Claude Code goes away, the waiting
    # handler is cancelled, so core sends "cancel" to Pip.
    runner = web.AppRunner(make_app(bridge), handler_cancellation=True, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    log.info("http on %s:%d", host, port)
    return runner
