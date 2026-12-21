import asyncio

from pipbridge import proto
from pipbridge.core import DENY_MESSAGE, Bridge
from pipbridge.transport import FakeTransport

REQ = {
    "session_id": "s",
    "cwd": "/Users/me/Pip-KeyPet",
    "hook_event_name": "PermissionRequest",
    "tool_name": "Bash",
    "tool_input": {"command": "rm -rf build"},
}


def run(coro):
    return asyncio.run(coro)


async def make(mode=1, connected=True, **kw):
    t = FakeTransport()
    b = Bridge(t, **kw)
    await b.start()
    if connected:
        t.connect()
        await asyncio.sleep(0)  # hello goes out
        if mode is not None:
            t.inject(f"@hello\t1\t1.2.0\t{mode}")
    return t, b


async def answer_when_asked(t, word, rid_holder=None):
    for _ in range(200):
        asks = [c for c in t.sent_cmds() if c and c[0] == "ask"]
        if asks:
            rid = asks[-1][1]
            if rid_holder is not None:
                rid_holder.append(rid)
            t.inject(f"@seen\t{rid}")
            t.inject(f"@ans\t{rid}\t{word}")
            return
        await asyncio.sleep(0.005)
    raise AssertionError("no ask sent")


def test_hello_sent_on_connect():
    async def go():
        t, b = await make(mode=None)
        assert t.sent[0] == "hello\t1\n"
        assert not b.available
        t.inject("@hello\t1\t1.2.0\t1")
        assert b.available and b.fw == "1.2.0"
        await b.stop()

    run(go())


def test_allow():
    async def go():
        t, b = await make()
        task = asyncio.create_task(b.handle(REQ))
        await answer_when_asked(t, "allow")
        out = await task
        assert out == {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}}
        ask = [c for c in t.sent_cmds() if c[0] == "ask"][0]
        assert ask == ["ask", "1", "Pip-KeyPet", "Bash", "rm -rf build"]
        assert b.last[0]["result"] == "allow"
        await b.stop()

    run(go())


def test_deny():
    async def go():
        t, b = await make()
        task = asyncio.create_task(b.handle(REQ))
        await answer_when_asked(t, "deny")
        out = await task
        d = out["hookSpecificOutput"]["decision"]
        assert d == {"behavior": "deny", "message": DENY_MESSAGE}
        await b.stop()

    run(go())


def test_timeout_sends_cancel():
    async def go():
        t, b = await make(answer_timeout=0.1)
        out = await b.handle(REQ)
        assert out is None
        await asyncio.sleep(0.01)
        assert ["cancel", "1"] in t.sent_cmds()
        assert b.pending == {}
        # late answer for the expired rid is ignored
        t.inject("@ans\t1\tallow")
        await b.stop()

    run(go())


def test_not_connected_is_immediate():
    async def go():
        t, b = await make(connected=False)
        out = await asyncio.wait_for(b.handle(REQ), 0.05)
        assert out is None and t.sent == []
        await b.stop()

    run(go())


def test_mode_0_is_immediate():
    async def go():
        t, b = await make(mode=0)
        out = await asyncio.wait_for(b.handle(REQ), 0.05)
        assert out is None
        assert not any(c[0] == "ask" for c in t.sent_cmds())
        await b.stop()

    run(go())


def test_mode_off_while_waiting():
    async def go():
        t, b = await make()
        task = asyncio.create_task(b.handle(REQ))
        await asyncio.sleep(0.01)
        t.inject("@mode\t0")
        assert await asyncio.wait_for(task, 0.5) is None
        await b.stop()

    run(go())


def test_disconnect_while_waiting():
    async def go():
        t, b = await make()
        task = asyncio.create_task(b.handle(REQ))
        await asyncio.sleep(0.01)
        t.disconnect()
        assert await asyncio.wait_for(task, 0.5) is None
        await b.stop()

    run(go())


def test_ask_user_question_and_exit_plan_mode_skipped():
    async def go():
        t, b = await make()
        for tool in ("AskUserQuestion", "ExitPlanMode"):
            out = await asyncio.wait_for(b.handle(dict(REQ, tool_name=tool)), 0.05)
            assert out is None
        assert not any(c[0] == "ask" for c in t.sent_cmds())
        await b.stop()

    run(go())


def test_client_gone_sends_cancel():
    async def go():
        t, b = await make()
        task = asyncio.create_task(b.handle(REQ))
        await asyncio.sleep(0.01)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await asyncio.sleep(0.01)
        assert ["cancel", "1"] in t.sent_cmds()
        await b.stop()

    run(go())


def test_unknown_rid_and_garbage_ignored():
    async def go():
        t, b = await make()
        task = asyncio.create_task(b.handle(REQ))
        await asyncio.sleep(0.01)
        t.inject("@ans\t999\tallow")
        t.inject("random junk")
        t.inject("@ans\t1\tmaybe")
        assert not task.done()
        t.inject("@ans\t1\tdeny")
        out = await asyncio.wait_for(task, 0.5)
        assert out["hookSpecificOutput"]["decision"]["behavior"] == "deny"
        await b.stop()

    run(go())


def test_queue_limit_and_order():
    async def go():
        t, b = await make(max_on_pip=1)
        t1 = asyncio.create_task(b.handle(REQ))
        t2 = asyncio.create_task(b.handle(dict(REQ, tool_name="Write", tool_input={"file_path": "/a/b.txt"})))
        await asyncio.sleep(0.02)
        asks = [c for c in t.sent_cmds() if c[0] == "ask"]
        assert [a[1] for a in asks] == ["1"]
        assert b.status()["pending"] == 2
        t.inject("@ans\t1\tallow")
        await asyncio.wait_for(t1, 0.5)
        await asyncio.sleep(0.02)
        asks = [c for c in t.sent_cmds() if c[0] == "ask"]
        assert asks[-1] == ["ask", "2", "Pip-KeyPet", "Write", "b.txt"]
        t.inject("@ans\t2\tallow")
        assert (await asyncio.wait_for(t2, 0.5)) is not None
        await b.stop()

    run(go())


def test_send_failure_is_no_decision():
    async def go():
        t, b = await make()
        t.fail_send = True
        out = await asyncio.wait_for(b.handle(REQ), 0.5)
        assert out is None
        await b.stop()

    run(go())


def test_ping_without_pong_drops_link():
    async def go():
        t, b = await make(ping_interval=0.02, pong_timeout=0.03)
        await asyncio.sleep(0.15)
        assert "ping\n" in t.sent
        assert t.drops >= 1 and not t.connected
        await b.stop()

    run(go())


def test_ping_with_pong_keeps_link():
    async def go():
        t, b = await make(ping_interval=0.02, pong_timeout=0.05)
        t.auto_reply = lambda line: "@pong" if line == "ping\n" else None
        await asyncio.sleep(0.15)
        assert t.drops == 0 and t.connected
        await b.stop()

    run(go())


def test_summary_is_sanitized_in_ask():
    async def go():
        t, b = await make()
        task = asyncio.create_task(b.handle(dict(REQ, tool_input={"command": "echo 🚀\tок"})))
        await answer_when_asked(t, "allow")
        await task
        ask = [s for s in t.sent if s.startswith("ask")][0]
        assert proto.parse_line(ask)[4] == "echo  ок"
        await b.stop()

    run(go())
