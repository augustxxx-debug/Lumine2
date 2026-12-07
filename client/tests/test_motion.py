"""Trajectory tests: the invariants that keep aim from drifting."""

from __future__ import annotations

import math
import threading

import numpy as np
import pytest

from lumine2_client.env.motion import Motion, MotionProfile, profile_named

SLICE = 1 / 30
CASES = [(0, 0), (1, 0), (0, -1), (3, 4), (-17, 9), (120, -240), (9999, -9999)]


@pytest.mark.parametrize("dx,dy", CASES)
def test_steps_sum_exactly_to_the_displacement(dx, dy):
    """Any residual error accumulates across slices and walks the crosshair off."""
    motion = Motion(MotionProfile(seed=7))
    steps = motion.plan(dx, dy, SLICE)
    if dx == 0 and dy == 0:
        assert steps == []
        return
    assert sum(s[0] for s in steps) == dx
    assert sum(s[1] for s in steps) == dy


@pytest.mark.parametrize("dx,dy", CASES)
def test_move_fits_in_the_slice_budget(dx, dy):
    motion = Motion(MotionProfile(seed=11, time_budget=0.5))
    total = sum(step[2] for step in motion.plan(dx, dy, SLICE))
    assert total <= SLICE * 0.5 + 1e-9


def test_a_move_is_split_into_several_sub_moves():
    """One jump per slice is the machine-like signature this module removes."""
    motion = Motion(MotionProfile(seed=3))
    steps = motion.plan(200, 150, SLICE)
    assert 6 <= len(steps) <= 11
    assert all(delay > 0 for _, _, delay in steps)


def test_small_moves_stay_small():
    motion = Motion(MotionProfile(seed=5, jitter_px=0))
    steps = motion.plan(1, 0, SLICE)
    assert sum(s[0] for s in steps) == 1
    assert all(abs(s[0]) <= 1 and abs(s[1]) == 0 for s in steps)


def test_the_path_is_not_a_straight_line():
    """A hand bows the path; a straight line is another giveaway."""
    motion = Motion(MotionProfile(seed=2, jitter_px=0, curvature=0.2))
    steps = motion.plan(300, 0, SLICE)
    # Sum of |dy| along the way exceeds the net vertical travel if it bows at all.
    sideways = sum(abs(step[1]) for step in steps)
    assert sideways > 0


def test_seed_makes_runs_reproducible():
    first = Motion(MotionProfile(seed=99)).plan(150, -80, SLICE)
    second = Motion(MotionProfile(seed=99)).plan(150, -80, SLICE)
    other = Motion(MotionProfile(seed=100)).plan(150, -80, SLICE)
    assert first == second
    assert first != other


def test_off_profile_returns_nothing_so_the_caller_keeps_upstream_behaviour():
    motion = Motion(profile_named("off"))
    assert motion.plan(50, 50, SLICE) == []
    assert motion.describe() == "motion=off"


def test_named_profiles_differ():
    human = profile_named("human")
    flick = profile_named("flick")
    assert human.curve == "smooth"
    assert flick.curve == "flick"
    assert flick.max_steps <= human.min_steps + 2
    with pytest.raises(ValueError):
        profile_named("teleport")


def test_bad_profiles_are_rejected():
    with pytest.raises(ValueError):
        MotionProfile(min_steps=1)
    with pytest.raises(ValueError):
        MotionProfile(min_steps=9, max_steps=4)
    with pytest.raises(ValueError):
        MotionProfile(curve="warp")
    with pytest.raises(ValueError):
        MotionProfile(time_budget=1.5)


def test_ease_curve_is_monotonic():
    motion = Motion(MotionProfile(seed=1))
    values = [motion._ease(i / 50) for i in range(51)]
    assert values[0] == 0.0 and values[-1] == 1.0
    assert all(b >= a for a, b in zip(values, values[1:]))
    assert all(math.isfinite(v) for v in values)


def test_env_sends_several_moves_per_slice_when_humanised(monkeypatch):
    """The environment must route its movement through the trajectory planner."""
    from lumine2_client.env import game_env

    class FakeCapture:
        name = "fake"
        requires_foreground = False

        def __init__(self, **options):
            pass

        def describe(self):
            return "fake"

        def start(self, on_frame, on_closed):
            pass

        def stop(self):
            pass

    moves = []

    class FakeInput:
        name = "fake"

        def set_key(self, key, pressed):
            return True

        def set_mouse_button(self, button, pressed):
            return True

        def move_mouse(self, dx, dy):
            moves.append((dx, dy))
            return True

        def scroll(self, clicks):
            return True

        def close(self):
            pass

    monkeypatch.setattr(game_env, "create_capture_backend", lambda name, **kw: FakeCapture(**kw))
    monkeypatch.setattr(game_env, "create_input_backend", lambda name, **kw: FakeInput())

    env = game_env.GeneralGameEnv(obs_fps=5, action_fps=30, stop_event=threading.Event(),
                                  motion_profile="human", motion_seed=4)
    try:
        env._execute_one_step(((120, -60, 0), []))
    finally:
        env.close()
    assert len(moves) >= 6
    assert sum(dx for dx, _ in moves) == 120
    assert sum(dy for _, dy in moves) == -60

    moves.clear()
    plain = game_env.GeneralGameEnv(obs_fps=5, action_fps=30, stop_event=threading.Event())
    try:
        plain._execute_one_step(((120, -60, 0), []))
    finally:
        plain.close()
    # Default stays exactly upstream: one move per slice.
    assert moves == [(120, -60)]
