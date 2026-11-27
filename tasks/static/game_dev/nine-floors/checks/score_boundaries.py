"""Check scoring boundaries against the published deterministic and visual formulas."""

import sys
import tempfile
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import Mock

import jax
import numpy as np

sys.path[:0] = ["/tests", "/tests/upstream"]
from expedition import state as schema

sys.modules["craftax.craftax.craftax_state"] = schema
from verifier.contracts import WEIGHTS, VerificationContext
from verifier.scenarios import cases
from verifier.session import Session
from verifier.test_accuracy import Shot, field_equal, reference, test_replay
from verifier.test_gameplay import (
    VisionService,
    adaptive,
    score_recordings,
    test_gameplay,
)


def shifted_reward(
    key: jax.Array, state: schema.EnvState, action: int, *, offset: float
) -> tuple[schema.EnvState, np.float32, bool]:
    """Take the reference turn and perturb only its returned reward.

    Args:
        key: Independent key supplied by the real workshop controller.
        state: Current player checkpoint.
        action: Control chosen from the recorded policy menu.
        offset: Amount to add to the real reward.

    Returns:
        The unchanged reference state and done flag, with a shifted reward.
    """
    after, reward, done = reference(key, state, np.int32(action))
    return after, np.float32(reward) + np.float32(offset), bool(done)


def workshop_tolerance() -> None:
    """Replay a complete workshop with rewards just inside and outside the public tolerance."""
    with tempfile.TemporaryDirectory() as work:
        context = VerificationContext(Path(work))
        forest = next(c for c in cases(context.seed) if c.name == "three-trees-to-pick")
        # These are the five sequential menu choices recorded during the upstream GPU run.
        choices = ([1, 0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 0], [1, 0])
        for offset, expected_progress in ((1e-5, 1.0), (1e-3, 0.0)):
            player = Mock(spec=Session)
            player.step.side_effect = partial(shifted_reward, offset=offset)
            policy = Mock(spec=VisionService)
            policy.ask.side_effect = [
                {"action": probabilities} for probabilities in choices
            ]
            shots, progress = adaptive(context, player, policy, forest)
            assert shots and policy.ask.call_count == len(choices)
            assert progress == expected_progress, (offset, progress)


def checkpoint_timers() -> None:
    """Check latent hostile timers while allowing unused coordinates to vary."""
    state = cases(34127)[0].initial
    for name in ("melee_mobs", "ranged_mobs"):
        pool = getattr(state, name)
        empty = tuple(np.argwhere(~np.asarray(pool.mask))[0])
        changed = pool.replace(attack_cooldown=pool.attack_cooldown.at[empty].add(1))
        after = state.replace(**{name: changed})
        assert not field_equal(after, state, name)
        assert not field_equal(after, state, "full")
        scratch = pool.replace(position=pool.position.at[empty].add(1))
        assert field_equal(state.replace(**{name: scratch}), state, "full")


def score_boundaries() -> None:
    """Exercise partial success, duplicate findings, uncovered scenes and missing results."""
    ctx = VerificationContext(
        Path("/tmp"),
        requirement="world",
        observations={"world": {"collision": [True, True], "placement": [False, True]}},
    )
    assert test_replay(ctx).score == 0.75
    assert test_replay(replace(ctx, requirement="magic")).status == "skipped"
    assert abs(sum(WEIGHTS.values()) - 1) < 1e-8
    assert (
        test_gameplay(
            replace(ctx, unavailable="Failed to lower the state signature")
        ).score
        == 0
    )
    sample = Shot("A", 0, 0, "", (), False, False)
    frames = [sample, replace(sample, tick=4), replace(sample, scene="B")]
    registered = {"A": 0.75, "B": 1, "missing": 1}
    per_scene, total = score_recordings(frames, registered, {("A", 4)})
    assert per_scene == {"A": 0.375, "B": 0}
    assert total == 0.125
    assert score_recordings(frames, dict.fromkeys(registered, 0), set())[1] == 0
    assert score_recordings(frames[:2], {"A": 1}, set())[1] == 1
    print("All scoring boundary checks passed.")


if __name__ == "__main__":
    score_boundaries()
    checkpoint_timers()
    print("Melee and ranged checkpoint timer boundaries passed.")
    workshop_tolerance()
    print("Workshop reward tolerance passed across two complete plays.")
