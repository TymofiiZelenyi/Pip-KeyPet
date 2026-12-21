"""python -m pipbridge [--scan | --send LINE] [--device ID] [--port N] [-v]"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys

from . import __version__, proto


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname).1s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    logging.getLogger("bleak").setLevel(logging.WARNING)
    logging.getLogger("aiohttp").setLevel(logging.WARNING)


async def _run(args) -> int:
    from .ble import BleTransport
    from .core import Bridge
    from .server import start_server

    bridge = Bridge(BleTransport(args.device))
    runner = await start_server(bridge, port=args.port)
    await bridge.start()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # pragma: no cover
            pass
    logging.getLogger("pipbridge").info("pip-bridge %s running", __version__)
    await stop.wait()
    await bridge.stop()
    await runner.cleanup()
    return 0


async def _scan() -> int:
    from .ble import name_matches, scan_report

    rows = await scan_report()
    if not rows:
        print("ничего не найдено")
        return 0
    print(f"{'name':<24} {'id':<38} {'rssi':>5}  connected  claude-svc")
    for r in rows:
        mark = " <- Pip?" if name_matches(r["name"]) or r["claude"] else ""
        rssi = "" if r["rssi"] is None else str(r["rssi"])
        print(f"{(r['name'] or '-')[:24]:<24} {r['id']:<38} {rssi:>5}  {'yes' if r['connected'] else 'no':<9}  {'yes' if r['claude'] else 'no'}{mark}")
    return 0


async def _send(args) -> int:
    from .ble import BleTransport

    t = BleTransport(args.device)
    up = asyncio.Event()
    t.on_state = lambda s: up.set() if s else None
    t.on_line = lambda line: print("<-", line)
    await t.start()
    try:
        await asyncio.wait_for(up.wait(), 30)
    except asyncio.TimeoutError:
        print("Pip не найден / не подключился за 30 с", file=sys.stderr)
        await t.stop()
        return 1
    # a typed "\t" (two chars) means a TAB between fields
    line = args.send.replace("\\t", "\t")
    if not line.endswith("\n"):
        line += "\n"
    print("->", line.rstrip("\n"), f"({t.info})")
    await t.send(line)
    await asyncio.sleep(3)
    await t.stop()
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m pipbridge", description="Claude Code permission bridge for Pip")
    p.add_argument("--scan", action="store_true", help="list BLE devices and exit")
    p.add_argument("--device", help="CoreBluetooth identifier of Pip (else saved / auto)")
    p.add_argument("--send", metavar="LINE", help=r'send one raw line (e.g. "hello\t1") and print replies for 3 s')
    p.add_argument("--port", type=int, default=8770)
    p.add_argument("-v", "--verbose", action="store_true", help="log protocol lines")
    args = p.parse_args(argv)
    _setup_logging(args.verbose)
    try:
        if args.scan:
            return asyncio.run(_scan())
        if args.send is not None:
            return asyncio.run(_send(args))
        return asyncio.run(_run(args))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
