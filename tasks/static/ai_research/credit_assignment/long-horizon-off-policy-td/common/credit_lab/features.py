"""Feature map constructions.

Most families use state features psi(s) placed in one block per action:
phi(s, a) = e_a (x) psi(s), so d = A * d_state. The counterexample family builds
its own features directly.
"""

from __future__ import annotations

from typing import Literal

import numpy as np

from .mdp import FeatureMap

FeatureKind = Literal["one_hot", "tile", "random", "aliased"]


def action_blocks(state_index: np.ndarray, state_value: np.ndarray, num_actions: int,
                  state_dim: int, terminal: np.ndarray, kind: str) -> FeatureMap:
    """Expand sparse state features into per-action blocks.

    Called by ``state_action_features`` after building psi.

    Args:
        state_index: ``(S, k)`` indices of psi(s) in ``[0, state_dim)``.
        state_value: ``(S, k)`` values of psi(s).
        num_actions: Number of actions A.
        state_dim: Dimension of psi.
        terminal: ``(S,)`` terminal flags; their features are zeroed.
        kind: Name recorded on the feature map.

    Returns:
        A ``FeatureMap`` with ``dim = A * state_dim``.
    """
    S, k = state_index.shape
    offsets = (np.arange(num_actions) * state_dim)[None, :, None]
    index = (state_index[:, None, :] + offsets).astype(np.int32)
    value = np.broadcast_to(state_value[:, None, :], (S, num_actions, k)).copy()
    value[terminal] = 0.0
    index[terminal] = 0
    return FeatureMap(index=index, value=value, dim=num_actions * state_dim, kind=kind)


def one_hot_state(num_states: int) -> tuple[np.ndarray, np.ndarray, int]:
    """psi(s) = e_s: the tabular representation.

    Returns:
        ``(index, value, state_dim)`` with ``index`` of shape ``(S, 1)``.
    """
    return np.arange(num_states)[:, None], np.ones((num_states, 1)), num_states


def tile_state(coords: np.ndarray, tilings: int, tiles_per_dim: int,
               rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray, int]:
    """Coarse tile coding of state coordinates in [0, 1]^c.

    Each tiling is a regular grid shifted by a random offset. A state activates
    one tile per tiling with value ``1 / sqrt(tilings)``.

    Args:
        coords: ``(S, c)`` coordinates in [0, 1].
        tilings: Number of offset grids.
        tiles_per_dim: Grid cells per coordinate in each tiling.
        rng: Source of the offsets.

    Returns:
        ``(index, value, state_dim)`` with ``index`` of shape ``(S, tilings)``.
    """
    S, c = coords.shape
    per_tiling = tiles_per_dim ** c
    offsets = rng.uniform(0.0, 1.0 / tiles_per_dim, size=(tilings, c))
    shifted = coords[None, :, :] + offsets[:, None, :]
    cells = np.clip(np.floor(shifted * tiles_per_dim), 0, tiles_per_dim).astype(np.int64)
    cells = np.minimum(cells, tiles_per_dim - 1)
    flat = np.zeros((tilings, S), dtype=np.int64)
    for dim in range(c):
        flat = flat * tiles_per_dim + cells[:, :, dim]
    index = (flat + np.arange(tilings)[:, None] * per_tiling).T
    value = np.full((S, tilings), 1.0 / np.sqrt(tilings))
    return index, value, tilings * per_tiling


def random_state(num_states: int, dim: int, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray, int]:
    """Dense Gaussian random features, normalized to unit length per state.

    Returns:
        ``(index, value, dim)`` with ``index`` of shape ``(S, dim)``.
    """
    value = rng.standard_normal((num_states, dim))
    value /= np.linalg.norm(value, axis=1, keepdims=True)
    index = np.broadcast_to(np.arange(dim), (num_states, dim)).copy()
    return index, value, dim


def aliased_state(groups: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    """One-hot features over a partition of states: states in a group share psi.

    Args:
        groups: ``(S,)`` group label per state, labels in ``[0, G)``.

    Returns:
        ``(index, value, G)``.
    """
    _, labels = np.unique(groups, return_inverse=True)
    return labels[:, None], np.ones((groups.shape[0], 1)), int(labels.max()) + 1


def random_groups(num_states: int, alias_fraction: float, rng: np.random.Generator) -> np.ndarray:
    """Merge a random fraction of states into the group of another random state.

    Args:
        num_states: Number of states S.
        alias_fraction: Fraction in [0, 1) of states that lose their own feature.
        rng: Source of randomness.

    Returns:
        ``(S,)`` group labels.
    """
    groups = np.arange(num_states)
    merged = rng.random(num_states) < alias_fraction
    keepers = np.flatnonzero(~merged)
    groups[merged] = rng.choice(keepers, size=int(merged.sum()))
    return groups


MAX_FEATURE_DIM = 50_000


def default_tiles(budget: int, coords_dim: int, cap: int = 16) -> int:
    """Largest grid resolution up to ``cap`` with ``resolution ** coords_dim <= budget``."""
    tiles = cap
    while tiles > 2 and tiles ** coords_dim > budget:
        tiles -= 1
    return tiles


def state_action_features(kind: FeatureKind, num_actions: int, terminal: np.ndarray,
                          coords: np.ndarray, rng: np.random.Generator, *,
                          tilings: int = 8, tiles_per_dim: int | None = None, random_dim: int = 32,
                          alias_groups: np.ndarray | None = None) -> FeatureMap:
    """Build one of the standard per-action-block feature maps.

    Called by the family builders in ``credit_lab.envs``.

    Args:
        kind: ``"one_hot"``, ``"tile"``, ``"random"``, or ``"aliased"``.
        num_actions: Number of actions A.
        terminal: ``(S,)`` terminal flags.
        coords: ``(S, c)`` state coordinates in [0, 1], used by tile coding.
        rng: Source of randomness for tile offsets and random features.
        tilings: Tile coding tilings.
        tiles_per_dim: Tile coding resolution. By default the largest value up
            to 16 that keeps the full dimension A × tilings × tiles^c within
            ``MAX_FEATURE_DIM``.
        random_dim: Dimension of random features (at most 64).
        alias_groups: ``(S,)`` partition for aliased features; required for
            ``"aliased"``.

    Returns:
        The feature map.

    Raises:
        ValueError: Unknown kind, or missing alias groups.
    """
    S = terminal.shape[0]
    if kind == "one_hot":
        idx, val, dim = one_hot_state(S)
    elif kind == "tile":
        if tiles_per_dim is None:
            tiles_per_dim = default_tiles(MAX_FEATURE_DIM // (num_actions * tilings), coords.shape[1])
        idx, val, dim = tile_state(coords, tilings, tiles_per_dim, rng)
    elif kind == "random":
        if random_dim > 64:
            raise ValueError("random features are limited to 64 dimensions per action")
        idx, val, dim = random_state(S, random_dim, rng)
    elif kind == "aliased":
        if alias_groups is None:
            raise ValueError("aliased features need alias_groups")
        idx, val, dim = aliased_state(alias_groups)
    else:
        raise ValueError(f"unknown feature kind {kind!r}")
    return action_blocks(idx, val, num_actions, dim, terminal, kind)
