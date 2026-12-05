"""Train and score a few learners on one GPU with a submitted teacher.

Trusted process:

    python -m verifier.shard GPU SEEDS_CSV SCORE_FILE GENERATE_FILE OUT_JSON [VIDEO]

SCORE_FILE and GENERATE_FILE are the teacher's two functions as traced array
programs; no submitted Python runs here. With VIDEO, the first learner is
filmed for one whole episode on the first evaluation world. With CHECK_ONLY
in its place, both programs are called once beside a learner and nothing is
trained. The run's folder, kept up to date after every iteration, is OUT_JSON
with the ending `.run`.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

CHECK_ONLY = "--check-only"


def main() -> None:
    """Run one shard and write its scores, timings and record as JSON."""
    gpu, seeds_csv, score_file, generate_file, out = sys.argv[1:6]
    video = sys.argv[6] if len(sys.argv) > 6 else ""
    os.environ["CUDA_VISIBLE_DEVICES"] = gpu
    import jax
    from craftax_teacher import train
    from craftax_teacher.trainer import GenerateRunError, ScoreError
    from jax import export

    from verifier import evaluate
    from verifier.gate import GENERATE_EXIT, SCORE_EXIT
    from verifier.video import record_episode

    seeds = [int(seed) for seed in seeds_csv.split(",")]
    private = json.loads(Path("/tests/private/seeds.json").read_text())
    total_steps = int(
        float(os.environ.get("TEACHER_TOTAL_STEPS", private["total_steps"]))
    )
    config = train.config_for_total_steps(total_steps)
    score_program = export.deserialize(bytearray(Path(score_file).read_bytes()))
    generate_program = export.deserialize(bytearray(Path(generate_file).read_bytes()))

    def scorer(rollout, levels, record, ctx):
        return score_program.call(
            tuple(rollout),
            tuple(jax.tree_util.tree_leaves(levels)),
            tuple(record),
            tuple(ctx),
        )

    def generator(keys, parents, record, ctx):
        leaves = generate_program.call(
            keys, tuple(jax.tree_util.tree_leaves(parents)), tuple(record), tuple(ctx)
        )
        return jax.tree_util.tree_unflatten(
            jax.tree_util.tree_structure(parents), leaves
        )

    def stop_for(error: Exception, name: str, status: int) -> None:
        print(f"[gpu {gpu}] {error}", flush=True)
        Path(out).with_suffix(f".{name}-error.json").write_text(
            json.dumps({"detail": str(error)})
        )
        os._exit(status)

    def log(line: str) -> None:
        print(f"[gpu {gpu}] {line}", flush=True)

    def train_with(**options):
        try:
            return train.run_training(
                config, scorer, seeds, generate_fn=generator, log=log, **options
            )
        except ScoreError as error:
            stop_for(error, "score", SCORE_EXIT)
        except GenerateRunError as error:
            stop_for(error, "generate", GENERATE_EXIT)

    if video == CHECK_ONLY:
        train_with(check_only=True)
        return
    result = train_with(out=Path(out).with_suffix(".run"))
    evaluation = (
        private["worlds_seed"],
        private["eval_worlds"],
        private["eval_attempts"],
        private["eval_steps"],
    )
    scored = evaluate.report_outcome(result["params"], len(seeds), *evaluation)
    episode = None
    if video:
        first = jax.tree_util.tree_map(lambda leaf: leaf[0], result["params"])
        try:
            episode = record_episode(
                first,
                private["worlds_seed"],
                private["eval_worlds"],
                Path(video),
                private["eval_steps"],
            )
        except (OSError, RuntimeError, TypeError, ValueError) as error:
            episode = {"error": f"{type(error).__name__}: {error}"[:500]}
        episode["training_seed"] = seeds[0]
    Path(out).write_text(
        json.dumps(
            {
                "seeds": seeds,
                "episode": episode,
                "scores": [row["outcome"] for row in scored],
                "details": scored,
                "kinds": result["kinds"],
                "generated_levels_admitted": result["admitted"],
                "buffer_levels": [buffer["size"] for buffer in result["buffers"]],
                "train_seconds": round(result["seconds"], 1),
                "score_seconds": round(result["score_seconds"], 3),
                "generate_seconds": round(result["generate_seconds"], 3),
                "total_steps": total_steps,
                "return_by_iteration": result["iterations"]["return"].round(3).tolist(),
                "kind_by_iteration": result["iterations"]["kind"].astype(int).tolist(),
            }
        )
    )


if __name__ == "__main__":
    main()
