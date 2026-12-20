"""Line protocol between the bridge and Pip (pure functions, no I/O).

One command per line, UTF-8, terminated by "\\n", fields separated by TAB.
Inside a field: backslash -> "\\\\", tab -> "\\t", newline -> "\\n".
"""

from __future__ import annotations

import os
import re
from urllib.parse import urlsplit

SERVICE_UUID = "50495044-434c-4155-4445-000000000001"
RX_UUID = "50495044-434c-4155-4445-000000000002"  # write: bridge -> Pip
TX_UUID = "50495044-434c-4155-4445-000000000003"  # notify: Pip -> bridge

MAX_CHUNK = 180
PROTO_VERSION = "1"
SUMMARY_MAX = 200
PROJ_MAX = 24
TOOL_MAX = 48
CUT_SUFFIX = "… (обрезано)"


# --- escaping ---------------------------------------------------------------

def escape(field: str) -> str:
    return field.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")


def unescape(field: str) -> str:
    out = []
    i = 0
    n = len(field)
    while i < n:
        c = field[i]
        if c == "\\" and i + 1 < n:
            nxt = field[i + 1]
            if nxt == "\\":
                out.append("\\")
            elif nxt == "t":
                out.append("\t")
            elif nxt == "n":
                out.append("\n")
            else:  # unknown escape: keep as is
                out.append(c + nxt)
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def encode_line(*fields: object) -> str:
    """Build one protocol line (with trailing newline) from raw fields."""
    return "\t".join(escape(str(f)) for f in fields) + "\n"


def parse_line(line: str) -> list[str]:
    """Split a received line (without its newline) into unescaped fields."""
    line = line.rstrip("\r\n")
    if not line:
        return []
    return [unescape(f) for f in line.split("\t")]


# --- chunking / reassembly --------------------------------------------------

def chunk_bytes(data: bytes, size: int = MAX_CHUNK) -> list[bytes]:
    """Split data into pieces of at most `size` bytes.

    Never splits inside a UTF-8 multi-byte sequence (the receiver
    reassembles by bytes anyway, this is just friendlier for logs/debug).
    """
    size = max(4, min(size, MAX_CHUNK))
    out = []
    i = 0
    n = len(data)
    while i < n:
        end = min(i + size, n)
        if end < n:
            # back off while the next byte is a UTF-8 continuation byte
            while end > i and (data[end] & 0xC0) == 0x80:
                end -= 1
            if end == i:  # should not happen for valid UTF-8
                end = min(i + size, n)
        out.append(data[i:end])
        i = end
    return out


class LineAssembler:
    """Collects notification fragments and yields complete lines."""

    MAX_BUF = 8192

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[str]:
        self._buf.extend(data)
        lines = []
        while True:
            idx = self._buf.find(b"\n")
            if idx < 0:
                break
            raw = bytes(self._buf[:idx])
            del self._buf[: idx + 1]
            lines.append(raw.decode("utf-8", errors="replace").rstrip("\r"))
        if len(self._buf) > self.MAX_BUF:  # garbage without newline
            self._buf.clear()
        return lines

    def reset(self) -> None:
        self._buf.clear()


# --- text for Pip's screen --------------------------------------------------

_PUNCT = set(" !\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~\n\t…«»—–“”‘’№°")


def _allowed(ch: str) -> bool:
    o = ord(ch)
    if ch in _PUNCT:
        return True
    if 0x30 <= o <= 0x39 or 0x41 <= o <= 0x5A or 0x61 <= o <= 0x7A:
        return True
    if 0xC0 <= o <= 0x24F and o not in (0xD7, 0xF7):  # Latin-1 sup + Ext A/B letters
        return True
    if 0x400 <= o <= 0x4FF:  # Cyrillic
        return True
    return False


def sanitize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    text = "".join(ch for ch in text if _allowed(ch))
    return text.strip()


def clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: max(0, limit - len(CUT_SUFFIX))].rstrip() + CUT_SUFFIX


def _short(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def summarize(tool_name: str, tool_input: object) -> str:
    ti = tool_input if isinstance(tool_input, dict) else {}
    raw = ""
    if tool_name == "Bash":
        raw = str(ti.get("command") or "")
    elif tool_name in ("Edit", "Write", "MultiEdit", "NotebookEdit", "Read"):
        path = ti.get("file_path") or ti.get("notebook_path") or ""
        raw = os.path.basename(str(path).rstrip("/")) or str(path)
    elif tool_name == "WebFetch":
        url = str(ti.get("url") or "")
        try:
            raw = urlsplit(url).hostname or url
        except ValueError:
            raw = url
    elif tool_name.startswith("mcp__"):
        parts = tool_name[5:].split("__", 1)
        raw = f"{parts[0]}: {parts[1]}" if len(parts) == 2 else parts[0]
    if not raw:
        raw = tool_name
    s = sanitize(raw) or sanitize(tool_name) or "?"
    return clip(s, SUMMARY_MAX)


def project_name(cwd: object) -> str:
    base = os.path.basename(str(cwd or "").rstrip("/")) or "?"
    return _short(sanitize(base) or "?", PROJ_MAX)


def tool_label(tool_name: str) -> str:
    return _short(sanitize(tool_name) or "?", TOOL_MAX)


def ask_line(rid: int, proj: str, tool: str, summary: str) -> str:
    return encode_line("ask", rid, proj, tool, summary)
