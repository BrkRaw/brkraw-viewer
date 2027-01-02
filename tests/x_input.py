"""Pointer, button and key events made by the X server itself (its XTEST extension), for the GUI tests.

``event_generate`` hands an event to a widget of the program; a grab, a click on another program or on the
desktop and the window under the pointer are the X server's business. This is a small X client of its own
(the standard library only: libXtst is not installed everywhere), so the events reach Tk as a user's do.
"""

from __future__ import annotations

import os
import re
import socket
import struct

ESCAPE, DOWN, RIGHT, RETURN = 0xFF1B, 0xFF54, 0xFF53, 0xFF0D  # keysyms
_KEY_PRESS, _KEY_RELEASE, _BUTTON_PRESS, _BUTTON_RELEASE, _MOTION = 2, 3, 4, 5, 6


def _cookie(number: str) -> tuple:
    """(name, data) of the display's entry in the Xauthority file; empty when there is none."""
    path = os.environ.get("XAUTHORITY") or os.path.expanduser("~/.Xauthority")
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return b"", b""
    pos = 0
    while pos < len(raw):
        pos += 2  # the address family
        fields = []
        for _ in range(4):  # address, display number, name, data
            size = struct.unpack_from(">H", raw, pos)[0]
            fields.append(raw[pos + 2:pos + 2 + size])
            pos += 2 + size
        if fields[1] in (b"", number.encode()):
            return fields[2], fields[3]
    return b"", b""


def _padded(data: bytes) -> bytes:
    return data + b"\0" * (-len(data) % 4)


class XInput:
    """The mouse and the keyboard of the display (default: ``$DISPLAY``, a local one)."""

    def __init__(self, display: str = "") -> None:
        display = display or os.environ["DISPLAY"]
        match = re.fullmatch(r"(?:unix)?:(\d+)(?:\.\d+)?", display)
        if match is None:
            raise RuntimeError(f"a local display is needed, got {display!r}")
        self._sock = socket.socket(socket.AF_UNIX)
        try:
            self._sock.settimeout(10.0)
            path = f"/tmp/.X11-unix/X{match.group(1)}"
            try:
                self._sock.connect(path)
            except FileNotFoundError:  # a server that could not write there listens on the abstract name only
                self._sock.connect("\0" + path)
            name, data = _cookie(match.group(1))
            self._sock.sendall(struct.pack("<BxHHHHxx", ord("l"), 11, 0, len(name), len(data))
                               + _padded(name) + _padded(data))
            head = self._read(8)
            setup = self._read(4 * struct.unpack_from("<H", head, 6)[0])
            if head[0] != 1:
                raise RuntimeError(f"the X server refused the connection: {setup[:head[1]]!r}")
            self._first_key, self._last_key = setup[26], setup[27]
            reply = self._ask(struct.pack("<BxHHxx", 98, 4, 5) + _padded(b"XTEST"))
            if not reply[8]:
                raise RuntimeError("the X server has no XTEST extension")
            self._xtest = reply[9]
        except BaseException:
            self._sock.close()
            raise

    def close(self) -> None:
        self._sock.close()

    def _read(self, size: int) -> bytes:
        out = b""
        while len(out) < size:
            part = self._sock.recv(size - len(out))
            if not part:
                raise RuntimeError("the X server closed the connection")
            out += part
        return out

    def _ask(self, request: bytes) -> bytes:
        self._sock.sendall(request)
        while True:
            reply = self._read(32)
            if reply[0] == 0:
                raise RuntimeError(f"X error {reply[1]}")
            if reply[0] == 1:
                return reply + self._read(4 * struct.unpack_from("<I", reply, 4)[0])

    def _fake(self, kind: int, detail: int = 0, x: int = 0, y: int = 0) -> None:
        self._sock.sendall(struct.pack("<BBHBBxxII8xhh8x", self._xtest, 2, 9, kind, detail, 0, 0, x, y))
        self._ask(struct.pack("<BxH", 43, 1))  # GetInputFocus: returns once the server has done the event

    def move(self, x: int, y: int) -> None:
        self._fake(_MOTION, 0, int(x), int(y))

    def press(self, button: int = 1) -> None:
        self._fake(_BUTTON_PRESS, button)

    def release(self, button: int = 1) -> None:
        self._fake(_BUTTON_RELEASE, button)

    def key(self, keysym: int) -> None:
        count = self._last_key - self._first_key + 1
        reply = self._ask(struct.pack("<BxHBBxx", 101, 2, self._first_key, count))
        per_key = reply[1]
        syms = struct.unpack_from(f"<{count * per_key}I", reply, 32)
        code = self._first_key + syms.index(keysym) // per_key
        self._fake(_KEY_PRESS, code)
        self._fake(_KEY_RELEASE, code)
