"""Contract tests for the pluggable capture and input backends.

These run on any OS: nothing here imports a Windows-only module at import time,
which is the point of the refactor.  The one heavyweight test (decoding real
frames through ffmpeg) skips itself when ffmpeg is unavailable.
"""

from __future__ import annotations

import json
import shutil
import threading
import time

import numpy as np
import pytest

from lumine2_client.env import keymap
from lumine2_client.env.backends import (CAPTURE_ALIASES, INPUT_ALIASES,
                                         create_capture_backend, create_input_backend,
                                         focus_mode_for)
from lumine2_client.env.backends.base import BackendError
from lumine2_client.model.action_protocol import FORMAT_MAPPING

MOUSE_PROTOCOL_KEYS = {"LMB", "MMB", "RMB"}


def test_every_protocol_key_has_a_hardware_code():
    """The action protocol must never name a key the backends cannot press."""
    missing = [canonical for canonical in FORMAT_MAPPING.values()
               if canonical not in MOUSE_PROTOCOL_KEYS and keymap.key_code(canonical) is None]
    assert missing == []


def test_key_codes_are_plausible():
    for name, code in keymap.KEYS.items():
        assert 0 <= code.scan_code <= 0xFF, name
        assert 0 <= code.virtual_key <= 0xFF, name
    # Extended keys must be flagged; arrows are the classic case.
    assert keymap.key_code("up").extended is True
    assert keymap.key_code("w").extended is False
    # Shifted symbols share a scan code with their unshifted partner.
    assert keymap.key_code("!").scan_code == keymap.key_code("1").scan_code


def test_mouse_button_names():
    assert keymap.mouse_button("LMB") == "left"
    assert keymap.mouse_button("right") == "right"
    assert keymap.mouse_button("nope") is None


def test_factories_resolve_aliases_and_reject_unknown_names():
    assert CAPTURE_ALIASES["hdmi"] == "ffmpeg"
    assert INPUT_ALIASES["driver"] == "interception"
    with pytest.raises(BackendError):
        create_capture_backend("nonsense")
    with pytest.raises(BackendError):
        create_input_backend("nonsense")


def test_focus_mode_follows_the_capture_source():
    class LocalDesktop:
        requires_foreground = True

    class ExternalSignal:
        requires_foreground = False

    assert focus_mode_for(LocalDesktop()) == "enforce"
    assert focus_mode_for(ExternalSignal()) == "off"
    assert focus_mode_for(LocalDesktop(), "off") == "off"
    assert focus_mode_for(ExternalSignal(), "enforce") == "enforce"
    with pytest.raises(BackendError):
        focus_mode_for(LocalDesktop(), "sometimes")


def test_ffmpeg_command_for_a_capture_card_is_low_latency():
    backend = create_capture_backend(
        "hdmi", source="USB Video", input_format="dshow",
        size=(1920, 1080), framerate=60, ffmpeg="/opt/ffmpeg")
    command = backend.command()
    assert command[0] == "/opt/ffmpeg"
    assert "-f" in command and "dshow" in command
    assert "video=USB Video" in command
    assert "1920x1080" in command
    # Raw BGR on stdout is the contract with the reader thread.
    assert command[-4:] == ["-f", "rawvideo", "pipe:1"] or "bgr24" in command


def test_ffmpeg_command_for_a_network_stream_buffers_nothing():
    backend = create_capture_backend("stream", source="udp://0.0.0.0:5000",
                                     size=(1280, 720))
    assert backend.input_format == "udp"
    command = backend.command()
    assert "-fflags" in command and "nobuffer" in command
    assert "udp://0.0.0.0:5000" in command


def test_ffmpeg_rejects_an_empty_source():
    with pytest.raises(BackendError):
        create_capture_backend("ffmpeg")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_ffmpeg_backend_decodes_real_frames():
    """End-to-end proof that the reader loop delivers usable frames."""
    backend = create_capture_backend(
        "ffmpeg", source="testsrc2=size=640x360:rate=30", input_format="lavfi",
        size=None, scale=None)
    frames = []
    closed = threading.Event()
    backend.start(lambda frame: frames.append(frame), closed.set)
    try:
        deadline = time.monotonic() + 10
        while len(frames) < 5 and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        backend.stop()
    assert len(frames) >= 5
    first = frames[0]
    assert first.shape == (360, 640, 3)
    assert first.dtype == np.uint8
    assert closed.wait(2.0)


def _fake_backends(monkeypatch, requires_foreground, recorder):
    from lumine2_client.env import game_env

    class FakeCapture:
        name = "fake-capture"

        def __init__(self, **options):
            self.options = options
            self.requires_foreground = requires_foreground
            self.frames = 0

        def describe(self):
            return f"fake-capture options={self.options}"

        def start(self, on_frame, on_closed):
            self.on_frame = on_frame
            self.on_closed = on_closed

        def stop(self):
            recorder.append(("capture-stop",))

    class FakeInput:
        name = "fake-input"

        def set_key(self, key, pressed):
            recorder.append(("key", key, pressed))
            return True

        def set_mouse_button(self, button, pressed):
            recorder.append(("button", button, pressed))
            return True

        def move_mouse(self, dx, dy):
            recorder.append(("move", dx, dy))
            return True

        def scroll(self, clicks):
            recorder.append(("scroll", clicks))
            return True

        def close(self):
            recorder.append(("input-close",))

    monkeypatch.setattr(game_env, "create_capture_backend", lambda name, **kw: FakeCapture(**kw))
    monkeypatch.setattr(game_env, "create_input_backend", lambda name, **kw: FakeInput())


def test_env_uses_backends_and_frames_flow(monkeypatch):
    recorder = []
    _fake_backends(monkeypatch, requires_foreground=False, recorder=recorder)
    from lumine2_client.env import game_env

    env = game_env.GeneralGameEnv(obs_fps=5, action_fps=30, monitor_index=1,
                                  stop_event=threading.Event(),
                                  capture_backend="ffmpeg", input_backend="sendinput")
    try:
        # An external capture source means focus is not policed.
        assert env.focus_mode == "off"
        assert env.continuity_focus() == 1
        assert env.refocus_game_window() is False

        env.capture.on_frame(np.full((72, 128, 3), 7, dtype=np.uint8))
        frame, metadata = env._read_observation()
        assert frame.shape == (72, 128, 3)
        assert metadata["observation_frame_id"] == 1

        env._set_key("w", True)
        env._set_key("LMB", True)
        assert ("key", "w", True) in recorder
        assert ("button", "left", True) in recorder

        env._execute_one_step(((5, -3, 120), ["w"]))
        assert ("move", 5, -3) in recorder
        assert ("scroll", 120) in recorder
    finally:
        env.close()
    assert ("capture-stop",) in recorder
    assert ("input-close",) in recorder


def test_env_policies_focus_for_a_desktop_source(monkeypatch):
    recorder = []
    _fake_backends(monkeypatch, requires_foreground=True, recorder=recorder)
    from lumine2_client.env import game_env

    env = game_env.GeneralGameEnv(obs_fps=5, action_fps=30, stop_event=threading.Event())
    try:
        assert env.focus_mode == "enforce"
    finally:
        env.close()


def test_config_accepts_and_validates_runtime_section(tmp_path):
    from lumine2_client.config import read_config

    good = {"default_instruction": "x", "default_handoff_release_keys": ["W"],
            "runtime": {"capture": {"backend": "ffmpeg", "device": "USB Video"},
                        "input": {"backend": "interception"}, "focus": "auto"}}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(good), encoding="utf-8")
    config = read_config(path, known_games=[])
    assert config["runtime"]["capture"]["backend"] == "ffmpeg"

    bad_focus = dict(good, runtime={"focus": "sometimes"})
    path.write_text(json.dumps(bad_focus), encoding="utf-8")
    with pytest.raises(ValueError, match="runtime.focus"):
        read_config(path, known_games=[])

    bad_field = dict(good, runtime={"capture": {"backend": "ffmpeg", "typo": 1}})
    path.write_text(json.dumps(bad_field), encoding="utf-8")
    with pytest.raises(ValueError, match="unknown settings"):
        read_config(path, known_games=[])

    bad_motion = dict(good, runtime={"motion": "teleport"})
    path.write_text(json.dumps(bad_motion), encoding="utf-8")
    with pytest.raises(ValueError, match="runtime.motion"):
        read_config(path, known_games=[])

    bad_seed = dict(good, runtime={"motion_seed": "42"})
    path.write_text(json.dumps(bad_seed), encoding="utf-8")
    with pytest.raises(ValueError, match="runtime.motion_seed"):
        read_config(path, known_games=[])
