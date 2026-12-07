"""Platform-independent key table shared by every input backend.

The action protocol talks about keys by name (``"w"``, ``"shiftright"``,
``"LMB"``).  The OS-level backends need numbers, and they need *different*
numbers: SendInput consumes scan codes, the Interception driver consumes scan
codes plus flag bits, and hardware injectors such as KMBox consume virtual-key
codes.  Keeping one table here keeps the three backends in lockstep and keeps
``windows_input`` importable on machines that are not Windows.

Scan codes are PS/2 set 1 (the values a physical keyboard puts on the wire),
which is what both SendInput's ``KEYEVENTF_SCANCODE`` mode and the Interception
driver expect.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class KeyCode:
    """One key, described the three ways a Windows input path needs it."""

    scan_code: int
    virtual_key: int
    extended: bool = False


KEYS: dict[str, KeyCode] = {}


def _add(name: str, scan_code: int, virtual_key: int, *, extended: bool = False) -> None:
    KEYS[name] = KeyCode(scan_code, virtual_key, extended)


def _alias(alias: str, name: str) -> None:
    KEYS[alias] = KEYS[name]


# Letters.  Scan codes run in keyboard-row order, not alphabetical order.
for _letter, _scan in zip(
        "qwertyuiop", range(0x10, 0x1A)):
    _add(_letter, _scan, ord(_letter.upper()))
for _letter, _scan in zip("asdfghjkl", range(0x1E, 0x27)):
    _add(_letter, _scan, ord(_letter.upper()))
for _letter, _scan in zip("zxcvbnm", range(0x2C, 0x33)):
    _add(_letter, _scan, ord(_letter.upper()))

# Digit row: 1..9 then 0, then their shifted symbols share the scan code but not
# the virtual key, so both spellings resolve to the same physical key.
for _index, (_key, _scan) in enumerate(zip("1234567890", range(0x02, 0x0C))):
    _add(_key, _scan, 0x31 + _index if _key != "0" else 0x30)
for _symbol, _owner in zip("!@#$%^&*()", "1234567890"):
    _add(_symbol, KEYS[_owner].scan_code, KEYS[_owner].virtual_key)

_add("esc", 0x01, 0x1B)
_alias("escape", "esc")
_add("backspace", 0x0E, 0x08)
_add("tab", 0x0F, 0x09)
_add("enter", 0x1C, 0x0D)
_alias("return", "enter")
_add("ctrl", 0x1D, 0xA2)
_alias("ctrlleft", "ctrl")
_add("shift", 0x2A, 0xA0)
_alias("shiftleft", "shift")
_add("printscreen", 0x37, 0x2C, extended=True)
_alias("prtsc", "printscreen")
_alias("prtscr", "printscreen")
_alias("prntscrn", "printscreen")
_add("alt", 0x38, 0xA4)
_alias("altleft", "alt")
_add("space", 0x39, 0x20)
_add(" ", 0x39, 0x20)
_add("capslock", 0x3A, 0x14)
for _index, _scan in enumerate(range(0x3B, 0x45), start=1):
    _add(f"f{_index}", _scan, 0x70 - 1 + _index)
_add("numlock", 0x45, 0x90)
_add("scrolllock", 0x46, 0x91)
_add("home", 0x47, 0x24, extended=True)
_add("up", 0x48, 0x26, extended=True)
_add("pageup", 0x49, 0x21, extended=True)
_alias("pgup", "pageup")
_add("left", 0x4B, 0x25, extended=True)
_add("right", 0x4D, 0x27, extended=True)
_add("end", 0x4F, 0x23, extended=True)
_add("down", 0x50, 0x28, extended=True)
_add("pagedown", 0x51, 0x22, extended=True)
_alias("pgdn", "pagedown")
_add("insert", 0x52, 0x2D, extended=True)
_add("ins", 0x52, 0x2D, extended=True)
_add("delete", 0x53, 0x2E, extended=True)
_alias("del", "delete")
_add("f11", 0x57, 0x7A)
_add("f12", 0x58, 0x7B)
_add("win", 0x5B, 0x5B, extended=True)
_alias("winleft", "win")
_add("winright", 0x5C, 0x5C, extended=True)
_add("apps", 0x5D, 0x5D, extended=True)
_add("shiftright", 0x36, 0xA1)
_add("ctrlright", 0x1D, 0xA3, extended=True)
_add("altright", 0x38, 0xA5, extended=True)

# Punctuation.  Scan code plus the US-layout virtual key of the unshifted glyph.
for _name, _scan, _virtual_key in (
    ("`", 0x29, 0xC0), ("~", 0x29, 0xC0),
    ("-", 0x0C, 0xBD), ("_", 0x0C, 0xBD),
    ("=", 0x0D, 0xBB), ("+", 0x0D, 0xBB),
    ("[", 0x1A, 0xDB), ("{", 0x1A, 0xDB),
    ("]", 0x1B, 0xDD), ("}", 0x1B, 0xDD),
    ("\\", 0x2B, 0xDC), ("|", 0x2B, 0xDC),
    (";", 0x27, 0xBA), (":", 0x27, 0xBA),
    ("'", 0x28, 0xDE), ('"', 0x28, 0xDE),
    (",", 0x33, 0xBC), ("<", 0x33, 0xBC),
    (".", 0x34, 0xBE), (">", 0x34, 0xBE),
    ("/", 0x35, 0xBF), ("?", 0x35, 0xBF),
):
    _add(_name, _scan, _virtual_key)

# Numeric keypad: numpad1..numpad9 then numpad0, in key order.
for _digit, _scan in zip(range(1, 10), (0x4F, 0x50, 0x51, 0x4B, 0x4C, 0x4D, 0x47, 0x48, 0x49)):
    _add(f"numpad{_digit}", _scan, 0x60 + _digit)
_add("numpad0", 0x52, 0x60)
_add("divide", 0x35, 0x6F, extended=True)
_add("multiply", 0x37, 0x6A)
_add("subtract", 0x4A, 0x6D)
_add("add", 0x4E, 0x6B)
_add("decimal", 0x53, 0x6E)
_add("numpadenter", 0x1C, 0x0D, extended=True)

# Mouse buttons are not keys, but they travel through the same action lists.
MOUSE_BUTTONS = ("left", "middle", "right")
MOUSE_BUTTON_ALIASES = {"LMB": "left", "MMB": "middle", "RMB": "right",
                        "lb": "left", "mb": "middle", "rb": "right",
                        "left": "left", "middle": "middle", "right": "right"}


def key_code(name: str) -> KeyCode | None:
    """Look up a key by canonical input name, case-insensitively."""
    lowered = name.lower()
    return KEYS.get(lowered)


def mouse_button(name: str) -> str | None:
    """Return ``left``/``middle``/``right`` for a protocol or input button name."""
    return MOUSE_BUTTON_ALIASES.get(name) or MOUSE_BUTTON_ALIASES.get(name.upper())


def is_mouse_button(name: str) -> bool:
    return mouse_button(name) is not None
