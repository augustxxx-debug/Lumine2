"""Contracts shared by the capture and input backends.

The upstream client hard-codes one capture path (Windows Graphics Capture, same
machine) and one input path (``SendInput``).  Both leak information about the
agent to the game: WGC asks the desktop compositor for frames, and ``SendInput``
marks every event with ``LLKHF_INJECTED``.  This package turns both into
pluggable strategies so a deployment can pick the least visible combination for
the game it is playing.

Nothing in here imports a Windows-only module at import time; heavy or
platform-specific imports happen inside ``start()``/``__init__`` of the concrete
backend.  That keeps the package importable for tests and for tooling on
non-Windows hosts.
"""

from __future__ import annotations

from typing import Callable, Protocol, runtime_checkable

import numpy as np

FrameCallback = Callable[[np.ndarray], None]
"""(frame) -> None.  Called from the backend's reader thread with a fresh BGR frame."""

ClosedCallback = Callable[[], None]
"""() -> None.  Called once when the backend stops delivering frames."""


class BackendError(RuntimeError):
    """A backend could not start, or died while running."""


@runtime_checkable
class CaptureBackend(Protocol):
    """A source of screen frames.

    Implementations must call ``on_frame`` for every decoded frame with a
    ``uint8`` BGR array, and ``on_closed`` when frames stop for good.  Both
    callbacks are invoked from a background thread and must be cheap and
    thread-safe.
    """

    name: str

    requires_foreground: bool
    """Whether the client must keep the game window focused for this source.

    True for sources that read the local desktop: input still lands on whatever
    window is in front, so focus has to be policed.  False for sources that look
    at a signal the game cannot see (capture card, network stream), where focus
    may still matter for gameplay but not for correctness of the feed.
    """

    def start(self, on_frame: FrameCallback, on_closed: ClosedCallback) -> None:
        """Begin delivering frames; raise ``BackendError`` if it cannot."""

    def stop(self) -> None:
        """Stop delivering frames and release the device.  Idempotent."""

    def describe(self) -> str:
        """One line for the startup log."""
        ...


@runtime_checkable
class InputBackend(Protocol):
    """An input injection path.

    Every method returns ``True`` when the OS accepted the event, ``False`` when
    it refused it, and raises for conditions the caller cannot recover from (for
    example a missing driver at construction time).
    """

    name: str

    def set_key(self, key: str, pressed: bool) -> bool:
        """Press or release a keyboard key by protocol name (``"w"``, ``"shift"``)."""
        ...

    def set_mouse_button(self, button: str, pressed: bool) -> bool:
        """Press or release ``"left"`` / ``"middle"`` / ``"right"``."""
        ...

    def move_mouse(self, dx: int, dy: int) -> bool:
        """Move the pointer by a relative amount in pixels."""
        ...

    def scroll(self, clicks: int) -> bool:
        """Scroll the wheel; positive is up, one click is 120 units."""
        ...

    def close(self) -> None:
        """Release devices and any driver context.  Idempotent."""
