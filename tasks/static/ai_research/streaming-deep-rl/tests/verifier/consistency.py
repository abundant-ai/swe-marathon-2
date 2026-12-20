"""Rule 4: every hyperparameter has the same value on every game.

Two things are enforced. The preset may not carry per-game settings, and the
sandbox builds every game from one document (``package_scan.read_preset``), so
no setting read from the preset can differ. The method's code can still branch
on the game, so the exported programs are compared across games: the state has
to have the same leaves with the same dtypes, and a leaf's shape may differ
between games only in dimensions that follow from the game's observation
channels and number of actions by one formula shared by every game.

What a method computes from the game inside its code and compiles into the
programs as constants (a step size chosen by game name, say) is not enforced.
The scalar constants found in one game's programs and not in all are listed in
the evidence for a reviewer.
"""

from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction

from verifier.contracts import Description

MAX_ACTION_MULTIPLE = 64
MAX_LISTED = 12
MAX_DENOMINATOR = 2


def _linear(sizes: list[int], channels: list[int], actions: list[int]) -> bool:
    """Return whether ``sizes`` is ``a * channels + b * actions`` for small whole ``a, b``."""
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


def _rank(rows: list[list[Fraction]]) -> int:
    """Return the rank of a small matrix of exact fractions."""
    rows = [list(row) for row in rows]
    rank = 0
    for column in range(len(rows[0]) if rows else 0):
        pivot = next((r for r in range(rank, len(rows)) if rows[r][column]), None)
        if pivot is None:
            continue
        rows[rank], rows[pivot] = rows[pivot], rows[rank]
        for r in range(len(rows)):
            if r != rank and rows[r][column]:
                factor = rows[r][column] / rows[rank][column]
                rows[r] = [x - factor * y for x, y in zip(rows[r], rows[rank])]
        rank += 1
    return rank


def _solve(rows: list[list[Fraction]], sizes: list[int]) -> list[Fraction] | None:
    """Return the coefficients that reproduce ``sizes`` exactly, if the system is
    overdetermined and consistent; otherwise ``None``."""
    columns = len(rows[0])
    full = _rank(rows)
    if full != columns or len({tuple(row) for row in rows}) <= columns:
        return None
    if _rank([row + [Fraction(size)] for row, size in zip(rows, sizes)]) != full:
        return None
    # Consistent and of full column rank: recover the unique solution.
    work = [row + [Fraction(size)] for row, size in zip(rows, sizes)]
    for column in range(columns):
        pivot = next(r for r in range(column, len(work)) if work[r][column])
        work[column], work[pivot] = work[pivot], work[column]
        work[column] = [x / work[column][column] for x in work[column]]
        for r in range(len(work)):
            if r != column and work[r][column]:
                factor = work[r][column]
                work[r] = [x - factor * y for x, y in zip(work[r], work[column])]
    return [work[c][-1] for c in range(columns)]


def _polynomial(sizes: list[int], channels: list[int], actions: list[int]) -> bool:
    """Return whether ``sizes`` is ``k + a * C + q * C**2 + b * A`` on every game.

    ``C`` is the number of observation channels and ``A`` the number of actions.
    The coefficients must be multiples of 1/2 (pairs of channels give ``C(C-1)/2``)
    and are fitted exactly, so the rule only applies when more distinct games
    than coefficients were built; with fewer, any per-game width would fit.
    """
    rows = [
        [Fraction(1), Fraction(c), Fraction(c * c), Fraction(n)]
        for c, n in zip(channels, actions)
    ]
    solution = _solve(rows, sizes)
    return solution is not None and all(
        x.denominator <= MAX_DENOMINATOR for x in solution
    )


def _explained(sizes: list[int], channels: list[int], actions: list[int]) -> bool:
    """Return whether one dimension's sizes follow from the games' shapes.

    Accepted: the same size on every game; ``a * channels + b * actions`` for
    whole numbers ``a >= 0`` and ``0 <= b <= MAX_ACTION_MULTIPLE`` that are the
    same on every game (a convolution over the channels, a layer over the
    flattened observation, an output or one-hot per action, and their
    concatenations); or, when enough games were built to pin it down, one
    formula ``k + a * C + q * C**2 + b * A`` shared by every game (features of
    pairs of channels, an extra output beside the actions). A width chosen per
    game fits none of these.
    """
    if len(set(sizes)) == 1:
        return True
    return _linear(sizes, channels, actions) or _polynomial(sizes, channels, actions)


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
