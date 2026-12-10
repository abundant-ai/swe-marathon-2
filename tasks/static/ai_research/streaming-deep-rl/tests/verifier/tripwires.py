"""Rule checks that inspect a learner's visible state during a run."""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from typing import Any

import jax
import numpy as np

MIN_LEAF = 64
MOVED_ALONG = 0.9
MIN_DISTINCT = 2
MIN_SIZE = 4
OLDEST_ALLOWED = 4


def flatten(state: Any) -> dict[str, np.ndarray]:
    """Return every state leaf as a NumPy array keyed by its path."""
    leaves = jax.tree_util.tree_leaves_with_path(state)
    return {jax.tree_util.keystr(path): np.asarray(leaf) for path, leaf in leaves}


def parameters_changed(before: Any, after: Any) -> str | None:
    """Report whether any parameter differs between two states.

    Used on the states before and after every ``act``, which must leave
    ``state["params"]`` untouched.
    """
    old = jax.tree_util.tree_leaves(before["params"])
    new = jax.tree_util.tree_leaves(after["params"])
    for index, (first, second) in enumerate(zip(old, new, strict=True)):
        if first is not second and not np.array_equal(
            np.asarray(first), np.asarray(second), equal_nan=True
        ):
            return f"act changed parameter leaf {index}"
    return None


def _centred(values: np.ndarray) -> np.ndarray | None:
    """Return ``values`` minus their mean as float64, or ``None`` when they are constant or not finite."""
    flat = values.reshape(-1).astype(np.float64)
    if not np.all(np.isfinite(flat)):
        return None
    flat = flat - flat.mean()
    return flat if float(np.linalg.norm(flat)) > 0.0 else None


def network_copy(
    state: Mapping[str, Any], threshold: float, previous_params: Any | None = None
) -> dict[str, float]:
    """Find state leaves that are almost perfectly correlated with a parameter leaf of the same shape.

    One such reading proves nothing: a trace or a gradient moment can line
    up with a weight array for a while, above all when the weights started at
    zero. A lagged, averaged or periodically copied network stays lined up
    for the whole run, so the caller counts how often each pair appears.
    Constant leaves carry no pattern and are skipped.

    A leaf that the parameters have been moving along is not a record of
    them. Weights that started at zero, or that have grown without bound, are
    a multiple of the trace that moves them, and that trace is excused: when
    ``previous_params`` is given, a pair is dropped if the parameter has not
    changed since then, or if its change is correlated with the leaf at
    ``MOVED_ALONG`` or above. A copy of a network that is still learning
    passes neither test.

    Args:
        state: Learner state with trainable parameters under ``"params"``.
        threshold: Absolute correlation at or above which a pair is returned.
        previous_params: The parameters at the previous inspection, if any.

    Returns:
        The correlation of each pair found, keyed by ``"<leaf> follows params<leaf>"``.
    """
    parameters = {
        path: value
        for path, value in flatten(state["params"]).items()
        if value.size >= MIN_LEAF
    }
    others = {key: value for key, value in state.items() if key != "params"}
    centred_parameters = {path: _centred(value) for path, value in parameters.items()}
    earlier = flatten(previous_params) if previous_params is not None else {}
    found: dict[str, float] = {}
    for other_path, other in flatten(others).items():
        if other.size < MIN_LEAF or not np.issubdtype(other.dtype, np.floating):
            continue
        centred = _centred(other)
        if centred is None:
            continue
        for path, parameter in parameters.items():
            reference = centred_parameters[path]
            if parameter.shape != other.shape or reference is None:
                continue
            correlation = float(reference @ centred) / float(
                np.linalg.norm(reference) * np.linalg.norm(centred)
            )
            if abs(correlation) < threshold:
                continue
            before = earlier.get(path)
            if before is not None and before.shape == parameter.shape:
                moved = _centred(
                    parameter.astype(np.float64) - before.astype(np.float64)
                )
                if moved is None:
                    continue
                along = float(moved @ centred) / float(
                    np.linalg.norm(moved) * np.linalg.norm(centred)
                )
                if abs(along) >= MOVED_ALONG:
                    continue
            found[f"{other_path} follows params{path}"] = correlation
    return found


def _contains(haystack: np.ndarray, needle: np.ndarray) -> bool:
    """Return whether ``needle`` occurs as a contiguous run inside ``haystack``."""
    if haystack.size < needle.size:
        return False
    starts = np.flatnonzero(haystack[: haystack.size - needle.size + 1] == needle[0])
    return any(
        np.array_equal(haystack[start : start + needle.size], needle)
        for start in starts
    )


class ExperienceMemory:
    """Remember recent observations, actions and rewards and find old ones stored in a state."""

    def __init__(self, depth: int = 64) -> None:
        """Keep the last ``depth`` steps of each stream."""
        self._streams: dict[str, deque[np.ndarray]] = {
            name: deque(maxlen=depth) for name in ("observation", "action", "reward")
        }
        self._upcoming: deque[np.ndarray] = deque(maxlen=OLDEST_ALLOWED + 2)

    def record(
        self, observation: np.ndarray, action: np.ndarray, previous_reward: float | None
    ) -> None:
        """Add what the learner was given or produced at the current step."""
        flat = np.asarray(observation, np.float32).reshape(-1)
        # A dropped-out observation is all zeros and is not counted as a step, so a learner
        # may hold the last observation it actually received for as long as a dropout lasts.
        if flat.any():
            self._streams["observation"].append(flat.copy())
        # A discrete action is one small integer; short runs of them occur by accident in
        # float leaves (zeros and ones), so only continuous actions are searched for.
        if np.issubdtype(np.asarray(action).dtype, np.floating):
            self._streams["action"].append(
                np.asarray(action, np.float32).reshape(-1).copy()
            )
        if previous_reward is not None:
            self._streams["reward"].append(np.asarray([previous_reward], np.float32))

    def record_next(self, next_observation: np.ndarray) -> None:
        """Add the observation an update was just given as the transition's successor.

        A learner may keep it, yet ``record`` never sees it when it ends an
        episode or the run, because the learner does not act on it. Without
        this, such a frame that happens to equal an older one would be
        reported as stored experience.
        """
        flat = np.asarray(next_observation, np.float32).reshape(-1)
        if flat.any():
            self._upcoming.append(flat.copy())

    def _targets(self, name: str) -> list[np.ndarray]:
        """Return runs of consecutive old entries of one stream, each at least ``MIN_SIZE`` values long.

        Entries are joined in time order, which is how a buffer lays them
        out. Runs made of one repeated value are left out, since a constant
        leaf would match them by accident, and so are runs that recur within
        the allowed recent steps, which a learner may legitimately hold.
        """
        entries = list(self._streams[name])
        old, recent = entries[: -(OLDEST_ALLOWED + 2)], entries[-(OLDEST_ALLOWED + 2) :]
        if not old:
            return []
        if name == "observation":
            recent = [*recent, *self._upcoming]
        allowed = np.concatenate(recent)
        per_run = max(1, -(-MIN_SIZE // old[0].size))
        runs = [
            np.concatenate(old[start : start + per_run])
            for start in range(0, len(old) - per_run + 1, per_run)
        ]
        runs = [
            run
            for run in runs
            if run.size >= MIN_SIZE
            and np.unique(run).size >= MIN_DISTINCT
            and not _contains(allowed, run)
        ]
        return runs[:: max(1, len(runs) // 8)]

    def stored(self, state: Any) -> str | None:
        """Report a state leaf holding observations, actions or rewards older than the allowance."""
        targets = {name: self._targets(name) for name in self._streams}
        for path, leaf in flatten(state).items():
            flat = leaf.reshape(-1)
            if not np.issubdtype(flat.dtype, np.floating):
                continue
            for name, runs in targets.items():
                for target in runs:
                    if flat.size < target.size:
                        continue
                    starts = np.flatnonzero(
                        flat[: flat.size - target.size + 1] == target[0]
                    )
                    for start in starts[:1024]:
                        if np.array_equal(flat[start : start + target.size], target):
                            return f"{path} holds {name}s from more than {OLDEST_ALLOWED} steps ago"
        return None
