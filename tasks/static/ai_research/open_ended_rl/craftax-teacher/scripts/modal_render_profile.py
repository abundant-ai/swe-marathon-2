"""Run render_profile.py on one RTX PRO 6000 on Modal. Author-side tooling."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import modal

TASK = Path(__file__).resolve().parents[1]
app = modal.App("craftax-teacher-render-profile")
image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install(
        "jax[cuda12]<0.12", "craftax==1.7.0", "flax", "optax", "distrax", "chex"
    )
    .run_commands(
        'python -c "from craftax.craftax.constants import load_all_textures as f; f()"'
    )
    .add_local_dir(TASK / "common" / "craftax_teacher", "/root/craftax_teacher")
    .add_local_file(TASK / "scripts" / "render_profile.py", "/root/render_profile.py")
)


@app.function(image=image, gpu="RTX-PRO-6000", cpu=8, memory=32768, timeout=1800)
def profile() -> dict:
    """Run the profile and return its JSON line, or the error tail."""
    done = subprocess.run(
        ["python", "/root/render_profile.py"],
        cwd="/root", capture_output=True, text=True, check=False,
    )  # fmt: skip
    for line in reversed(done.stdout.strip().splitlines()):
        if line.startswith("{"):
            return json.loads(line)
    return {"crashed": done.stderr[-2000:]}


@app.local_entrypoint()
def main() -> None:
    """Run remotely and save the result under experiment/."""
    result = profile.remote()
    (TASK / "experiment" / "render_profile_rtx_pro_6000.json").write_text(
        json.dumps(result, indent=2)
    )
    print(json.dumps(result, indent=2))
