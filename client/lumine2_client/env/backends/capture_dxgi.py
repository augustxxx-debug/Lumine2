"""Desktop Duplication (DXGI) backend - the "mirror the screen" option in software.

This is the closest thing to an HDMI mirror that needs no capture hardware.  The
Desktop Duplication API hands back what the GPU actually scanned out to a monitor
- the same composed image an HDMI splitter would carry - instead of asking the
compositor for a window's pixels the way Windows Graphics Capture does.  In
practice that means:

* it keeps working in exclusive full-screen mode and through alt-tab,
* it does not open a capture session against the game's window,
* it runs at 240 Hz+ with a single frame of latency (WGC typically costs more).

What it does **not** do is hide the reader: DXGI duplication is still a process
on the game machine asking the OS for pixels.  Titles that set
``WDA_EXCLUDEFROMCAPTURE`` come back as an all-black frame, which this backend
detects and reports instead of feeding the model a black screen.

Requires ``bettercam`` (an actively maintained fork of ``dxcam``; both wrap
``IDXGIOutputDuplication``).
"""

from __future__ import annotations

import sys
import threading
import time

import numpy as np

from lumine2_client.env.backends.base import BackendError

# How long a fresh capture may stay uniformly black before we call it a blocked
# window rather than a dark scene.  Games at load screens are dark but not flat.
BLACKOUT_SECONDS = 2.0
BLACKOUT_MEAN = 1.5
BLACKOUT_STD = 0.5


class DXGICapture:
    name = "dxgi"
    requires_foreground = True

    def __init__(self, monitor_index: int = 1, device_index: int = 0,
                 target_fps: int = 60, output_color: str = "BGR",
                 region: tuple[int, int, int, int] | None = None,
                 detect_blackout: bool = True):
        if sys.platform != "win32":
            raise BackendError("The dxgi backend requires Windows")
        self.monitor_index = monitor_index
        self.device_index = device_index
        self.target_fps = target_fps
        self.output_color = output_color
        self.region = region
        self.detect_blackout = detect_blackout
        self.error: BaseException | None = None
        self._camera = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._frames = 0

    def describe(self) -> str:
        region = "full-output" if not self.region else f"region={self.region}"
        return (f"dxgi output={self.monitor_index - 1} device={self.device_index} "
                f"{region} fps<={self.target_fps}")

    def start(self, on_frame, on_closed) -> None:
        try:
            import bettercam
        except ImportError as exc:
            raise BackendError(
                "bettercam is not installed. Run `pip install bettercam` "
                "(it needs opencv-python, already a client dependency).") from exc
        # Windows Graphics Capture numbers monitors from 1; DXGI numbers outputs
        # from 0 within a device.
        self._camera = bettercam.create(
            device_idx=self.device_index,
            output_idx=max(0, self.monitor_index - 1),
            output_color=self.output_color,
        )
        if self._camera is None:
            raise BackendError(
                f"No DXGI output {self.monitor_index - 1} on device {self.device_index}. "
                "Run `python -c \"import bettercam; bettercam.output_info()\"` to list them.")
        self._camera.start(target_fps=self.target_fps, region=self.region, video_mode=True)
        self._stop.clear()
        self._thread = threading.Thread(target=self._read_loop, args=(on_frame, on_closed),
                                        name="dxgi-capture", daemon=True)
        self._thread.start()

    def _read_loop(self, on_frame, on_closed) -> None:
        started = time.monotonic()
        black_frames = 0
        try:
            while not self._stop.is_set():
                frame = self._camera.get_latest_frame()
                if frame is None:
                    continue
                if self.detect_blackout:
                    if float(frame.mean()) < BLACKOUT_MEAN and float(frame.std()) < BLACKOUT_STD:
                        black_frames += 1
                        elapsed = time.monotonic() - started
                        if black_frames >= 2 and elapsed >= BLACKOUT_SECONDS:
                            raise BackendError(
                                "Desktop Duplication returns an all-black frame. The game "
                                "window is likely excluded from capture "
                                "(SetWindowDisplayAffinity/WDA_EXCLUDEFROMCAPTURE), which "
                                "blocks every software capture path on Windows. Use the "
                                "ffmpeg backend with a stream source, or capture on another "
                                "machine.")
                    else:
                        black_frames = 0
                self._frames += 1
                on_frame(np.ascontiguousarray(frame))
        except BaseException as exc:  # propagated through ``error`` before closing
            if not self._stop.is_set():
                self.error = exc
        finally:
            on_closed()

    def stop(self) -> None:
        self._stop.set()
        camera, self._camera = self._camera, None
        if camera is not None:
            try:
                camera.stop()
            except Exception:
                pass
            try:
                del camera
            except Exception:
                pass
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)

    def stats(self) -> dict:
        return {"frames": self._frames, "output": self.monitor_index - 1,
                "error": None if self.error is None else str(self.error)}
