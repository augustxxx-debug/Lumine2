"""Factories for the capture and input backends.

Both chains are selected by name so a deployment can be reconfigured from
``config.json`` or the command line without touching the environment.  The
defaults are the upstream behaviour (Windows Graphics Capture + ``SendInput``),
so an unmodified configuration runs exactly as it did before this package
existed.
"""

from __future__ import annotations

from lumine2_client.env.backends.base import BackendError, CaptureBackend, InputBackend

CAPTURE_BACKENDS = ("wgc", "dxgi", "ffmpeg")
INPUT_BACKENDS = ("sendinput", "interception", "kmbox")

# Friendly aliases: an operator asking for "hdmi" means "read a capture card with
# ffmpeg", which is the same code path as reading a network stream.
CAPTURE_ALIASES = {"hdmi": "ffmpeg", "capture-card": "ffmpeg", "stream": "ffmpeg",
                   "desktop-duplication": "dxgi", "desktop": "wgc"}
INPUT_ALIASES = {"driver": "interception", "hid": "kmbox", "hardware": "kmbox"}


def create_capture_backend(name: str | None, **options) -> CaptureBackend:
    """Build a capture backend by name; ``None`` keeps the upstream default."""
    resolved = (name or "wgc").strip().lower()
    resolved = CAPTURE_ALIASES.get(resolved, resolved)
    if resolved == "wgc":
        from lumine2_client.env.backends.capture_wgc import WGCCapture

        return WGCCapture(**options)
    if resolved == "dxgi":
        from lumine2_client.env.backends.capture_dxgi import DXGICapture

        return DXGICapture(**options)
    if resolved == "ffmpeg":
        from lumine2_client.env.backends.capture_ffmpeg import FFmpegCapture

        return FFmpegCapture(**options)
    raise BackendError(
        f"Unknown capture backend {name!r}. Available: {', '.join(CAPTURE_BACKENDS)} "
        f"(aliases: {', '.join(sorted(CAPTURE_ALIASES))}).")


def create_input_backend(name: str | None, **options) -> InputBackend:
    """Build an input backend by name; ``None`` keeps the upstream default."""
    resolved = (name or "sendinput").strip().lower()
    resolved = INPUT_ALIASES.get(resolved, resolved)
    if resolved == "sendinput":
        from lumine2_client.env.backends.input_sendinput import SendInputBackend

        return SendInputBackend(**options)
    if resolved == "interception":
        from lumine2_client.env.backends.input_interception import InterceptionBackend

        return InterceptionBackend(**options)
    if resolved == "kmbox":
        from lumine2_client.env.backends.input_kmbox import KmBoxNetBackend

        return KmBoxNetBackend(**options)
    raise BackendError(
        f"Unknown input backend {name!r}. Available: {', '.join(INPUT_BACKENDS)} "
        f"(aliases: {', '.join(sorted(INPUT_ALIASES))}).")


def focus_mode_for(backend: CaptureBackend, requested: str | None = None) -> str:
    """Decide whether the environment must police the foreground window.

    A source that reads the local desktop needs the game in front, because input
    still lands on whatever window is focused.  A source that reads an external
    signal (capture card, network stream) does not - the operator may alt-tab.
    """
    mode = (requested or "auto").strip().lower()
    if mode in {"enforce", "off"}:
        return mode
    if mode != "auto":
        raise BackendError(f"Unknown focus policy {requested!r}; use auto, enforce or off.")
    return "enforce" if getattr(backend, "requires_foreground", True) else "off"
