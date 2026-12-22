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
DISCRETE_RUN = 16
DISCRETE_DISTINCT = 3
SCALED_PREFIX = 8
SCALED_DISTINCT = 3
SCALED_TOLERANCE = 1e-5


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
    found.update(_small_copies(state, others, earlier))
    return found


def _small_copies(
    state: Mapping[str, Any],
    others: Mapping[str, Any],
    earlier: Mapping[str, np.ndarray],
) -> dict[str, float]:
    """Find state leaves equal to a small parameter leaf, as it is now or was at the previous inspection.

    Correlation says little about an array of a few values, so leaves below
    ``MIN_LEAF`` are compared exactly. Only a parameter that has moved since
    the previous inspection is compared: until then a leaf may equal it
    because both still hold their initial values.
    """
    found: dict[str, float] = {}
    small = {
        path: value
        for path, value in flatten(state["params"]).items()
        if value.size < MIN_LEAF
    }
    for path, parameter in small.items():
        before = earlier.get(path)
        if (
            before is None
            or before.shape != parameter.shape
            or np.array_equal(before, parameter)
            or not np.all(np.isfinite(parameter))
        ):
            continue
        for other_path, other in flatten(others).items():
            if other.shape != parameter.shape or other.dtype != parameter.dtype:
                continue
            if np.array_equal(other, parameter) or np.array_equal(other, before):
                found[f"{other_path} follows params{path}"] = 1.0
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


def _contains_scaled(haystack: np.ndarray, needle: np.ndarray) -> bool:
    """Return whether a non-zero multiple of ``needle`` occurs as a contiguous run inside ``haystack``.

    Only needles whose first ``SCALED_PREFIX`` values include
    ``SCALED_DISTINCT`` distinct ones are searched for: a mask or a one-hot
    vector is a multiple of any pattern of zeros and ones.
    """
    prefix = needle[:SCALED_PREFIX].astype(np.float64)
    if (
        prefix.size < SCALED_PREFIX
        or haystack.size < needle.size
        or np.unique(prefix).size < SCALED_DISTINCT
    ):
        return False
    anchor = int(np.argmax(np.abs(prefix)))
    windows = np.lib.stride_tricks.sliding_window_view(
        haystack[: haystack.size - needle.size + prefix.size].astype(np.float64),
        prefix.size,
    )
    factors = windows[:, anchor] / prefix[anchor]
    tolerance = SCALED_TOLERANCE * np.abs(factors)[:, None] * np.abs(prefix).max()
    close = np.all(np.abs(windows - factors[:, None] * prefix) <= tolerance, axis=1)
    full = needle.astype(np.float64)
    limit = SCALED_TOLERANCE * np.abs(full).max()
    for start in np.flatnonzero(close & (factors != 0.0) & np.isfinite(factors))[:64]:
        window = haystack[start : start + needle.size].astype(np.float64)
        if np.all(
            np.abs(window - factors[start] * full) <= abs(factors[start]) * limit
        ):
            return True
    return False


class ExperienceMemory:
    """Remember recent observations, actions and rewards and find old ones stored in a state."""

    def __init__(self, depth: int = 64) -> None:
        """Keep the last ``depth`` steps of each stream."""
        self._streams: dict[str, deque[np.ndarray]] = {
            name: deque(maxlen=depth)
            for name in ("observation", "action", "reward", "discrete action")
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
        # other leaves (zeros and ones), so they are kept apart and searched for only as
        # long runs with several distinct values.
        if np.issubdtype(np.asarray(action).dtype, np.floating):
            self._streams["action"].append(
                np.asarray(action, np.float32).reshape(-1).copy()
            )
        else:
            self._streams["discrete action"].append(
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
        discrete = name == "discrete action"
        size = DISCRETE_RUN if discrete else MIN_SIZE
        distinct = DISCRETE_DISTINCT if discrete else MIN_DISTINCT
        per_run = max(1, -(-size // old[0].size))
        runs = [
            np.concatenate(old[start : start + per_run])
            for start in range(0, len(old) - per_run + 1, per_run)
        ]
        runs = [
            run
            for run in runs
            if run.size >= size
            and np.unique(run).size >= distinct
            and not _contains(allowed, run)
        ]
        return runs[:: max(1, len(runs) // 8)]

    def stored(self, state: Any) -> str | None:
        """Report a state leaf holding observations, actions or rewards older than the allowance."""
        targets = {name: self._targets(name) for name in self._streams}
        for path, leaf in flatten(state).items():
            flat = leaf.reshape(-1)
            if flat.dtype == np.bool_:
                continue
            integer = not np.issubdtype(flat.dtype, np.floating)
            flat = flat.astype(np.float32) if integer else flat
            for name, runs in targets.items():
                if integer and name != "discrete action":
                    continue
                for target in runs:
                    if flat.size < target.size:
                        continue
                    starts = np.flatnonzero(
                        flat[: flat.size - target.size + 1] == target[0]
                    )
                    for start in starts[:1024]:
                        if np.array_equal(flat[start : start + target.size], target):
                            return f"{path} holds {name}s from more than {OLDEST_ALLOWED} steps ago"
                    if name == "observation" and _contains_scaled(flat, target):
                        return f"{path} holds scaled {name}s from more than {OLDEST_ALLOWED} steps ago"
        return None
