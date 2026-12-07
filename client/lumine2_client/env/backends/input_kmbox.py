"""Key and mouse injection through a KMBox Net hardware HID bridge.

The device is a small box that presents itself to the game machine as a real USB
keyboard and mouse and takes commands over TCP.  From the game's side the input
is indistinguishable from a human's because it *is* a USB HID device - no driver,
no test signing, nothing to attribute to software.  This is the only option that
stays clean on titles whose anti-cheat rejects injected input or refuses to boot
alongside input drivers.

Cost: the hardware (a few hundred RMB), and the input path leaves the machine, so
the box must be reachable on the LAN or plugged in over USB-serial.

Protocol (KMBox Net, TCP 8888 by default): newline-terminated ASCII commands such
as ``km.move(dx,dy)``, ``km.left(1)``, ``km.wheel(120)``.  Firmware versions
differ, so every failure to reach or command the box raises immediately at
construction time rather than silently dropping input mid-run.

**Not verified on hardware.** Written from the published protocol; treat the first
run on a real box as the acceptance test.
"""

from __future__ import annotations

import socket
import threading

from lumine2_client.env import keymap
from lumine2_client.env.backends.base import BackendError

WHEEL_DELTA = 120


class KmBoxNetBackend:
    name = "kmbox"

    def __init__(self, host: str, port: int = 8888, connect_timeout: float = 3.0):
        self._address = (host, port)
        self._socket: socket.socket | None = None
        try:
            self._socket = socket.create_connection(self._address, timeout=connect_timeout)
        except OSError as exc:
            raise BackendError(
                f"Cannot reach the KMBox at {host}:{port}: {exc}. Check the box's IP "
                "and that its configuration tool shows the same port.") from exc
        self._socket.settimeout(connect_timeout)
        self._lock = threading.Lock()

    def _command(self, text: str) -> bool:
        with self._lock:
            if self._socket is None:
                raise BackendError("KMBox connection is closed")
            try:
                self._socket.sendall(f"{text}\n".encode("ascii"))
            except OSError as exc:
                raise BackendError(f"KMBox connection lost while sending {text!r}: {exc}") from exc
        return True

    def set_key(self, key: str, pressed: bool) -> bool:
        code = keymap.key_code(key)
        if code is None:
            return False
        # KMBox keys off virtual-key codes, not scan codes.
        return self._command(f"km.key({'1' if pressed else '0'},{code.virtual_key})")

    def set_mouse_button(self, button: str, pressed: bool) -> bool:
        command = {"left": "left", "middle": "middle", "right": "right"}.get(button)
        if command is None:
            return False
        return self._command(f"km.{command}({1 if pressed else 0})")

    def move_mouse(self, dx: int, dy: int) -> bool:
        if not (dx or dy):
            return True
        return self._command(f"km.move({dx},{dy})")

    def scroll(self, clicks: int) -> bool:
        if not clicks:
            return True
        return self._command(f"km.wheel({clicks * WHEEL_DELTA})")

    def close(self) -> None:
        sock, self._socket = getattr(self, "_socket", None), None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
