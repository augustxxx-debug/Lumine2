"""Human-like mouse trajectories.

Lumine 2's action protocol emits one ``(dx, dy, wheel)`` per 33 ms slice, and the
upstream client forwards each pair as a single relative mouse move.  That is the
single most machine-like thing an AI player does: a human never moves a pointer
in one jump of exactly N pixels every 33 ms, and title-side anti-cheat that
models input timing does not need to detect anything else.

This module turns one slice's displacement into a short sequence of smaller
moves along a bowed, eased path with jitter, so the raw input stream looks like a
hand on a mouse instead of a step function.

Invariants that must hold, or the aim drifts:

* the steps sum **exactly** to the requested displacement;
* the last step lands on the target with no residual error (jitter is applied
  only to intermediate points);
* the whole sequence fits inside the slice's time budget.

Deterministic given a seed, so a run can be replayed from the log.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class MotionProfile:
    """Knobs for one slice's trajectory.

    ``curve`` picks the speed profile: humans accelerate, cruise, then decelerate
    over a short flick (``smooth``), or snap fast and correct slowly (``flick``).
    """

    enabled: bool = True
    min_steps: int = 6
    max_steps: int = 11
    jitter_px: int = 2
    curvature: float = 0.10
    curve: str = "smooth"
    # Fraction of the slice's duration the movement may occupy. The remainder is
    # kept for key events and the scheduler's own lateness.
    time_budget: float = 0.55
    seed: int | None = None

    def __post_init__(self):
        if self.min_steps < 2:
            raise ValueError("motion needs at least 2 steps to look human")
        if self.max_steps < self.min_steps:
            raise ValueError("max_steps must be >= min_steps")
        if self.curve not in {"smooth", "flick", "linear"}:
            raise ValueError("curve must be smooth, flick or linear")
        if not 0 < self.time_budget <= 1:
            raise ValueError("time_budget must be in (0, 1]")


class Motion:
    """A generator of per-slice trajectories; keeps its own RNG for replay."""

    def __init__(self, profile: MotionProfile | None = None):
        self.profile = profile or MotionProfile()
        self._rng = random.Random(self.profile.seed)

    # -- speed curve ----------------------------------------------------------

    def _ease(self, u: float) -> float:
        curve = self.profile.curve
        if curve == "linear":
            return u
        if curve == "flick":
            # Fast launch, long tail: a wrist flick with a correction at the end.
            return u ** 0.62
        # smooth: slow out, fast middle, slow in - 3u^2 - 2u^3
        return u * u * (3.0 - 2.0 * u)

    @staticmethod
    def _bezier(p0, p1, p2, p3, t: float):
        u = 1.0 - t
        return (u * u * u * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t * t * t * p3[0],
                u * u * u * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t * t * t * p3[1])

    # -- planning -------------------------------------------------------------

    def plan(self, dx: int, dy: int, slice_seconds: float) -> list[tuple[int, int, float]]:
        """Split one slice's movement into ``(dx, dy, delay_seconds)`` steps.

        Returns an empty list when there is nothing to move or the profile is
        disabled, so callers can fall back to a single move.
        """
        profile = self.profile
        if not profile.enabled or (dx == 0 and dy == 0):
            return []

        steps = self._rng.randint(profile.min_steps, profile.max_steps)
        length = math.hypot(dx, dy)
        # Bow the path slightly perpendicular to the straight line; a hand never
        # travels the shortest route exactly.
        if length >= 8:
            perp_x, perp_y = -dy / length, dx / length
            bend = profile.curvature * length
            c1 = (dx * 0.30 + perp_x * bend * self._rng.uniform(0.4, 1.0),
                  dy * 0.30 + perp_y * bend * self._rng.uniform(0.4, 1.0))
            c2 = (dx * 0.70 + perp_x * bend * self._rng.uniform(-0.4, 0.4),
                  dy * 0.70 + perp_y * bend * self._rng.uniform(-0.4, 0.4))
        else:
            c1 = (dx * 0.33, dy * 0.33)
            c2 = (dx * 0.66, dy * 0.66)

        # Positions along the curve, quantised to integer pixels.
        points = [self._bezier((0.0, 0.0), c1, c2, (float(dx), float(dy)),
                               self._ease(i / steps)) for i in range(steps + 1)]
        targets = [(int(round(x)), int(round(y))) for x, y in points]
        targets[-1] = (dx, dy)  # exact landing, no accumulated error

        jitter = profile.jitter_px
        planned = []
        emitted_x = emitted_y = 0
        for index in range(1, len(targets)):
            target_x, target_y = targets[index]
            if index < len(targets) - 1 and jitter:
                # Wobble the path, never the destination.
                target_x += self._rng.randint(-jitter, jitter)
                target_y += self._rng.randint(-jitter, jitter)
            step_x, step_y = target_x - emitted_x, target_y - emitted_y
            emitted_x, emitted_y = target_x, target_y
            if step_x or step_y or index == len(targets) - 1:
                planned.append((step_x, step_y, 0.0))

        if not planned:
            return []

        # Spread the slice's movement budget over the steps, jittered, without
        # ever exceeding the budget.
        budget = max(0.0, slice_seconds * profile.time_budget)
        weights = [self._rng.uniform(0.6, 1.4) for _ in planned]
        total_weight = sum(weights) or 1.0
        delays = [budget * weight / total_weight for weight in weights]
        return [(step_x, step_y, delay) for (step_x, step_y, _), delay in zip(planned, delays)]

    def describe(self) -> str:
        profile = self.profile
        if not profile.enabled:
            return "motion=off"
        return (f"motion={profile.curve} steps={profile.min_steps}-{profile.max_steps} "
                f"jitter={profile.jitter_px}px budget={profile.time_budget:g} slice")


# Default-off profile: the upstream slice semantics are preserved unless a
# deployment asks for humanised input, so benchmark runs stay comparable.
PROFILES = {
    "off": MotionProfile(enabled=False),
    "human": MotionProfile(),
    "flick": MotionProfile(curve="flick", min_steps=4, max_steps=7,
                           jitter_px=1, curvature=0.06, time_budget=0.45),
}


def profile_named(name: str | None, seed: int | None = None) -> MotionProfile:
    """Resolve a profile by name; ``None`` keeps upstream behaviour (off)."""
    key = (name or "off").strip().lower()
    if key not in PROFILES:
        raise ValueError(f"Unknown motion profile {name!r}; use {', '.join(sorted(PROFILES))}")
    base = PROFILES[key]
    return base if seed is None else replace(base, seed=seed)
