"""What a teacher is, what it is given, and what it returns.

A teacher is a folder holding `teacher.py`, which defines `score` and
`generate`, and optionally `params.npz`. Both are pure JAX. `Teacher` states
what each is for; `craftax_teacher.train` says when they are called.

TOTAL_STEPS is the step budget of a teacher's final training and the most a
run may use. BATCH is the number of vectorised environments, so also the
number of levels `score` judges at once. TEACHER_BYTES caps the folder's
size. FIXED_PACKAGES may not be copied or shadowed in it. RANDOM, REPLAY and
GENERATED are the three kinds of batch.
"""

from __future__ import annotations

import importlib.util
import inspect
import os
import sys
from pathlib import Path
from typing import Any, NamedTuple, Protocol

import jax
from craftax.craftax.craftax_state import EnvState

TOTAL_STEPS = 1_000_000_000
BATCH = 1024
TEACHER_BYTES = 1_000_000_000
FIXED_PACKAGES = ("craftax", "jaxued", "craftax_teacher")
IMPORTABLE = (".py", ".pyc", ".so", ".pyd")
RANDOM, REPLAY, GENERATED = 0, 1, 2


class Rollout(NamedTuple):
    """One outer loop of play on a batch of levels.

    Attributes:
        reward: The game's reward at each step, [steps, batch].
        done: True where the step ended an episode, [steps, batch].
        value: The learner's value prediction before each step, [steps, batch].
        advantage: The advantage estimate the learner trained on, [steps, batch].
        achievements: Share of each level's finished episodes that unlocked
            each achievement, [batch, 67].
    """

    reward: jax.Array
    done: jax.Array
    value: jax.Array
    advantage: jax.Array
    achievements: jax.Array


class LevelRecord(NamedTuple):
    """What the replay buffer holds on each level of a batch, [batch].

    Attributes:
        slot: Buffer slot of the level; -1 when it is not in the buffer.
        score: Its stored score; 0 when it is not in the buffer.
        max_return: Highest episode return seen on the level so far.
        plays: Outer loops the level has been played from the buffer.
        depth: Calls of `generate` between a level of the game's own
            generator and this one; 0 for a level of the game's generator.
    """

    slot: jax.Array
    score: jax.Array
    max_return: jax.Array
    plays: jax.Array
    depth: jax.Array


class Context(NamedTuple):
    """Where training stands, as scalars.

    Attributes:
        progress: Share of the run's iterations done, 0 to 1.
        kind: The batch just played: RANDOM (levels of the game's own
            generator), REPLAY (drawn from the buffer) or GENERATED.
        buffer_size: Levels in the replay buffer.
        real_return: Mean episode return on the latest RANDOM batch.
    """

    progress: jax.Array
    kind: jax.Array
    buffer_size: jax.Array
    real_return: jax.Array


def load_teacher(folder: Path):
    """Import `teacher.py` from a teacher folder, put first on the import path."""
    sys.path.insert(0, str(folder))
    spec = importlib.util.spec_from_file_location("teacher", folder / "teacher.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["teacher"] = module
    spec.loader.exec_module(module)
    return module


class Teacher(Protocol):
    """The two functions of `teacher.py`; signatures and docstrings are frozen."""

    @jax.jit
    def score(
        self,
        params: dict[str, jax.Array],
        rollout: Rollout,
        levels: EnvState,
        record: LevelRecord,
        ctx: Context,
    ) -> jax.Array:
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
        raise NotImplementedError("score is not implemented")

    @jax.jit
    def generate(
        self,
        params: dict[str, jax.Array],
        key: jax.Array,
        parent: EnvState,
        record: LevelRecord,
        ctx: Context,
    ) -> EnvState:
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
        raise NotImplementedError("generate is not implemented")


def _parameters(function: Any) -> list[tuple[str, str, str]]:
    """List (name, kind, default text) of a function's parameters, without `self`."""
    return [
        (
            parameter.name,
            parameter.kind.name,
            "" if parameter.default is parameter.empty else repr(parameter.default),
        )
        for parameter in inspect.signature(function).parameters.values()
        if parameter.name != "self"
    ]


def _docstring(function: Any) -> str:
    """Return a function's docstring with indentation and line ends evened out."""
    lines = (inspect.getdoc(function) or "").splitlines()
    return "\n".join(line.rstrip() for line in lines).strip()


def folder_problems(folder: Path) -> list[str]:
    """Say why a teacher folder is not accepted, without running any of it.

    Accepted: teacher.py is a regular file; no symbolic link at any depth;
    nothing at the top level shadows a fixed package; at most TEACHER_BYTES;
    params.npz, if present, loads without pickle.

    Returns:
        One sentence per problem; empty when the folder is accepted.
    """
    entry = folder / "teacher.py"
    if not folder.is_dir() or entry.is_symlink() or not entry.is_file():
        return ["Missing teacher.py: it must be a regular file in the teacher folder"]
    problems, links, total = [], [], 0
    for top, folders, files in os.walk(folder, followlinks=False):
        for name in [*folders, *files]:
            path = os.path.join(top, name)
            if os.path.islink(path):
                links.append(os.path.relpath(path, folder))
            elif os.path.isfile(path):
                total += os.lstat(path).st_size
    if links:
        shown = ", ".join(sorted(links)[:5]) + (", ..." if len(links) > 5 else "")
        problems.append(f"The teacher folder may hold no symbolic link: {shown}")
    for name in sorted(os.listdir(folder)):
        path = folder / name
        package = name in FIXED_PACKAGES and (path.is_dir() or path.is_symlink())
        module = name.split(".")[0] in FIXED_PACKAGES and name.endswith(IMPORTABLE)
        if package or module:
            problems.append(f"{name} shadows a fixed package")
    if total > TEACHER_BYTES:
        problems.append("The teacher folder is over its size limit")
    stored = folder / "params.npz"
    if stored.is_file() and not stored.is_symlink():
        import numpy as np

        try:
            with np.load(stored, allow_pickle=False) as arrays:
                for name in arrays.files:
                    arrays[name]
        except Exception as error:  # noqa: BLE001
            problems.append(
                f"params.npz does not load: {type(error).__name__}: {error}"[:300]
            )
    return problems


def contract_problems(module: Any) -> list[str]:
    """Say how a teacher module departs from the frozen contract.

    `score` and `generate` keep the parameter names, order and defaults of
    `Teacher`, and its docstrings word for word. Annotations are not compared.

    Returns:
        One sentence per departure; empty when the contract is kept.
    """
    problems = []
    for name in ("score", "generate"):
        function = getattr(module, name, None)
        if not callable(function):
            problems.append(f"{name} is missing")
            continue
        wanted = _parameters(getattr(Teacher, name))
        try:
            kept = _parameters(function) == wanted
        except (TypeError, ValueError):
            kept = False
        if not kept:
            shown = ", ".join(
                parameter + (f"={default}" if default else "")
                for parameter, _, default in wanted
            )
            problems.append(f"{name} must keep the signature ({shown})")
        if _docstring(function) != _docstring(getattr(Teacher, name)):
            problems.append(
                f"{name} must keep the docstring of Teacher.{name} in "
                "teacher_api.py, word for word"
            )
    return problems
