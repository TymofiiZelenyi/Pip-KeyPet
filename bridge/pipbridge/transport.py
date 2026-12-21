"""Transport interface (line-oriented link to Pip) and a fake for tests."""

from __future__ import annotations

from typing import Callable, Optional

LineHandler = Callable[[str], None]
StateHandler = Callable[[bool], None]


class Transport:
    """A link that delivers whole text lines both ways.

    The owner sets `on_line` (called with each received line, no newline) and
    `on_state` (called with True on connect, False on disconnect) before start().
    """

    def __init__(self) -> None:
        self.on_line: Optional[LineHandler] = None
        self.on_state: Optional[StateHandler] = None
        self.connected = False
        self.info: dict = {}

    async def start(self) -> None:
        """Begin connecting (in the background); returns at once."""

    async def stop(self) -> None:
        """Disconnect and stop reconnecting."""

    async def send(self, line: str) -> None:
        """Send one line (must end with "\\n"). Raises on failure."""
        raise NotImplementedError

    async def drop(self) -> None:
        """Force a disconnect (link considered dead); reconnect follows."""

    # helpers for subclasses
    def _emit_line(self, line: str) -> None:
        if self.on_line:
            self.on_line(line)

    def _emit_state(self, up: bool) -> None:
        self.connected = up
        if self.on_state:
            self.on_state(up)


class FakeTransport(Transport):
    """In-memory transport: records sent lines, lets tests inject replies."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[str] = []
        self.fail_send = False
        self.drops = 0
        self.auto_reply: Optional[Callable[[str], Optional[str]]] = None

    def connect(self) -> None:
        self._emit_state(True)

    def disconnect(self) -> None:
        self._emit_state(False)

    def inject(self, line: str) -> None:
        self._emit_line(line.rstrip("\n"))

    async def send(self, line: str) -> None:
        if not self.connected:
            raise ConnectionError("not connected")
        if self.fail_send:
            raise ConnectionError("send failed")
        self.sent.append(line)
        if self.auto_reply:
            reply = self.auto_reply(line)
            if reply:
                self.inject(reply)

    async def drop(self) -> None:
        self.drops += 1
        if self.connected:
            self._emit_state(False)

    def sent_cmds(self) -> list[list[str]]:
        from .proto import parse_line

        return [parse_line(s) for s in self.sent]
