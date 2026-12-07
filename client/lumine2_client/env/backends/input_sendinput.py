"""``user32!SendInput`` as a backend.

This is the upstream behaviour, kept as the default so a run without any new
configuration behaves exactly as before.  It is also the weakest option for an
AI player: Windows tags every injected event with ``LLKHF_INJECTED`` in
``KBDLLHOOKSTRUCT.flags``, so any game that inspects the raw input stream can
tell these apart from a human's keystrokes without guessing.
"""

from __future__ import annotations

import sys
from typing import Any

from lumine2_client.env.backends.base import BackendError


class SendInputBackend:
    name = "sendinput"
    _impl: Any = None

    def __init__(self):
        if sys.platform != "win32":
            raise BackendError("The sendinput backend requires Windows")
        from lumine2_client.env import windows_input

        self._impl = windows_input

    def set_key(self, key: str, pressed: bool) -> bool:
        return bool(self._impl.set_key(key, pressed))

    def set_mouse_button(self, button: str, pressed: bool) -> bool:
        return bool(self._impl.set_mouse_button(button, pressed))

    def move_mouse(self, dx: int, dy: int) -> bool:
        return bool(self._impl.move_mouse(dx, dy))

    def scroll(self, clicks: int) -> bool:
        return bool(self._impl.scroll(clicks))

    def close(self) -> None:
        return None
