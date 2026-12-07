"""Windows Graphics Capture backend (the upstream default).

The client asks the desktop compositor for frames of one monitor.  Cheap and
low latency because DWM already has the pixels, but it is a capture *request*
issued by a process: a window that sets ``WDA_EXCLUDEFROMCAPTURE`` comes back
black, and any anti-cheat that enumerates capture sessions can see who asked.

Kept as the default so behaviour is unchanged until the operator opts in.
"""

from __future__ import annotations

from lumine2_client.env.backends.base import BackendError


class WGCCapture:
    name = "wgc"
    requires_foreground = True

    def __init__(self, monitor_index: int = 1, cursor_capture: bool = True):
        self.monitor_index = monitor_index
        self.cursor_capture = cursor_capture
        self._control = None

    def describe(self) -> str:
        return f"wgc monitor_index={self.monitor_index} cursor={self.cursor_capture}"

    def start(self, on_frame, on_closed) -> None:
        try:
            from windows_capture import WindowsCapture, Frame, InternalCaptureControl
        except ImportError as exc:
            raise BackendError(
                "windows-capture is not installed. Run "
                "`pip install \"windows-capture>=2.0,<3\"`.") from exc

        closed_handler = on_closed
        capture = WindowsCapture(cursor_capture=self.cursor_capture,
                                 monitor_index=self.monitor_index)

        @capture.event
        def on_frame_arrived(frame: Frame, capture_control: InternalCaptureControl):
            on_frame(frame.convert_to_bgr().frame_buffer)

        @capture.event
        def on_capture_closed():
            closed_handler()

        self._control = capture.start_free_threaded()

    def stop(self) -> None:
        control, self._control = self._control, None
        if control is not None:
            control.stop()
