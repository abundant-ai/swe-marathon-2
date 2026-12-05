"""Score the latest checkpoint of a training process that was stopped early.

Trusted process:

    python -m verifier.salvage GPU RUN_FOLDER OUT_JSON

RUN_FOLDER is the folder a training shard kept up to date. Its learners are
scored on the same worlds as finished learners; the result says how far each
was trained.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def main() -> None:
    """Score one checkpoint and write the result as JSON."""
    gpu, run_folder, out = sys.argv[1:4]
    os.environ["CUDA_VISIBLE_DEVICES"] = gpu
    from craftax_teacher import train

    from verifier import evaluate

    private = json.loads(Path("/tests/private/seeds.json").read_text())
    params, about = train.load_checkpoint(Path(run_folder))
    scored = evaluate.report_outcome(
        params,
        len(about["seeds"]),
        private["worlds_seed"],
        private["eval_worlds"],
        private["eval_attempts"],
        private["eval_steps"],
    )
    Path(out).write_text(
        json.dumps(
            {
                "seeds": about["seeds"],
                "scores": [row["outcome"] for row in scored],
                "details": scored,
                "total_steps": about["steps_total"],
                "steps_trained": about["steps_done"],
                "iterations_trained": about["iterations_done"],
                "partial": True,
            }
        )
    )


if __name__ == "__main__":
    main()
