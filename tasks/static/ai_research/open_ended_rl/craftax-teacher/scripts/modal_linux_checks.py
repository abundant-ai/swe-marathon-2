"""Run the author-side checks on Linux, in a Modal container. Author-side tooling.

The process rules that take the network away from generate are Linux's, so
the check of them is skipped on a Mac. This runs the whole set as an ordinary
user, then the network check once more as root, where the worker really runs
as the separate unprivileged user.

From the repository root:
    MODAL_ENVIRONMENT=testing uv run --frozen modal run <this file>
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import modal

TASK = Path(__file__).resolve().parents[1]
# The pins are read on the author's machine only; inside the container this
# module is imported again, where the task folder is not at this path.
PINS = (
    [
        line.replace("jax[cuda12]", "jax")
        for line in (TASK / "environment" / "requirements.txt").read_text().split()
    ]
    if modal.is_local()
    else []
)
app = modal.App("craftax-teacher-linux-checks")
image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install(*PINS, "pytest", "imageio==2.38.2", "imageio-ffmpeg==0.8.2")
    .run_commands(
        'python -c "from craftax.craftax.constants import load_all_textures as f; f()"',
        "useradd -m tester",
    )
    .add_local_dir(
        TASK,
        "/task",
        copy=True,
        ignore=[
            "experiment",
            "dist",
            "environment/data",
            "tests/private",
            "**/__pycache__",
        ],
    )
)


@app.function(image=image, cpu=4, memory=16384, timeout=3600)
def run_checks() -> dict:
    """Run the checks as an ordinary user, then the network check as root."""
    # The tiny end-to-end training check runs here and never on the author's
    # machine. The ordinary user owns the copy so checks that rewrite generated
    # files can do so.
    environment = "JAX_PLATFORMS=cpu PYTHONDONTWRITEBYTECODE=1 CRAFTAX_RUN_TRAINING=1"
    subprocess.run(["chown", "-R", "tester", "/task"], check=False)
    command = (
        f"cd /task && {environment} python -m pytest -q -p no:cacheprovider checks"
    )
    as_user = subprocess.run(
        ["su", "tester", "-c", command], capture_output=True, text=True, check=False
    )
    as_root = subprocess.run(
        ["bash", "-c", command + " -k has_no_network"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    kernel = subprocess.run(
        ["uname", "-a"], capture_output=True, text=True, check=False
    )
    return {
        "kernel": kernel.stdout.strip(),
        "as_user": {"exit": as_user.returncode, "tail": as_user.stdout[-2500:]},
        "as_root": {"exit": as_root.returncode, "tail": as_root.stdout[-2500:]},
    }


@app.local_entrypoint()
def main() -> None:
    """Run remotely and save the result under experiment/."""
    result = run_checks.remote()
    (TASK / "experiment" / "linux_checks.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
