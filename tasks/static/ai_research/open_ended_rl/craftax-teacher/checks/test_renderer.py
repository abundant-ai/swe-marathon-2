"""Author-side check that the fast renderer draws what Craftax's renderer draws.

JAX_PLATFORMS=cpu experiment/venv/bin/python -m pytest -q checks/test_renderer.py
"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TASK / "common"), str(TASK / "scripts")]

import make_fast_render
import render_equality
from craftax.craftax import renderer
from craftax_teacher import env, fast_render


def test_fast_renderer_matches_craftax_pixel_for_pixel() -> None:
    """Both renderers agree exactly on varied states, at both tile sizes."""
    told = render_equality.compare(envs=18, steps=60)
    assert told["largest_difference"] == {"10": 0.0, "16": 0.0}
    assert told["values_differing"] == {"10": 0, "16": 0}
    assert told["bytes_differing"] == {"10": 0, "16": 0}
    assert told["learner_pictures_identical"]
    shown = told["pictures_showing"]
    # The comparison is only worth something if the hard cases were drawn.
    for feature in ("two_creatures", "projectile", "night", "asleep", "below_surface"):
        assert shown[feature] > 0, feature


def test_learner_uses_the_fast_renderer_and_the_file_is_current() -> None:
    """The observation goes through the fast renderer, built from this Craftax."""
    assert "make_fast_pixel_renderer" in inspect.getsource(env._renderer)
    # Rebuilding the file from the installed Craftax source changes nothing,
    # so every line outside the three rewritten sections is still Craftax's.
    built = make_fast_render.OUT.read_text()
    make_fast_render.main()
    assert make_fast_render.OUT.read_text() == built
    # The rewritten sections' picture is held before Craftax's own arithmetic
    # runs. Without this the day-and-night blend rounds differently on
    # processors with AVX-512 (scripts/modal_render_hosts.py shows it).
    assert built.count("jax.lax.optimization_barrier(_tiles_to_pixels(map_tiles))") == 1
    # Nothing but drawing is in it: the game's step function is not referenced.
    assert "craftax_step" not in inspect.getsource(fast_render)
    assert "def make_craftax_pixel_renderer" in inspect.getsource(renderer)
