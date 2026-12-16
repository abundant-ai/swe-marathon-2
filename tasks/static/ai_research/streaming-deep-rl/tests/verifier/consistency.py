"""Rule 4: every hyperparameter has the same value on every game.

Two things are enforced. The preset may not carry per-game settings, and the
sandbox builds every game from one document (``package_scan.read_preset``), so
no setting read from the preset can differ. The method's code can still branch
on the game, so the exported programs are compared across games: the state has
to have the same leaves with the same dtypes, and a leaf's shape may differ
between games only in dimensions that are a fixed combination of the game's
observation channels and number of actions.

What a method computes from the game inside its code and compiles into the
programs as constants (a step size chosen by game name, say) is not enforced.
The scalar constants found in one game's programs and not in all are listed in
the evidence for a reviewer.
"""

from __future__ import annotations

from collections.abc import Mapping

from verifier.contracts import Description

MAX_ACTION_MULTIPLE = 64
MAX_LISTED = 12


def _explained(sizes: list[int], channels: list[int], actions: list[int]) -> bool:
    """Return whether one dimension's sizes follow from the games' shapes.

    Accepted: the same size on every game, or ``a * channels + b * actions`` for
    whole numbers ``a >= 0`` and ``0 <= b <= MAX_ACTION_MULTIPLE`` that are the
    same on every game. That covers a convolution over the channels, a layer
    over the flattened observation, an output or one-hot per action, and their
    concatenations. A width chosen per game fits no such pair.
    """
    if len(set(sizes)) == 1:
        return True
    for b in range(MAX_ACTION_MULTIPLE + 1):
        rest = sizes[0] - b * actions[0]
        if rest < 0:
            break
        if rest % channels[0]:
            continue
        a = rest // channels[0]
        if all(a * c + b * n == size for size, c, n in zip(sizes, channels, actions)):
            return True
    return False


def configuration_problems(
    per_game: tuple[str, ...], descriptions: Mapping[str, Description]
) -> list[str]:
    """List the ways the method differs between games beyond their shapes.

    Args:
        per_game: Per-game settings found in the preset.
        descriptions: What the loader read from each game's programs.

    Returns:
        One sentence per problem; empty when nothing differs.
    """
    problems = [f"the preset sets {name} for one game" for name in per_game]
    games = sorted(descriptions)
    if len(games) < 2:
        return problems
    first = descriptions[games[0]]
    channels = [descriptions[g].obs_shape[-1] for g in games]
    actions = [descriptions[g].n_actions for g in games]
    for game in games[1:]:
        other = descriptions[game]
        if set(other.state) != set(first.state):
            differing = sorted(set(other.state) ^ set(first.state))[:5]
            problems.append(
                f"the state's leaves differ between {games[0]} and {game}: {differing}"
            )
        if other.info != first.info:
            problems.append(
                f"update's info scalars differ between {games[0]} and {game}"
            )
        if other.carry_action != first.carry_action:
            problems.append(
                f"carry_action_across_reset differs between {games[0]} and {game}"
            )
    shared = set(first.state).intersection(*(descriptions[g].state for g in games))
    for leaf in sorted(shared):
        shapes = [descriptions[g].state[leaf][0] for g in games]
        dtypes = {descriptions[g].state[leaf][1] for g in games}
        if len(dtypes) > 1:
            problems.append(f"{leaf} has dtypes {sorted(dtypes)} on different games")
        if len({len(shape) for shape in shapes}) > 1:
            problems.append(f"{leaf} has a different number of dimensions per game")
            continue
        for axis in range(len(shapes[0])):
            sizes = [shape[axis] for shape in shapes]
            if not _explained(sizes, channels, actions):
                problems.append(
                    f"{leaf} has sizes {dict(zip(games, sizes))} in dimension {axis}, which the "
                    "games' observation channels and actions do not explain"
                )
    return problems


def unshared_scalars(descriptions: Mapping[str, Description]) -> dict[str, list[float]]:
    """Return, per game, scalar constants of its programs that some other game lacks."""
    if len(descriptions) < 2:
        return {}
    common = set.intersection(*(set(d.scalars) for d in descriptions.values()))
    return {
        game: sorted(set(d.scalars) - common)[:MAX_LISTED]
        for game, d in sorted(descriptions.items())
        if set(d.scalars) - common
    }
