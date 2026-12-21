"""BLE transport to Pip (bleak, CoreBluetooth on macOS).

Finding Pip on macOS: it is usually already connected to the system (HID
remote, Claude desktop app), and then it does not advertise to us. So:
  1. ask CoreBluetooth for peripherals already connected with the Claude
     service (bleak 3.1 BleakAdapter.get_connected_devices ->
     retrieveConnectedPeripheralsWithServices_);
  2. scan: saved id, the Claude service UUID in the advertisement, or a name
     starting with "Claude-Pip"/"Pip";
  3. connected peripherals with GATT/HID services whose name starts with
     "Claude-Pip"/"Pip" (stale GATT cache that has not seen the new service).
macOS hides MAC addresses: the id is the CoreBluetooth identifier (UUID),
saved in ~/.config/pip-bridge/device.json.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Optional

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice

from . import proto
from .transport import Transport

try:  # bleak >= 3.1
    from bleak import BleakAdapter
except ImportError:  # pragma: no cover
    BleakAdapter = None  # type: ignore[assignment]

log = logging.getLogger("pipbridge.ble")

NAME_PREFIXES = ("Claude-Pip", "Pip")
FALLBACK_SERVICES = ["1801", "1812", "180f", "180a"]  # GATT, HID, battery, device info
CONFIG_DIR = Path(os.path.expanduser("~/.config/pip-bridge"))
DEVICE_FILE = CONFIG_DIR / "device.json"
BACKOFF = (1, 2, 5, 10)


def name_matches(name: Optional[str]) -> bool:
    return bool(name) and any(name.startswith(p) for p in NAME_PREFIXES)


def load_saved_id() -> Optional[str]:
    try:
        return json.loads(DEVICE_FILE.read_text()).get("id") or None
    except (OSError, ValueError, AttributeError):
        return None


def save_device(dev: BLEDevice) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        DEVICE_FILE.write_text(json.dumps({"id": dev.address, "name": dev.name}, ensure_ascii=False) + "\n")
    except OSError as e:
        log.warning("cannot save %s: %s", DEVICE_FILE, e)


async def connected_devices(service_uuids: list[str]) -> list[BLEDevice]:
    """Peripherals already connected to macOS that expose one of the services."""
    if BleakAdapter is None:
        return []
    try:
        adapter = await BleakAdapter.get()
        return await adapter.get_connected_devices(service_uuids)
    except Exception as e:  # noqa: BLE001
        log.debug("get_connected_devices(%s): %s", service_uuids, e)
        return []


async def find_pip(preferred_id: Optional[str] = None, scan_timeout: float = 5.0) -> Optional[BLEDevice]:
    def pick(devs: list[BLEDevice], need_name: bool) -> Optional[BLEDevice]:
        if preferred_id:
            for d in devs:
                if d.address.upper() == preferred_id.upper():
                    return d
        named = [d for d in devs if name_matches(d.name)]
        if named:
            named.sort(key=lambda d: not (d.name or "").startswith("Claude-Pip"))
            return named[0]
        return None if need_name or not devs else devs[0]

    # 1. already connected, has the Claude service
    dev = pick(await connected_devices([proto.SERVICE_UUID]), need_name=False)
    if dev:
        log.info("found connected %s (%s)", dev.name, dev.address)
        return dev

    # 2. scan
    try:
        found = await BleakScanner.discover(timeout=scan_timeout, return_adv=True)
    except Exception as e:  # noqa: BLE001
        log.warning("scan failed: %s", e)
        found = {}
    best: Optional[BLEDevice] = None
    for d, adv in found.values():
        if preferred_id and d.address.upper() == preferred_id.upper():
            best = d
            break
        uuids = [u.lower() for u in (adv.service_uuids or [])]
        if proto.SERVICE_UUID in uuids or name_matches(d.name) or name_matches(adv.local_name):
            if best is None or (d.name or adv.local_name or "").startswith("Claude-Pip"):
                best = d
    if best:
        log.info("found by scan %s (%s)", best.name, best.address)
        return best

    # 3. connected, name match only (old GATT cache without the Claude service)
    dev = pick(await connected_devices(FALLBACK_SERVICES), need_name=not preferred_id)
    if dev:
        log.info("found connected (by name) %s (%s)", dev.name, dev.address)
    return dev


async def scan_report(scan_timeout: float = 6.0) -> list[dict]:
    """For --scan: everything visible + already-connected candidates."""
    rows: dict[str, dict] = {}
    for d in await connected_devices([proto.SERVICE_UUID]):
        rows[d.address] = {"name": d.name, "id": d.address, "rssi": None, "connected": True, "claude": True}
    for d in await connected_devices(FALLBACK_SERVICES):
        rows.setdefault(d.address, {"name": d.name, "id": d.address, "rssi": None, "connected": True, "claude": False})
    found = await BleakScanner.discover(timeout=scan_timeout, return_adv=True)
    for d, adv in found.values():
        uuids = [u.lower() for u in (adv.service_uuids or [])]
        row = rows.setdefault(
            d.address, {"name": d.name or adv.local_name, "id": d.address, "rssi": None, "connected": False, "claude": False}
        )
        row["rssi"] = adv.rssi
        row["claude"] = row["claude"] or proto.SERVICE_UUID in uuids
    return sorted(rows.values(), key=lambda r: (not r["claude"], not name_matches(r["name"]), not r["connected"], -(r["rssi"] or -999)))


class BleTransport(Transport):
    def __init__(self, device_id: Optional[str] = None) -> None:
        super().__init__()
        self.device_id = device_id
        self._client: Optional[BleakClient] = None
        self._runner: Optional[asyncio.Task] = None
        self._gone = asyncio.Event()
        self._asm = proto.LineAssembler()
        self._chunk = proto.MAX_CHUNK

    async def start(self) -> None:
        self._runner = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._runner:
            self._runner.cancel()
            try:
                await self._runner
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        await self._disconnect()

    async def drop(self) -> None:
        await self._disconnect()

    async def send(self, line: str) -> None:
        client = self._client
        if not client or not client.is_connected:
            raise ConnectionError("not connected")
        for part in proto.chunk_bytes(line.encode("utf-8"), self._chunk):
            await asyncio.wait_for(client.write_gatt_char(proto.RX_UUID, part, response=True), 5.0)

    async def _disconnect(self) -> None:
        client, self._client = self._client, None
        if client:
            try:
                await asyncio.wait_for(client.disconnect(), 5.0)
            except Exception as e:  # noqa: BLE001
                log.debug("disconnect: %s", e)
        if self.connected:
            self._emit_state(False)
        self._gone.set()

    def _on_notify(self, _char, data: bytearray) -> None:
        for line in self._asm.feed(bytes(data)):
            if line:
                log.debug("<- %s", line[:120])
                self._emit_line(line)

    def _on_disconnect(self, _client) -> None:
        log.info("disconnected")
        self._client = None
        if self.connected:
            self._emit_state(False)
        self._gone.set()

    async def _connect_once(self) -> bool:
        dev = await find_pip(self.device_id or load_saved_id())
        if not dev:
            log.info("Pip not found")
            return False
        client = BleakClient(dev, disconnected_callback=self._on_disconnect, timeout=15.0)
        try:
            await client.connect()
            if client.services.get_characteristic(proto.RX_UUID) is None:
                log.warning("%s has no Claude service (old firmware or stale macOS GATT cache)", dev.name)
                await client.disconnect()
                return False
            self._asm.reset()
            await client.start_notify(proto.TX_UUID, self._on_notify)
        except Exception as e:  # noqa: BLE001
            log.warning("connect to %s failed: %s", dev.address, e)
            try:
                await client.disconnect()
            except Exception:  # noqa: BLE001
                pass
            return False
        try:
            mtu = client.mtu_size
        except Exception:  # noqa: BLE001
            mtu = 23
        self._chunk = max(20, min(proto.MAX_CHUNK, (mtu or 23) - 3))
        self._client = client
        self.info = {"id": dev.address, "name": dev.name, "mtu": mtu}
        save_device(dev)
        self._gone.clear()
        self._emit_state(True)
        return True

    async def _run(self) -> None:
        attempt = 0
        while True:
            ok = False
            try:
                ok = await self._connect_once()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("connect error: %s", e)
            if ok:
                attempt = 0
                await self._gone.wait()
            delay = BACKOFF[min(attempt, len(BACKOFF) - 1)]
            attempt += 1
            log.info("reconnect in %d s", delay)
            await asyncio.sleep(delay)
