"""Trace a teacher's two functions and write each out as an array program.

Runs as the unprivileged worker user, on CPU:

    python export_teacher.py TEACHER_DIR LEARNERS ENVS STEPS SCORE_OUT GENERATE_OUT

Each program takes and returns flat tuples of arrays, in the tree order of
the trainer's own values, for LEARNERS learners, ENVS environments and STEPS
steps of an outer loop. The score program is written first, so a missing
generate file alone means generate failed to trace.
"""

from __future__ import annotations

import sys
from pathlib import Path

import jax
import jax.numpy as jnp
import numpy as np
from craftax_teacher import levels as levels_lib
from craftax_teacher.teacher_api import (
    Context,
    LevelRecord,
    Rollout,
    contract_problems,
    load_teacher,
)
from craftax_teacher.trainer import Config, first_call_inputs
from jax import export

sys.path.insert(0, str(Path(__file__).resolve().parent))
from process_rules import restrict_processes


def main() -> None:
    """Export the batched score and generate for fixed sizes."""
    folder = Path(sys.argv[1])
    learners, envs, steps = (int(value) for value in sys.argv[2:5])
    score_out, generate_out = Path(sys.argv[5]), Path(sys.argv[6])
    if sys.platform == "linux":
        restrict_processes("unix")
    module = load_teacher(folder)
    departures = contract_problems(module)
    if departures:
        raise SystemExit(
            "teacher.py does not keep the contract: " + "; ".join(departures)
        )
    params = {}
    if (folder / "params.npz").exists():
        with np.load(folder / "params.npz", allow_pickle=False) as arrays:
            params = {name: jnp.asarray(arrays[name]) for name in arrays.files}
    sized = Config(num_envs=envs, num_steps=steps, outer_loops=1)
    keys, levels, record, ctx, rollout = first_call_inputs(sized, learners)
    shape = jax.tree_util.tree_structure(levels_lib.template())
    leaves = tuple(jax.tree_util.tree_leaves(levels))

    def batched_score(rollout_fields, level_leaves, record_fields, ctx_fields):
        worlds = jax.tree_util.tree_unflatten(shape, level_leaves)
        return jax.vmap(
            lambda played, level, held, where: module.score(
                params, played, level, held, where
            )
        )(
            Rollout(*rollout_fields),
            worlds,
            LevelRecord(*record_fields),
            Context(*ctx_fields),
        )

    exported = export.export(jax.jit(batched_score), platforms=["cuda", "cpu"])(
        tuple(rollout), leaves, tuple(record), tuple(ctx)
    )
    score_out.write_bytes(bytes(exported.serialize()))

    def batched_generate(keys, level_leaves, record_fields, ctx_fields):
        parents = jax.tree_util.tree_unflatten(shape, level_leaves)

        def for_one_learner(own_keys, own_parents, own_record, where):
            return jax.vmap(
                lambda key, parent, held: module.generate(
                    params, key, parent, held, where
                )
            )(own_keys, own_parents, own_record)

        made = jax.vmap(for_one_learner)(
            keys, parents, LevelRecord(*record_fields), Context(*ctx_fields)
        )
        if jax.tree_util.tree_structure(made) != shape:
            raise SystemExit("generate must return a Craftax world state")
        return tuple(jax.tree_util.tree_leaves(made))

    exported = export.export(jax.jit(batched_generate), platforms=["cuda", "cpu"])(
        keys, leaves, tuple(record), tuple(ctx)
    )
    generate_out.write_bytes(bytes(exported.serialize()))


if __name__ == "__main__":
    main()
