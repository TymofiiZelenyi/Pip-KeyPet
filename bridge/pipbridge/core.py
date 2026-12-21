"""Bridge logic: Claude Code permission requests <-> Pip answers.

Independent of BLE: talks to a `Transport`. Every failure path resolves to
None ("no decision"), which the server turns into an empty 200 response.
"""

from __future__ import annotations

import asyncio
import collections
import logging
import time
from dataclasses import dataclass, field
from typing import Optional

from . import proto
from .transport import Transport

log = logging.getLogger("pipbridge.core")

SKIP_TOOLS = {"AskUserQuestion", "ExitPlanMode"}
DENY_MESSAGE = "Отклонено на брелоке Pip"


def decision_json(behavior: str) -> dict:
    decision: dict = {"behavior": behavior}
    if behavior == "deny":
        decision["message"] = DENY_MESSAGE
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}


@dataclass
class Request:
    rid: int
    tool: str
    proj: str
    summary: str
    future: asyncio.Future
    sent: bool = False
    created: float = field(default_factory=time.monotonic)


class Bridge:
    def __init__(
        self,
        transport: Transport,
        *,
        answer_timeout: float = 60.0,
        ping_interval: float = 30.0,
        pong_timeout: float = 10.0,
        max_on_pip: int = 4,
    ) -> None:
        self.t = transport
        self.answer_timeout = answer_timeout
        self.ping_interval = ping_interval
        self.pong_timeout = pong_timeout
        self.max_on_pip = max_on_pip

        self.mode: Optional[int] = None  # None until @hello / @mode
        self.fw: Optional[str] = None
        self.pending: "collections.OrderedDict[int, Request]" = collections.OrderedDict()
        self.last: collections.deque = collections.deque(maxlen=10)
        self._rid = 0
        self._send_lock = asyncio.Lock()
        self._pong = asyncio.Event()
        self._tasks: set[asyncio.Task] = set()
        self._ping_task: Optional[asyncio.Task] = None

        self.t.on_line = self._on_line
        self.t.on_state = self._on_state

    # --- lifecycle --------------------------------------------------------

    async def start(self) -> None:
        if self.t.connected:
            self._on_state(True)
        await self.t.start()
        self._ping_task = asyncio.create_task(self._ping_loop())

    async def stop(self) -> None:
        if self._ping_task:
            self._ping_task.cancel()
        for req in list(self.pending.values()):
            self._resolve(req, None)
        await self.t.stop()

    @property
    def available(self) -> bool:
        return bool(self.t.connected and self.mode == 1)

    def status(self) -> dict:
        return {
            "connected": bool(self.t.connected),
            "mode": self.mode,
            "fw": self.fw,
            "device": self.t.info or None,
            "pending": len(self.pending),
            "on_pip": sum(1 for r in self.pending.values() if r.sent),
            "last": list(self.last),
        }

    # --- hook entry point -------------------------------------------------

    async def handle(self, payload: object) -> Optional[dict]:
        """Return the hook output dict, or None for "no decision"."""
        if not isinstance(payload, dict):
            return None
        tool = str(payload.get("tool_name") or "")
        event = payload.get("hook_event_name")
        if event not in (None, "PermissionRequest") or not tool:
            return None
        if tool in SKIP_TOOLS:
            log.info("skip %s (needs the normal dialog)", tool)
            return None
        if not self.available:
            log.info("pass %s: pip %s", tool, "offline" if not self.t.connected else f"mode={self.mode}")
            return None

        self._rid += 1
        loop = asyncio.get_running_loop()
        req = Request(
            rid=self._rid,
            tool=proto.tool_label(tool),
            proj=proto.project_name(payload.get("cwd")),
            summary=proto.summarize(tool, payload.get("tool_input")),
            future=loop.create_future(),
        )
        self.pending[req.rid] = req
        log.info("request rid=%d tool=%s", req.rid, tool)
        result: Optional[str] = None
        why = "?"
        try:
            await self._pump()
            try:
                result = await asyncio.wait_for(asyncio.shield(req.future), self.answer_timeout)
                why = result or "dropped"
            except asyncio.TimeoutError:
                why = "timeout"
            except asyncio.CancelledError:
                why = "gone"
                raise
        finally:
            self.pending.pop(req.rid, None)
            if not req.future.done():
                req.future.set_result(None)
            if why in ("timeout", "gone") and req.sent and self.t.connected:
                self._spawn(self._send(proto.encode_line("cancel", req.rid)))
            self.last.appendleft(
                {"rid": req.rid, "tool": tool, "result": why, "at": time.strftime("%H:%M:%S")}
            )
            log.info("result rid=%d tool=%s -> %s", req.rid, tool, why)
            self._spawn(self._pump())

        if result in ("allow", "deny"):
            return decision_json(result)
        return None

    # --- internals --------------------------------------------------------

    def _spawn(self, coro) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _resolve(self, req: Request, value: Optional[str]) -> None:
        if not req.future.done():
            req.future.set_result(value)

    async def _send(self, line: str) -> bool:
        async with self._send_lock:
            if not self.t.connected:
                return False
            try:
                await self.t.send(line)
                log.debug("-> %s", line.rstrip("\n")[:80] if not line.startswith("ask\t") else line.split("\t")[:2])
                return True
            except Exception as e:  # noqa: BLE001
                log.warning("send failed: %s", e)
                return False

    async def _pump(self) -> None:
        """Send waiting requests to Pip, at most `max_on_pip` at a time."""
        if not self.available:
            return
        on_pip = sum(1 for r in self.pending.values() if r.sent)
        for req in list(self.pending.values()):
            if on_pip >= self.max_on_pip:
                break
            if req.sent or req.future.done():
                continue
            req.sent = True
            ok = await self._send(proto.ask_line(req.rid, req.proj, req.tool, req.summary))
            if ok:
                log.info("-> ask rid=%d tool=%s", req.rid, req.tool)
                on_pip += 1
            else:
                self._resolve(req, None)

    def _on_state(self, up: bool) -> None:
        self.mode = None
        self.fw = None
        if up:
            log.info("link up %s", self.t.info or "")
            self._spawn(self._send(proto.encode_line("hello", proto.PROTO_VERSION)))
        else:
            log.info("link down")
            for req in list(self.pending.values()):
                self._resolve(req, None)

    def _set_mode(self, mode: Optional[int]) -> None:
        old = self.mode
        self.mode = mode
        if mode != old:
            log.info("pip mode %s", mode)
        if mode == 1:
            self._spawn(self._pump())
        else:
            for req in list(self.pending.values()):
                self._resolve(req, None)

    def _on_line(self, line: str) -> None:
        f = proto.parse_line(line)
        if not f:
            return
        cmd = f[0]
        if cmd == "@hello":
            self.fw = f[2] if len(f) > 2 else None
            mode = _int(f[3]) if len(f) > 3 else None
            log.info("<- @hello proto=%s fw=%s mode=%s", f[1] if len(f) > 1 else "?", self.fw, mode)
            self._set_mode(mode if mode in (0, 1) else None)
        elif cmd == "@mode":
            mode = _int(f[1]) if len(f) > 1 else None
            log.info("<- @mode %s", mode)
            self._set_mode(mode if mode in (0, 1) else None)
        elif cmd == "@seen":
            log.info("<- @seen %s", f[1] if len(f) > 1 else "?")
        elif cmd == "@ans":
            rid = _int(f[1]) if len(f) > 1 else None
            ans = f[2] if len(f) > 2 else ""
            req = self.pending.get(rid) if rid is not None else None
            if req is None or ans not in ("allow", "deny"):
                log.info("<- @ans %s %s ignored", rid, ans)
                return
            log.info("<- @ans rid=%d %s", rid, ans)
            self._resolve(req, ans)
        elif cmd == "@pong":
            self._pong.set()
        # anything else is ignored

    async def _ping_loop(self) -> None:
        while True:
            await asyncio.sleep(self.ping_interval)
            if not self.t.connected:
                continue
            if self.mode is None:
                await self._send(proto.encode_line("hello", proto.PROTO_VERSION))
            self._pong.clear()
            if not await self._send(proto.encode_line("ping")):
                continue
            try:
                await asyncio.wait_for(self._pong.wait(), self.pong_timeout)
            except asyncio.TimeoutError:
                log.warning("no @pong in %.0f s: dropping the link", self.pong_timeout)
                try:
                    await self.t.drop()
                except Exception as e:  # noqa: BLE001
                    log.warning("drop failed: %s", e)


def _int(s: str) -> Optional[int]:
    try:
        return int(s)
    except (TypeError, ValueError):
        return None
