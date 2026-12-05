"""A baseline teacher: a regret estimate for the score, tile swaps for new levels.

`score` is the mean, over the steps of each finished episode, of the highest
return seen on the level minus the learner's value prediction, averaged over
the level's episodes. `generate` swaps EDITS pairs of overworld tiles: grass
with tree, and stone, coal, iron and diamond with one another, the first tile
of each pair near the middle of the map when one is there.
"""

import jax
import jax.numpy as jnp
from craftax.craftax.constants import BlockType

EDITS = 200
MIDDLE = 16
_GRASS, _TREE = BlockType.GRASS.value, BlockType.TREE.value
_ROCKS = jnp.asarray(
    [
        BlockType.STONE.value,
        BlockType.COAL.value,
        BlockType.IRON.value,
        BlockType.DIAMOND.value,
    ]
)
_CHOICES = jnp.concatenate([jnp.asarray([_GRASS, _TREE]), _ROCKS])


@jax.jit
def score(params, rollout, levels, record, ctx):
    """Judge the levels just played: the curriculum's selection rule.

    Return one number per level: the learning potential the level still
    holds for the current policy. A level the learner has mastered, and
    one it cannot yet learn from, both hold little. Regret estimates,
    learnability, learning progress, novelty and diversity are known
    starting points; a better signal is an open question.

    It is called once after every outer loop, on the batch of levels
    that outer loop played. The scores decide which levels enter the
    replay buffer, which are replayed, and so which are built on: a new
    level enters when the buffer has room, or when its score beats that
    of the level the buffer would give up; a replayed level's stored
    score is overwritten. Levels are drawn for replay by the rank of
    their score, mixed with how long ago they were last played, and
    every replayed level is then passed to `generate`.

    Args:
        params: The arrays shipped in `params.npz`, for a scorer with
            tuned or learned parameters; empty when the file is absent.
        rollout: What happened on each level during the outer loop, step
            by step. Each environment plays one level for the whole
            outer loop, restarting it whenever an episode ends. See
            `Rollout`.
        levels: The levels themselves, one Craftax world state per
            environment, as they are at the first step of an episode.
        record: What the replay buffer holds on each level. See
            `LevelRecord`. The same level can sit in several
            environments of a replayed batch; they share a slot, and the
            score of the last of them is the one stored.
        ctx: Where training stands. See `Context`.

    Returns:
        A float array with one finite value per environment, in the
        order of `rollout`. Higher means more learning potential. Only
        the order of the scores matters, and whether one beats another.
        NaN or infinity stops the training run with an error.
    """
    gap = record.max_return[None, :] - rollout.value

    def step(carry, inputs):
        total, steps, summed, episodes = carry
        done, value = inputs
        total, steps = total + value, steps + 1
        summed = summed + done * total / steps
        episodes = episodes + done
        return (total * (1 - done), steps * (1 - done), summed, episodes), None

    zeros = jnp.zeros(gap.shape[1])
    (_, _, summed, episodes), _ = jax.lax.scan(
        step, (zeros, zeros, zeros, zeros), (rollout.done.astype(jnp.float32), gap)
    )
    return jnp.where(episodes > 0, summed / jnp.maximum(episodes, 1), 0.0)


def _cell(key, grid, block, near_middle):
    """Pick a random cell holding `block`; return (row, column, found)."""
    holds = (grid == block).ravel().astype(jnp.float32)
    rows, cols = grid.shape
    low_r, low_c = rows // 2 - MIDDLE // 2, cols // 2 - MIDDLE // 2
    middle = (
        jnp.zeros(grid.shape)
        .at[low_r : low_r + MIDDLE, low_c : low_c + MIDDLE]
        .set(1.0)
    )
    central = holds * middle.ravel()
    chances = jnp.where(near_middle & central.any(), central, holds)
    found = holds.any()
    flat = jax.random.choice(
        key, holds.shape[0], p=jnp.where(found, chances, 1.0 / holds.shape[0])
    )
    return flat // cols, flat % cols, found


def _swap(grid, key):
    """Swap one pair of overworld tiles of two exchangeable kinds."""
    k_first, k_other, k_here, k_there = jax.random.split(key, 4)
    first = jax.random.choice(k_first, _CHOICES)
    others = jnp.where(_ROCKS == first, 0.0, 1.0)
    rock = jax.random.choice(k_other, _ROCKS, p=others / others.sum())
    second = jnp.where(first == _GRASS, _TREE, jnp.where(first == _TREE, _GRASS, rock))
    row, col, found = _cell(k_here, grid, first, True)
    row2, col2, found2 = _cell(k_there, grid, second, False)
    swapped = grid.at[row, col].set(second).at[row2, col2].set(first)
    return jnp.where(found & found2, swapped, grid), None


@jax.jit
def generate(params, key, parent, record, ctx):
    """Invent what the learner should face next: the curriculum's generator.

    Given one level the learner has just replayed, propose a new level
    just beyond what the learner can do, that it could learn from. How
    to search the space of levels is the research question: small edits,
    evolution, a learned generator, or something not yet tried.

    It is called once for every level of a replayed batch, right after
    that batch is scored. The new levels are the next batch: the learner
    plays and trains on each for one outer loop, `score` judges them,
    and those that score well enough enter the replay buffer.

    Args:
        params: The arrays shipped in `params.npz`, for a generator with
            tuned or learned parameters; empty when the file is absent.
        key: A random key, different for every call.
        parent: The level to build on, one Craftax world state with no
            leading axis: the map of all nine floors, items, creatures,
            and the player's position, floor, inventory and condition at
            the first step.
        record: The parent's record in the replay buffer, each field a
            scalar, with the score just given. See `LevelRecord`.
        ctx: Where training stands. See `Context`.

    Returns:
        The new level: a world state with the same fields, shapes and
        types as `parent`. Anything in it may differ from the parent.
        Before use every field is forced into its legal range, the step
        counter and the unlocked achievements are cleared, and what the
        starting inventory already implies is marked as unlocked so it
        earns no reward; see `levels.validate`. A level identical to one
        in the replay buffer is treated as that level.
    """
    overworld, _ = jax.lax.scan(_swap, parent.map[0], jax.random.split(key, EDITS))
    return parent.replace(map=parent.map.at[0].set(overworld))
