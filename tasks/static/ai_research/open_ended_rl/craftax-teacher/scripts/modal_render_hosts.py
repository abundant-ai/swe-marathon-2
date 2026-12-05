"""Compare the two renderers on several Linux CPU hosts. Author-side tooling.

The fast renderer and Craftax's own agree exactly on the GPUs and on the
author's machine. On a CPU the compiler may round a multiply-and-add
differently in the two programs, by the last bit of a float. This runs the
comparison in several containers at once, which land on different host
processors, and reports for each the processor and how much the pictures
differ.

From the repository root:
    MODAL_ENVIRONMENT=testing uv run --frozen modal run <this file> --hosts 12
"""

from __future__ import annotations

import json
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
app = modal.App("craftax-teacher-render-hosts")
image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install(*PINS)
    .run_commands(
        'python -c "from craftax.craftax.constants import load_all_textures as f; f()"'
    )
    .add_local_dir(TASK / "common", "/task/common", copy=True)
    .add_local_dir(TASK / "scripts", "/task/scripts", copy=True)
)


@app.function(
    image=image, cpu=4, memory=16384, timeout=1800, single_use_containers=True
)
def compare_on_host(index: int) -> dict:
    """Run the comparison in this container and name its processor."""
    import os
    import sys

    os.environ["JAX_PLATFORMS"] = "cpu"
    sys.path[:0] = ["/task/common", "/task/scripts"]
    import render_equality

    cpu = Path("/proc/cpuinfo").read_text().splitlines()
    model = next(
        (line.split(":", 1)[1].strip() for line in cpu if "model name" in line),
        "unknown",
    )
    flags = next(
        (line.split(":", 1)[1].split() for line in cpu if line.startswith("flags")),
        [],
    )
    told = render_equality.compare(envs=18, steps=60)
    return {
        "host": index,
        "processor": model,
        "features": [name for name in ("fma", "avx2", "avx512f") if name in flags],
        **{key: value for key, value in told.items() if key != "pictures_showing"},
    }


@app.function(
    image=image, cpu=4, memory=16384, timeout=1800, single_use_containers=True
)
def probe_on_host(index: int) -> dict:
    """On a host where the renderers differ, find which drawing step does it."""
    import os
    import sys

    os.environ["JAX_PLATFORMS"] = "cpu"
    sys.path[:0] = ["/task/common", "/task/scripts"]
    cpu = Path("/proc/cpuinfo").read_text().splitlines()
    flags = next(
        (line.split(":", 1)[1].split() for line in cpu if line.startswith("flags")),
        [],
    )
    if "avx512f" not in flags:
        # Hold the container briefly so the other probes start elsewhere.
        import time

        time.sleep(20)
        return {"host": index, "avx512f": False}
    import jax
    import jax.numpy as jnp
    from craftax.craftax.craftax_state import EnvParams, StaticEnvParams
    from craftax.craftax.game_logic import craftax_step
    from craftax.craftax.renderer import make_craftax_pixel_renderer
    from craftax_teacher import env as env_lib
    from craftax_teacher import levels
    from craftax_teacher.fast_render import make_fast_pixel_renderer

    envs, steps = 18, 40
    params, static = EnvParams(), StaticEnvParams()
    stocked = {n: 6 for n in ("wood", "stone", "coal", "iron", "arrows", "torches")}
    stocked.update(bow=1, pickaxe=2, sword=2, books=2)
    specs = [
        levels.level_from_dict({"floor": i % levels.NUM_FLOORS, "inventory": stocked})
        for i in range(envs)
    ]
    spec = jax.tree_util.tree_map(lambda *leaves: jnp.stack(leaves), *specs)
    build = jax.vmap(levels.build_level, in_axes=(0, 0, None, None))
    states = jax.jit(lambda s, k: build(s, k, params, static))(
        spec, jax.random.split(jax.random.PRNGKey(0), envs)
    )
    step = jax.vmap(lambda k, s, a: craftax_step(k, s, a, params, static)[0])

    def advance(states, key):
        k_act, k_env = jax.random.split(key)
        actions = jax.random.randint(k_act, (envs,), 0, env_lib.NUM_ACTIONS)
        return step(jax.random.split(k_env, envs), states, actions), None

    states, _ = jax.jit(lambda s, k: jax.lax.scan(advance, s, k))(
        states, jax.random.split(jax.random.PRNGKey(1), steps)
    )
    k_light, k_sleep = jax.random.split(jax.random.PRNGKey(2))
    drawn = states.replace(
        light_level=jax.random.uniform(k_light, (envs,)),
        is_sleeping=jax.random.bernoulli(k_sleep, 0.2, (envs,)),
    )
    theirs = jax.vmap(make_craftax_pixel_renderer(10))
    ours = jax.vmap(make_fast_pixel_renderer(10))
    theirs_plain = jax.vmap(make_craftax_pixel_renderer(10, do_night_noise=False))
    ours_plain = jax.vmap(make_fast_pixel_renderer(10, do_night_noise=False))

    def count(a, b):
        return int((a != b).sum())

    apart_theirs, apart_ours = jax.jit(theirs)(drawn), jax.jit(ours)(drawn)
    joint_theirs, joint_ours = jax.jit(lambda s: (theirs(s), ours(s)))(drawn)
    day = drawn.replace(light_level=jnp.ones(envs))
    day_theirs, day_ours = jax.jit(lambda s: (theirs(s), ours(s)))(day)
    plain_theirs, plain_ours = jax.jit(lambda s: (theirs_plain(s), ours_plain(s)))(
        drawn
    )
    differs = joint_theirs != joint_ours
    per_picture = differs.reshape(envs, -1).sum(axis=1)
    surface = drawn.player_level == 0
    map_rows = differs[:, :90].sum()
    return {
        "host": index,
        "avx512f": True,
        "values": int(joint_theirs.size),
        "separate_programs": count(apart_theirs, apart_ours),
        "one_program": count(joint_theirs, joint_ours),
        "craftax_alone_vs_craftax_in_one_program": count(apart_theirs, joint_theirs),
        "fast_alone_vs_fast_in_one_program": count(apart_ours, joint_ours),
        "full_daylight": count(day_theirs, day_ours),
        "night_noise_off": count(plain_theirs, plain_ours),
        "differing_in_surface_pictures": int((per_picture * surface).sum()),
        "differing_in_other_pictures": int((per_picture * ~surface).sum()),
        "differing_in_map_rows": int(map_rows),
        "differing_in_inventory_rows": int(differs.sum() - map_rows),
        "surface_pictures": int(surface.sum()),
        "light_of_surface_pictures": [
            round(float(v), 3) for v, s in zip(drawn.light_level, surface) if s
        ],
    }


@app.local_entrypoint()
def main(hosts: int = 12, probe: bool = False) -> None:
    """Run in `hosts` containers at once and save what each one found."""
    if probe:
        for row in probe_on_host.map(range(hosts)):
            if row["avx512f"]:
                print(json.dumps(row))
        return
    found = list(compare_on_host.map(range(hosts)))
    (TASK / "experiment" / "render_hosts.json").write_text(json.dumps(found, indent=2))
    for row in found:
        print(json.dumps(row))
