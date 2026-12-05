"""Run the trainer speed test on 2 x RTX PRO 6000 on Modal. Author-side tooling.

From the repository root:
    uv run --frozen modal run tasks/static/ai_research/open_ended_rl/craftax-teacher/scripts/modal_speed_test.py
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import modal

TASK = Path(__file__).resolve().parents[1]
app = modal.App("craftax-teacher-speed-test")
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
)


def bench(gpu: str, *args: str) -> subprocess.Popen:
    """Start one measurement process pinned to one GPU.

    Args:
        gpu: Index of the GPU to use, as CUDA_VISIBLE_DEVICES.
        args: Arguments for speed_bench.py.

    Returns:
        The running process, with its output captured.
    """
    env = {
        **os.environ,
        "CUDA_VISIBLE_DEVICES": gpu,
        "XLA_PYTHON_CLIENT_PREALLOCATE": "false",
    }
    return subprocess.Popen(
        ["python", "/root/speed_bench.py", *args],
        env=env, cwd="/root", stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )  # fmt: skip


def collect(process: subprocess.Popen) -> dict:
    """Wait for a measurement and return its JSON result or its error tail."""
    out, err = process.communicate()
    for line in reversed(out.strip().splitlines()):
        if line.startswith("{"):
            return json.loads(line)
    return {"test": "crashed", "stderr": err[-1500:]}


@app.function(image=image, gpu="RTX-PRO-6000:2", cpu=16, memory=65536, timeout=3 * 3600)
def speed_test() -> list[dict]:
    """Measure packing on one GPU, then both GPUs at once, then evaluation.

    Returns:
        One result per measurement, in the order they ran.
    """
    results: list[dict] = []
    smi = subprocess.run(
        ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    results.append({"test": "gpus", "nvidia_smi": smi.stdout.strip().splitlines()})
    print(results[-1], flush=True)
    for students in (1, 2, 3):
        results.append(
            collect(bench("0", "--students", str(students), "--windows", "2"))
        )
        print(results[-1], flush=True)
    both = [bench(gpu, "--students", "2", "--windows", "2") for gpu in ("0", "1")]
    for gpu, process in zip(("0", "1"), both):
        results.append({"both_gpus_at_once": gpu, **collect(process)})
        print(results[-1], flush=True)
    results.append(collect(bench("0", "--evaluate")))
    print(results[-1], flush=True)
    return results


@app.local_entrypoint()
def main() -> None:
    """Run the test remotely and save the results beside the experiments."""
    results = speed_test.remote()
    out = TASK / "experiment" / "speed_test_pixels_rtx_pro_6000.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(results, indent=2))
    print(json.dumps(results, indent=2))
