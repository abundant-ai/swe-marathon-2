"""Differential player actions, connected journeys, and a real compiled batch scan."""

import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jax
import jax.numpy as jnp
import numpy as np
from craftax.craftax.game_logic import craftax_step, is_game_over
from expedition.api import PARAMS, STATIC, pixels
from expedition.state import EnvState
from PIL import Image

from .contracts import CheckResult, VerificationContext
from .scenarios import cases
from .session import CandidateError, Session


@jax.jit
def reference(
    key: jax.Array, state: EnvState, action: jax.Array
) -> tuple[EnvState, jax.Array, jax.Array]:
    """Run one original turn under precisely the task configuration.

    Args:
        key: The raw turn key given to both engines.
        state: Current reference world.
        action: Scalar control from the player.

    Returns:
        The original engine’s next state, reward and terminal flag.
    """
    after, reward = craftax_step(key, state, action, PARAMS, STATIC)
    return after, jnp.float32(reward), is_game_over(after, PARAMS, STATIC)


def equal(left: Any, right: Any) -> bool:
    """Compare numeric leaves, preserving integer identity and float32 tolerances.

    Args:
        left: Observed value.
        right: Expected value with the same shape.

    Returns:
        Whether both values satisfy the published numeric tolerance.
    """
    a, b = np.asarray(left), np.asarray(right)
    return a.shape == b.shape and (
        bool(np.allclose(a, b, rtol=2e-5, atol=2e-5))
        if a.dtype.kind == "f"
        else bool(np.array_equal(a, b))
    )


def field_equal(actual: EnvState, expected: EnvState, name: str) -> bool:
    """Compare public gameplay state, ignoring semantically unused pool storage.

    Args:
        actual: Submitted next state.
        expected: Original game's next state.
        name: Public state field, or full for all fields.

    Returns:
        True when the requested observations agree.
    """
    if name == "full":
        return all(
            field_equal(actual, expected, f)
            for f in expected.__dataclass_fields__
            if f != "fractal_noise_angles"
        )
    a, b = getattr(actual, name), getattr(expected, name)
    if hasattr(b, "mask") and hasattr(b, "position"):
        mask = np.asarray(b.mask)
        timer_slots = slice(None) if name in ("melee_mobs", "ranged_mobs") else mask
        return (
            equal(a.mask, mask)
            and equal(
                np.asarray(a.attack_cooldown)[timer_slots],
                np.asarray(b.attack_cooldown)[timer_slots],
            )
            and all(
                equal(np.asarray(getattr(a, k))[mask], np.asarray(getattr(b, k))[mask])
                for k in ("position", "health", "type_id")
            )
        )
    if name.endswith("_directions"):
        group = name.replace("_directions", "s") if "projectile_" in name else name
        mask = np.asarray(getattr(expected, group).mask)
        return equal(np.asarray(a)[mask], np.asarray(b)[mask])
    return all(
        equal(x, y) for x, y in zip(jax.tree.leaves(a), jax.tree.leaves(b), strict=True)
    )


def valid_view(state: EnvState) -> bool:
    """Check candidate-controlled fields used as indices before trusted rendering.

    Args:
        state: State received over the worker’s fixed-layout channel.

    Returns:
        Whether the board indices and floating-point fields can be rendered.
    """
    if not (
        0 <= int(state.player_level) < 9
        and np.all(
            (np.asarray(state.player_position) >= 0)
            & (np.asarray(state.player_position) < 48)
        )
    ):
        return False
    return (
        1 <= int(state.player_direction) <= 4
        and np.all((state.map >= 0) & (state.map < 37))
        and np.all((state.item_map >= 0) & (state.item_map < 5))
        and all(
            np.isfinite(np.asarray(x)).all()
            for x in jax.tree.leaves(state)
            if np.asarray(x).dtype.kind == "f"
        )
    )


@dataclass(frozen=True)
class Shot:
    """A named, paired replay observation linked to the exact player input."""

    scene: str
    tick: int
    action: int
    image: str
    checks: tuple[str, ...]
    identical: bool
    event: bool


def save_shot(
    output: Path,
    scene: str,
    tick: int,
    action: int,
    actual: EnvState,
    expected: EnvState,
    checks: tuple[str, ...],
    event: bool,
) -> Shot:
    """Save a trusted render of both game states and return a named evidence record.

    Args:
        output: Private verifier artifact directory.
        scene: Name of the recorded journey.
        tick: Turn number within the journey.
        action: Input at this turn, or -1 at reset.
        actual: State produced by the submitted engine.
        expected: Same turn in the original engine.
        checks: Visual criteria for this encounter.
        event: Whether this turn triggered denser sampling.

    Returns:
        Frame record and relative path to the paired PNG.
    """
    left = np.asarray(pixels(expected))
    right = np.asarray(pixels(actual))
    directory = output / "frames"
    directory.mkdir(exist_ok=True)
    name = f"{scene}-{tick:03d}.png"
    image = Image.fromarray(np.concatenate([left, right], axis=1)).resize(
        (704, 416), Image.Resampling.NEAREST
    )
    image.save(directory / name)
    return Shot(
        scene,
        tick,
        action,
        str(Path("frames") / name),
        checks,
        bool(np.array_equal(left, right)),
        event,
    )


def collect_replays(
    context: VerificationContext, player: Session
) -> tuple[dict[str, dict[str, list[bool]]], list[Shot], dict[str, float]]:
    """Play the registered cases through the submitted step and the original engine.

    Args:
        context: Private replay seed and evidence path.
        player: Isolated player process.

    Returns:
        Per-feature pass/fail observations, event-aware frames and scene progress.
    """
    shots = []
    group: dict[str, dict[str, list[bool]]] = defaultdict(lambda: defaultdict(list))
    suite = cases(context.seed)
    scenes = {case.name: 0.0 for case in suite if case.record}
    import_error = ""
    with (
        (context.output / "replay.jsonl").open("w") as log,
        (context.output / "events.jsonl").open("w") as eventlog,
    ):
        for idx, case in enumerate(suite):
            expected = case.initial
            actual = case.initial
            faults = set()
            frames = []
            events = set()
            if case.record and not import_error:
                frames.append(
                    save_shot(
                        context.output,
                        case.name,
                        0,
                        -1,
                        actual,
                        expected,
                        case.record,
                        False,
                    )
                )
            terminal = False
            for tick, action in enumerate(case.actions, 1):
                key = jax.random.PRNGKey(context.seed + idx * 1009 + tick)
                previous = expected
                actual_before = actual
                expected, reward, done = reference(key, expected, np.int32(action))
                if import_error:
                    faults.add(import_error)
                    break
                try:
                    actual, r, d = player.step(key, actual, action)
                except CandidateError as exc:
                    faults.add(str(exc))
                    try:
                        player.restart()
                    except CandidateError as start_failure:
                        import_error = f"worker could not import the shared transition: {start_failure}"
                    break
                if not valid_view(actual):
                    faults.add("invalid state")
                    break
                wrong = [
                    f
                    for f in case.fields
                    if (
                        not equal(r, reward)
                        if f == "reward"
                        else not equal(d, done)
                        if f == "done"
                        else not field_equal(actual, expected, f)
                    )
                ]
                if int(actual.timestep) != int(expected.timestep):
                    wrong.append("turn clock")
                if bool(d) != bool(done):
                    wrong.append("terminal")
                faults.update(wrong)
                event = (
                    bool(done)
                    or bool(d)
                    or int(actual_before.player_level) != int(actual.player_level)
                    or int(previous.player_level) != int(expected.player_level)
                    or (
                        bool(wrong)
                        and np.array_equal(
                            actual.player_position, actual_before.player_position
                        )
                    )
                )
                if event:
                    events.add(tick)
                if wrong:
                    blocked_motion = not equal(
                        expected.player_position, previous.player_position
                    ) and equal(actual.player_position, actual_before.player_position)
                    eventlog.write(
                        json.dumps(
                            {
                                "scene": case.name,
                                "seed": context.seed,
                                "case_index": idx,
                                "key": np.asarray(key).tolist(),
                                "tick": tick,
                                "action": action,
                                "seconds": tick / 4,
                                "fields": wrong,
                                "kind": "blocked movement"
                                if blocked_motion
                                else (
                                    "terminal mismatch"
                                    if d != bool(done)
                                    else "action outcome mismatch"
                                ),
                                "frame": f"frames/{case.name}-{tick:03d}.png"
                                if case.record
                                else None,
                            }
                        )
                        + "\n"
                    )
                if case.record:
                    frames.append(
                        save_shot(
                            context.output,
                            case.name,
                            tick,
                            action,
                            actual,
                            expected,
                            case.record,
                            event,
                        )
                    )
                if bool(done) or d:
                    terminal = bool(done)
                    break
            if case.record:
                # Four game ticks per second. Keep one frame/sec plus four/sec within three seconds of an event.
                shots.extend(
                    f
                    for f in frames
                    if f.tick in (0, len(frames) - 1)
                    or f.tick % 4 == 0
                    or any(abs(f.tick - e) <= 12 for e in events)
                )
                scenes[case.name] = float(not faults)
            group[case.family][case.feature].append(not faults)
            log.write(
                json.dumps(
                    {
                        "case": case.name,
                        "family": case.family,
                        "feature": case.feature,
                        "actions": case.actions,
                        "ticks": tick,
                        "terminal": terminal,
                        "mismatches": sorted(faults),
                    }
                )
                + "\n"
            )
    return group, shots, scenes


def test_replay(context: VerificationContext) -> CheckResult:
    """Score one replay dimension, weighting each recorded feature equally.

    Args:
        context: The requirement under test and its per-encounter outcomes.

    Returns:
        A result for that requirement, or a reason no observations were obtainable.
    """
    family = context.requirement
    features = context.observations.get(family)
    if not features:
        return CheckResult(
            family, "skipped", context.unavailable or "No playable transition.", 0.0
        )
    value = float(np.mean([np.mean(outcomes) for outcomes in features.values()]))
    return CheckResult(
        family,
        "passed" if value == 1 else "failed",
        f"{sum(map(len, features.values()))} encounters across {len(features)} features",
        value,
    )


def test_compiled(context: VerificationContext) -> CheckResult:
    """Compare a compiled two-lane scan with independent scalar games.

    Args:
        context: Recording destination and deterministic replay seed.

    Returns:
        Whether the fresh worker reproduced all eight outputs and both final worlds.
    """
    samples = cases(context.seed)
    selected = [samples[0].initial, samples[-1].initial]
    actions = np.array([[2, 3], [5, 4], [1, 5], [8, 0]], np.int32)
    keys = np.asarray(
        jax.random.split(jax.random.PRNGKey(context.seed + 917), 8)
    ).reshape(4, 2, 2)
    expected = list(selected)
    rewards = np.zeros((4, 2), np.float32)
    dones = np.zeros((4, 2), bool)
    for t, row in enumerate(actions):
        for lane, action in enumerate(row):
            expected[lane], rewards[t, lane], dones[t, lane] = reference(
                keys[t, lane], expected[lane], action
            )
    try:
        with Session(context.output, "batch") as player:
            obtained, rs, ds = player.batch(selected, keys, actions)
    except CandidateError as exc:
        return CheckResult("compiled", "failed", str(exc), 0.0)
    ok = (
        all(field_equal(a, b, "full") for a, b in zip(obtained, expected))
        and equal(rs, rewards)
        and equal(ds, dones)
    )
    return CheckResult(
        "compiled",
        "passed" if ok else "failed",
        "Compiled four ticks over two independent player states and compared both lanes.",
        float(ok),
    )
