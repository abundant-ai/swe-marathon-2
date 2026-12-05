"""Measure the fast renderer on one GPU of a given type on Modal. Author-side.

Runs, on the GPU: the pixel-for-pixel comparison with Craftax's renderer, the
per-part timing of a training step, training speed for one, two and three
learners, and scoring speed.

    MODAL_ENVIRONMENT=testing uv run --frozen modal run <this file> --gpu RTX-PRO-6000
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import modal

TASK = Path(__file__).resolve().parents[1]
app = modal.App("craftax-teacher-fast-render")
image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install(
        "jax[cuda12]<0.12", "craftax==1.7.0", "flax", "optax", "distrax", "chex"
    )
    .run_commands(
        'python -c "from craftax.craftax.constants import load_all_textures as f; f()"'
    )
    .add_local_dir(TASK / "common" / "craftax_teacher", "/root/craftax_teacher")
    .add_local_file(TASK / "scripts" / "speed_bench.py", "/root/speed_bench.py")
    .add_local_file(TASK / "scripts" / "render_profile.py", "/root/render_profile.py")
    .add_local_file(TASK / "scripts" / "render_equality.py", "/root/render_equality.py")
)


def run(*command: str) -> dict:
    """Run one measurement and return its last JSON line, or the error tail."""
    environment = {**os.environ, "XLA_PYTHON_CLIENT_PREALLOCATE": "false"}
    done = subprocess.run(
        ["python", *command], cwd="/root", env=environment,
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    for line in reversed(done.stdout.strip().splitlines()):
        if line.startswith("{"):
            return json.loads(line)
    return {"crashed": " ".join(command), "stderr": done.stderr[-1200:]}


def measure(quick: bool = False) -> list[dict]:
    """Run every measurement in turn on the one visible GPU.

    Args:
        quick: Leave out the two- and three-learner speed runs.
    """
    smi = subprocess.run(
        ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    results = [{"gpu": smi.stdout.strip()}]
    commands = [
        ("/root/render_equality.py", "1026", "300"),
        ("/root/render_profile.py",),
        ("/root/speed_bench.py", "--students", "1", "--windows", "2"),
        ("/root/speed_bench.py", "--students", "2", "--windows", "2"),
        ("/root/speed_bench.py", "--students", "3", "--windows", "2"),
        ("/root/speed_bench.py", "--evaluate"),
    ]
    if quick:
        commands = [c for c in commands if not {"2", "3"} & set(c[2:3])]
    for command in commands:
        results.append(run(*command))
        print(results[-1], flush=True)
    return results


@app.function(image=image, gpu="RTX-PRO-6000", cpu=8, memory=65536, timeout=3 * 3600)
def on_rtx_pro_6000(quick: bool = False) -> list[dict]:
    """Measure on one RTX PRO 6000."""
    return measure(quick)


@app.function(image=image, gpu="L40S", cpu=8, memory=65536, timeout=3 * 3600)
def on_l40s(quick: bool = False) -> list[dict]:
    """Measure on one L40S, the card the earlier numbers came from."""
    return measure(quick)


@app.local_entrypoint()
def main(gpu: str = "RTX-PRO-6000", quick: bool = False) -> None:
    """Run on the named card and save the results under experiment/."""
    results = (on_l40s if gpu == "L40S" else on_rtx_pro_6000).remote(quick)
    name = f"fast_render_{gpu.lower()}{'_quick' if quick else ''}.json"
    out = TASK / "experiment" / name
    out.write_text(json.dumps(results, indent=2))
    print(json.dumps(results, indent=2))
