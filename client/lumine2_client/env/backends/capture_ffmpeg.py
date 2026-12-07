"""Frame source driven by an ``ffmpeg`` child process.

Chosen over a native capture API because the same class covers every link in
the chain an AI player actually needs:

* ``dshow`` / ``msmf``  - a UVC HDMI capture card on the machine running the
  client (game -> HDMI splitter -> card -> USB).
* ``rtsp`` / ``udp`` / ``srt`` - a stream pushed by the game machine or by a
  capture box on the LAN, so the machine that reads pixels is not the machine
  that renders them.
* ``avfoundation`` - a developer's Mac, for working on the loop without a
  Windows box.
* ``lavfi`` - a synthetic source, so the pipeline has a test that needs no
  hardware at all (``testsrc2=size=1280x720:rate=30``).

What this buys over Windows Graphics Capture: the game never sees a capture
request.  No ``SetWindowDisplayAffinity`` black frame, no compositor session
attached to the game's process, nothing for an anti-cheat to attribute to a
screenshot tool.  What it costs: one display output, one capture device, and
roughly one frame of latency (60-100 ms for a typical UVC card) that the
desktop-copy path does not pay.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import cast

import numpy as np

from lumine2_client.env.backends.base import BackendError

# Keep the decoder honest. Without these, ffmpeg fills an input buffer before
# emitting the first frame and then runs ahead of the display, which shows up as
# a growing lag between what the model sees and what the game is doing.
LOW_LATENCY_INPUT_FLAGS = ["-fflags", "nobuffer", "-flags", "low_delay",
                           "-probesize", "32", "-analyzeduration", "0"]

DEFAULT_SIZE = (1920, 1080)
_SIZE_IN_STREAM = re.compile(r"(?:\s|,)(\d{2,5})x(\d{2,5})(?:\s|,)")


def _ffmpeg_path(explicit: str | None = None) -> str:
    candidate = explicit or shutil.which("ffmpeg")
    if not candidate:
        raise BackendError(
            "ffmpeg not found. Install it (winget install Gyan.FFmpeg on Windows, "
            "brew install ffmpeg on macOS) or pass --capture-ffmpeg <path>.")
    return candidate


def list_devices(ffmpeg: str | None = None) -> list[str]:
    """Return capture device names ffmpeg can open on this machine.

    Used by the CLI to tell the operator what to put in ``--capture-device``
    instead of making them guess.  Never raises: an unparseable or failing probe
    yields an empty list.
    """
    binary = ffmpeg or shutil.which("ffmpeg")
    if not binary:
        return []
    if sys.platform == "win32":
        command = [binary, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"]
    elif sys.platform == "darwin":
        command = [binary, "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""]
    else:
        command = [binary, "-hide_banner", "-f", "v4l2", "-list_devices", "true", "-i", ""]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    output = (result.stderr or "") + (result.stdout or "")
    names = []
    for line in output.splitlines():
        line = line.strip()
        # dshow:  [dshow @ 0000] "USB Video" (video)
        # avfoundation:  [0] USB Video
        if "(video)" in line and line.count('"') >= 2:
            names.append(line.split('"')[1])
        elif sys.platform == "darwin" and line.startswith("[") and "]" in line:
            tail = line.split("]", 1)[1].strip()
            if tail and "AVFoundation video devices" not in line:
                names.append(tail)
    return names


class FFmpegCapture:
    """Deliver frames decoded from an ffmpeg input while playing a game.

    Parameters
    ----------
    source:
        What to open.  For ``dshow``/``msmf``/``avfoundation`` this is the
        device name or index (see :func:`list_devices`); for ``rtsp``/``udp``/
        ``srt``/``file`` it is the URL or path; for ``lavfi`` it is a filter
        graph such as ``testsrc2=size=1280x720:rate=30``.
    input_format:
        ffmpeg demuxer to use.  ``auto`` infers it from ``source``.
    size:
        Resolution the capture device is asked for, and the expected decoded
        size.  ``None`` probes it with ffprobe.
    scale:
        Optional output size.  Scaling inside ffmpeg is cheaper than doing it
        per frame in Python and lets the reader thread assume fixed dimensions.
    """

    name = "ffmpeg"
    requires_foreground = False

    def __init__(self, source: str | None = None, *, input_format: str = "auto",
                 device: str | None = None, size: tuple[int, int] | None = DEFAULT_SIZE,
                 framerate: int = 60, scale: tuple[int, int] | None = None,
                 ffmpeg: str | None = None, extra_input_args: tuple[str, ...] = (),
                 read_timeout: float = 5.0, stderr_path: str | None = None):
        if device and not source:
            source = device
        if not source:
            raise BackendError(
                "No capture source given. Pass --capture-device <name> (see "
                "--list-capture-devices), a stream URL such as udp://0.0.0.0:5000, "
                "or a synthetic source such as testsrc2=size=1280x720:rate=30.")
        self.source = source
        self.input_format = self._infer_format(input_format, source)
        self.size = tuple(size) if size else None
        self.framerate = int(framerate)
        self.scale = tuple(scale) if scale else None
        self.ffmpeg = ffmpeg
        self.extra_input_args = tuple(extra_input_args)
        self.read_timeout = read_timeout
        self.stderr_path = stderr_path
        self._process: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._stderr_handle = None
        self._out_size = self.scale or self.size
        self._frames = 0

    # -- construction helpers -------------------------------------------------

    @staticmethod
    def _infer_format(input_format: str, source: str) -> str:
        if input_format and input_format != "auto":
            return input_format
        lowered = source.lower()
        for scheme in ("rtsp", "udp", "srt", "rtmp", "http", "https", "file"):
            if lowered.startswith(f"{scheme}://"):
                return scheme
        if lowered.startswith(("testsrc", "smptebars", "color=", "nullsrc")):
            return "lavfi"
        if sys.platform == "win32":
            return "dshow"
        if sys.platform == "darwin":
            return "avfoundation"
        return "v4l2"

    def _input_args(self) -> list[str]:
        """Demuxer-specific arguments that precede ``-i``."""
        fmt = self.input_format
        width, height = self.size or (0, 0)
        has_size = bool(self.size)
        if fmt == "dshow":
            args = ["-f", "dshow", "-rtbufsize", "256M"]
            if has_size:
                args += ["-video_size", f"{width}x{height}"]
            args += ["-framerate", str(self.framerate), "-i", f"video={self.source}"]
            return args
        if fmt == "msmf":
            args = ["-f", "msmf"]
            if has_size:
                args += ["-video_size", f"{width}x{height}"]
            args += ["-framerate", str(self.framerate), "-i", self.source]
            return args
        if fmt == "avfoundation":
            args = ["-f", "avfoundation"]
            if has_size:
                args += ["-video_size", f"{width}x{height}"]
            args += ["-framerate", str(self.framerate), "-i", self.source]
            return args
        if fmt == "v4l2":
            args = ["-f", "v4l2"]
            if has_size:
                args += ["-video_size", f"{width}x{height}"]
            args += ["-framerate", str(self.framerate), "-i", self.source]
            return args
        if fmt == "lavfi":
            return ["-f", "lavfi", "-i", self.source]
        if fmt == "file":
            return ["-re", "-i", self.source]
        # rtsp/udp/srt/rtmp/http: ffmpeg probes the container itself. "nobuffer"
        # and a tiny probe size are what keep a live stream live.
        return [*LOW_LATENCY_INPUT_FLAGS, "-i", self.source]

    def _ffprobe_path(self) -> str | None:
        """ffprobe usually ships next to ffmpeg; look there before PATH."""
        binary = self.ffmpeg or shutil.which("ffmpeg")
        if binary:
            suffix = ".exe" if os.name == "nt" else ""
            sibling = Path(binary).with_name(f"ffprobe{suffix}")
            if sibling.is_file():
                return str(sibling)
        return shutil.which("ffprobe")

    def _probe_size(self) -> tuple[int, int]:
        """Ask the source how big its frames are.

        ffprobe is preferred, but plenty of ffmpeg builds (including portable
        single-binary ones) ship without it, so fall back to ffmpeg's own stream
        banner: ``ffmpeg -i <input>`` prints ``..., 1920x1080, ...`` before it
        complains about the missing output file.
        """
        ffprobe = self._ffprobe_path()
        if ffprobe:
            command = [ffprobe, "-v", "error", "-select_streams", "v:0",
                       "-show_entries", "stream=width,height", "-of", "csv=p=0",
                       *self._input_args()]
            try:
                result = subprocess.run(command, capture_output=True, text=True, timeout=15)
            except (OSError, subprocess.SubprocessError) as exc:
                raise BackendError(f"ffprobe failed for {self.source!r}: {exc}") from exc
            for token in (result.stdout or "").replace(" ", "").splitlines():
                parts = token.split(",")
                if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                    return int(parts[0]), int(parts[1])
        binary = _ffmpeg_path(self.ffmpeg)
        command = [binary, "-hide_banner", *self._input_args()]
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as exc:
            raise BackendError(f"ffmpeg could not open {self.source!r}: {exc}") from exc
        for line in (result.stderr or "").splitlines():
            if "Video:" not in line:
                continue
            match = _SIZE_IN_STREAM.search(line)
            if match:
                return int(match.group(1)), int(match.group(2))
        raise BackendError(
            f"Could not determine the frame size of {self.source!r}: "
            f"{(result.stderr or '').strip()[:200] or 'no output'}")

    def command(self) -> list[str]:
        """The exact ffmpeg argv, for logging and for tests."""
        if self._out_size is None:
            self.size = self._probe_size()
            self._out_size = self.scale or self.size
        command = [_ffmpeg_path(self.ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin"]
        command += self._input_args()
        command += list(self.extra_input_args)
        if self.scale:
            command += ["-vf", f"scale={self.scale[0]}:{self.scale[1]}"]
        command += ["-fps_mode", "passthrough", "-pix_fmt", "bgr24",
                    "-f", "rawvideo", "pipe:1"]
        return command

    # -- lifecycle ------------------------------------------------------------

    def describe(self) -> str:
        return f"ffmpeg/{self.input_format} source={self.source!r} size={self._out_size}"

    def start(self, on_frame, on_closed) -> None:
        command = self.command()
        stderr_target = subprocess.DEVNULL
        if self.stderr_path:
            self._stderr_handle = open(self.stderr_path, "wb")
            stderr_target = self._stderr_handle
        try:
            self._process = subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=stderr_target,
                bufsize=0, stdin=subprocess.DEVNULL)
        except OSError as exc:
            raise BackendError(f"Could not start ffmpeg: {exc}") from exc
        self._stop.clear()
        self._thread = threading.Thread(target=self._read_loop, args=(on_frame, on_closed),
                                        name="ffmpeg-capture", daemon=True)
        self._thread.start()

    def _read_loop(self, on_frame, on_closed) -> None:
        if self._out_size is None:
            on_closed()
            return
        width, height = self._out_size
        frame_bytes = width * height * 3
        buffer = bytearray(frame_bytes)
        view = memoryview(buffer)
        stream = cast("io.BufferedReader | None", self._process.stdout if self._process else None)
        try:
            while not self._stop.is_set():
                offset = 0
                while offset < frame_bytes:
                    if stream is None:
                        return
                    read = stream.readinto(view[offset:])
                    if not read:
                        return  # ffmpeg exited or the pipe closed
                    offset += read
                # The buffer is reused every frame, so hand out a copy: the
                # environment stores the frame and the next read overwrites this.
                frame = np.frombuffer(bytes(buffer), dtype=np.uint8).reshape(height, width, 3)
                self._frames += 1
                on_frame(frame)
        except (ValueError, OSError):
            # Reading from a closed pipe after stop() is expected, not an error.
            pass
        finally:
            view.release()
            on_closed()

    def stop(self) -> None:
        self._stop.set()
        process, self._process = self._process, None
        if process is not None:
            try:
                process.terminate()
                process.wait(timeout=2)
            except (subprocess.TimeoutExpired, OSError):
                try:
                    process.kill()
                except OSError:
                    pass
            if process.stdout is not None:
                try:
                    process.stdout.close()
                except OSError:
                    pass
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)
        if self._stderr_handle is not None:
            try:
                self._stderr_handle.close()
            except OSError:
                pass
            self._stderr_handle = None

    def __del__(self):
        try:
            self.stop()
        except Exception:
            pass

    def stats(self) -> dict:
        return {"frames": self._frames, "size": self._out_size,
                "source": self.source, "format": self.input_format,
                "stopped_at": time.time() if self._stop.is_set() else None}
