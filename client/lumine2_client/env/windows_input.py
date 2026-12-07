# Adapted from PyDirectInput (https://github.com/learncodebygaming/pydirectinput),
# Copyright (c) 2020 Ben Johnson, MIT License, which includes code derived from
# PyAutoGUI, Copyright (c) 2014 Al Sweigart, BSD 3-Clause License.
# Modified by Lumine 2 contributors. The upstream license text is reproduced below.
#
# MIT License
#
# Copyright (c) 2020 Ben Johnson
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
#
# PyAutoGUI is Copyright (c) 2014, Al Sweigart
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met:
#
# * Redistributions of source code must retain the above copyright notice, this
#   list of conditions and the following disclaimer.
#
# * Redistributions in binary form must reproduce the above copyright notice,
#   this list of conditions and the following disclaimer in the documentation
#   and/or other materials provided with the distribution.
#
# * Neither the name of the PyAutoGUI nor the names of its
#   contributors may be used to endorse or promote products derived from
#   this software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
# DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
# FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
# DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
# SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
# CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
# OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
# OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
"""Windows scan-code keyboard and relative mouse input, adapted from PyDirectInput."""

import ctypes
import sys

from lumine2_client.env import keymap

MAPVK_VK_TO_VSC = 0
EXTENDED_KEY_OFFSET = 1024
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120
MOUSE_BUTTON_FLAGS = {"left": (0x0002, 0x0004), "middle": (0x0020, 0x0040), "right": (0x0008, 0x0010)}

# Backwards-compatible view of the shared key table, with the extended bit
# folded in as +1024 (this module's historical encoding). The table itself lives
# in keymap so the driver and hardware backends agree with SendInput.
KEYBOARD_MAPPING = {
    name: code.scan_code + (EXTENDED_KEY_OFFSET if code.extended else 0)
    for name, code in keymap.KEYS.items()
}

# C struct redefinitions

PUL = ctypes.POINTER(ctypes.c_ulong)


class KeyBdInput(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort),
                ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", PUL)]


class HardwareInput(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_ulong),
                ("wParamL", ctypes.c_short),
                ("wParamH", ctypes.c_ushort)]


class MouseInput(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long),
                ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", PUL)]


class Input_I(ctypes.Union):
    _fields_ = [("ki", KeyBdInput),
                ("mi", MouseInput),
                ("hi", HardwareInput)]


class Input(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong),
                ("ii", Input_I)]


_send_input = None


def _send_input_fn():
    """Resolve ``user32!SendInput`` on first use so importing stays portable."""
    global _send_input
    if _send_input is None:
        if sys.platform != "win32":
            raise RuntimeError("SendInput is only available on Windows")
        _send_input = ctypes.windll.user32.SendInput
    return _send_input


def set_key(key, pressed):
    """Press or release one key; report whether Windows accepted the event."""
    code = keymap.key_code(key)
    if code is None:
        return False
    flags = KEYEVENTF_SCANCODE | (0 if pressed else KEYEVENTF_KEYUP)
    if code.extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    extra = ctypes.c_ulong(0)
    payload = Input_I()
    payload.ki = KeyBdInput(0, code.scan_code, flags, 0, ctypes.pointer(extra))
    command = Input(ctypes.c_ulong(1), payload)
    return _send_input_fn()(1, ctypes.pointer(command), ctypes.sizeof(command)) == 1


def _send_mouse(dx, dy, data, flags):
    extra = ctypes.c_ulong(0)
    payload = Input_I()
    payload.mi = MouseInput(dx, dy, data, flags, 0, ctypes.pointer(extra))
    command = Input(ctypes.c_ulong(0), payload)
    return _send_input_fn()(1, ctypes.pointer(command), ctypes.sizeof(command)) == 1


def set_mouse_button(button, pressed):
    down, up = MOUSE_BUTTON_FLAGS[button]
    return _send_mouse(0, 0, 0, down if pressed else up)


def move_mouse(dx, dy):
    return _send_mouse(dx, dy, 0, MOUSEEVENTF_MOVE)


def scroll(clicks):
    return _send_mouse(0, 0, clicks * WHEEL_DELTA, MOUSEEVENTF_WHEEL)
