"""Key and mouse injection through the Interception kernel filter driver.

Why this over ``SendInput``: the driver sits below ``kbdclass``/``mouclass`` and
re-emits strokes into the device stack, so the events reach the game as ordinary
raw input from a keyboard device, without ``LLKHF_INJECTED``.  That is the
difference between "a program typed this" and "a key was pressed".

Deployment costs, which are real and must be planned for:

* ``interception-python`` (pip) plus the Interception driver
  (https://github.com/oblitum/Interception) installed as administrator.
* The shipped driver is test-signed, so Windows 11 needs
  ``bcdedit /set testsigning on`` and a reboot (a watermark appears on the
  desktop).  Signing it yourself requires a kernel-mode certificate.
* Vanguard and some EAC builds refuse to launch a game while this driver is
  loaded.  It is a well-known piece of software; the driver is not stealthy.
  For those titles, the hardware-HID backend is the only clean answer.

Requires ``interception-python`` (import name ``interception``).
"""

from __future__ import annotations

import sys
from typing import Any

from lumine2_client.env import keymap
from lumine2_client.env.backends.base import BackendError

WHEEL_DELTA = 120


class InterceptionBackend:
    name = "interception"
    # Filled in __init__ from the Windows-only ``interception`` package; the
    # library exposes no type information, so everything here is dynamic.
    _context: Any = None
    _KeyFlag: Any = None
    _MouseFlag: Any = None
    _MouseButtonFlag: Any = None
    _KeyStroke: Any = None
    _MouseStroke: Any = None

    def __init__(self, keyboard_device: int | None = None, mouse_device: int | None = None):
        if sys.platform != "win32":
            raise BackendError("The interception backend requires Windows")
        try:
            from interception.constants import KeyFlag, MouseButtonFlag, MouseFlag
            from interception.interception import Interception
            from interception.strokes import KeyStroke, MouseStroke
        except ImportError as exc:  # pragma: no cover - Windows only
            raise BackendError(
                "interception-python is not installed. Run "
                "`pip install interception-python` and install the Interception "
                "driver from https://github.com/oblitum/Interception.") from exc

        self._KeyFlag = KeyFlag
        self._MouseFlag = MouseFlag
        self._MouseButtonFlag = MouseButtonFlag
        self._KeyStroke = KeyStroke
        self._MouseStroke = MouseStroke
        self._context = Interception()
        if not self._context.valid:  # pragma: no cover - Windows only
            raise BackendError(
                "The Interception driver is not installed or not loaded. Install it "
                "as administrator; on Windows 11 enable test signing first.")
        self._context.keyboard = keyboard_device or self._first_device(0, 9)
        self._context.mouse = mouse_device or self._first_device(10, 19)

    def _first_device(self, first: int, last: int) -> int:
        """Pick the first device number the driver reports a hardware id for."""
        for number in range(first, last + 1):
            try:
                if self._context.devices[number].get_HWID() is not None:
                    return number
            except Exception:  # pragma: no cover - driver quirks
                continue
        raise BackendError(
            f"The Interception driver has no usable device in slots {first}-{last}. "
            "Check that a keyboard and a mouse are connected and the driver is loaded.")

    # -- keyboard -------------------------------------------------------------

    def set_key(self, key: str, pressed: bool) -> bool:
        code = keymap.key_code(key)
        if code is None:
            return False
        flags = self._KeyFlag.KEY_DOWN if pressed else self._KeyFlag.KEY_UP
        if code.extended:
            flags |= self._KeyFlag.KEY_E0
        return bool(self._context.send(self._context.keyboard,
                                       self._KeyStroke(code.scan_code, flags)))

    # -- mouse ----------------------------------------------------------------

    def _send_mouse(self, button_flags: int = 0, button_data: int = 0,
                    dx: int = 0, dy: int = 0) -> bool:
        return bool(self._context.send(
            self._context.mouse,
            self._MouseStroke(int(self._MouseFlag.MOUSE_MOVE_RELATIVE),
                              int(button_flags), int(button_data), int(dx), int(dy))))

    def set_mouse_button(self, button: str, pressed: bool) -> bool:
        flags = {
            ("left", True): self._MouseButtonFlag.MOUSE_LEFT_BUTTON_DOWN,
            ("left", False): self._MouseButtonFlag.MOUSE_LEFT_BUTTON_UP,
            ("right", True): self._MouseButtonFlag.MOUSE_RIGHT_BUTTON_DOWN,
            ("right", False): self._MouseButtonFlag.MOUSE_RIGHT_BUTTON_UP,
            ("middle", True): self._MouseButtonFlag.MOUSE_MIDDLE_BUTTON_DOWN,
            ("middle", False): self._MouseButtonFlag.MOUSE_MIDDLE_BUTTON_UP,
        }.get((button, pressed))
        if flags is None:
            return False
        return self._send_mouse(button_flags=flags)

    def move_mouse(self, dx: int, dy: int) -> bool:
        return self._send_mouse(dx=dx, dy=dy)

    def scroll(self, clicks: int) -> bool:
        if not clicks:
            return True
        return self._send_mouse(button_flags=self._MouseButtonFlag.MOUSE_WHEEL,
                                button_data=clicks * WHEEL_DELTA)

    def close(self) -> None:
        context, self._context = getattr(self, "_context", None), None
        if context is not None:
            try:
                context.destroy()
            except Exception:  # pragma: no cover - driver quirks
                pass
