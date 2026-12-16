"""Load and run the exported programs with trusted code only.

Nothing here imports the submission. Each game's programs are read by
``usrl.exported.load`` and trained by ``usrl.exported.run`` in a process of its
own, started by the verifier and switched to an unprivileged user before it
touches the programs. The parent bounds each process's wall-clock time.
"""

from __future__ import annotations

import csv
import hashlib
import json
import multiprocessing
import os
import re
import shutil
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from verifier import sandbox
from verifier.contracts import (
    Config,
    Description,
    EvaluationError,
    GameOutcome,
    GamePlan,
)

SCALAR_CONSTANT = re.compile(
    r"stablehlo\.constant dense<([-+0-9.eE]+)> : tensor<f(?:16|32|64)>"
)
MAX_SCALARS = 4096
INFRASTRUCTURE = "infrastructure"


def _number(salt: str, *parts: object) -> int:
    """Derive a 31-bit number from the evaluation salt and labels."""
    digest = hashlib.sha256("/".join([salt, *map(str, parts)]).encode()).digest()
    return int.from_bytes(digest[:8], "big") % (2**31 - 1)


def plan_games(config: Config, salt: str) -> tuple[GamePlan, ...]:
    """Draw every game's seeds and the seeds of its probe and inspections.

    Args:
        config: Private settings naming the games and the number of seeds.
        salt: The evaluation's salt; the same salt reproduces the same plan.

    Returns:
        One plan per game, in the order of the settings.
    """
    plans = []
    for name in config.games:
        seeds: list[int] = []
        index = 0
        while len(seeds) < config.seeds:
            seed = _number(salt, name, "seed", index)
            index += 1
            if seed not in seeds:
                seeds.append(seed)
        low, high = config.anchors[name]
        plans.append(
            GamePlan(
                name,
                low,
                high,
                tuple(seeds),
                _number(salt, name, "probe"),
                _number(salt, name, "watch"),
            )
        )
    return tuple(plans)


def store_programs(root: Path, name: str, files: dict[str, bytes]) -> Path:
    """Write one game's exported files where the run processes can read them."""
    directory = root / name
    directory.mkdir(mode=0o755)
    for filename, data in files.items():
        path = directory / filename
        path.write_bytes(data)
        path.chmod(0o644)
    return directory


def _platform(device: str | None) -> None:
    """Choose the JAX platform before JAX is imported in this process."""
    if device == "cpu":
        os.environ["JAX_PLATFORMS"] = "cpu"
    elif os.environ.get("JAX_PLATFORMS", "") not in ("", "cuda"):
        os.environ.pop("JAX_PLATFORMS")


def describe(job: dict) -> dict:
    """Validate one game's programs with the framework's loader and describe them.

    Args:
        job: ``directory``, ``env_id``, ``seeds``, ``env_kwargs``, ``x64`` and
            ``max_bytes``.

    Returns:
        ``{"failure": reason}`` when the loader refuses the programs, else the
        fields of ``Description``.
    """
    _platform("cpu")
    from usrl import exported

    try:
        programs = exported.load(
            job["directory"],
            job["env_id"],
            job["seeds"],
            env_kwargs=job["env_kwargs"],
            x64=job["x64"],
            max_bytes=job["max_bytes"],
        )
    except Exception as error:  # noqa: BLE001 - whatever the loader raises on these files is the submission's fault
        return {"failure": f"the loader refused the programs: {str(error)[:400]}"}
    scalars: set[float] = set()
    for program in programs.exported.values():
        for text in SCALAR_CONSTANT.findall(program.mlir_module()):
            try:
                scalars.add(float(text))
            except ValueError:
                continue
    spec = exported._make_env(job["env_id"], job["env_kwargs"]).spec
    report = programs.report
    return {
        "state": {k: [list(v[0]), v[1]] for k, v in report["state"].items()},
        "info": list(report["info"]),
        "bytes": int(report["bytes"]),
        "constant_bytes": int(report["constant_bytes"]),
        "constant_source": report["constant_bytes_source"],
        "scalars": sorted(scalars)[:MAX_SCALARS],
        "carry_action": bool(programs.carry_action_across_reset),
        "obs_shape": list(spec.obs_shape),
        "n_actions": int(spec.n_actions),
    }


def description_of(result: dict) -> Description:
    """Rebuild a ``Description`` from what ``describe`` sent."""
    return Description(
        state={k: (tuple(v[0]), str(v[1])) for k, v in result["state"].items()},
        info=tuple(result["info"]),
        bytes=result["bytes"],
        constant_bytes=result["constant_bytes"],
        constant_source=result["constant_source"],
        scalars=tuple(result["scalars"]),
        carry_action=result["carry_action"],
        obs_shape=tuple(result["obs_shape"]),
        n_actions=result["n_actions"],
    )


def final_scores(
    path: Path, seeds: list[int], total_steps: int, final_fraction: float
) -> tuple[list[float | None], list[int]]:
    """Return per seed the mean return of the episodes ending in the final part of the run.

    Args:
        path: The ``episodes.csv`` the trusted loop wrote.
        seeds: The run's seeds, in lane order.
        total_steps: The run's length.
        final_fraction: Episodes ending after ``(1 - final_fraction) * total_steps``
            steps count.

    Returns:
        The means (``None`` for a seed without such an episode) and the episode counts.
    """
    returns: dict[int, list[float]] = {seed: [] for seed in seeds}
    first = (1.0 - final_fraction) * total_steps
    with path.open(newline="") as handle:
        for row in csv.DictReader(handle):
            if float(row["step"]) > first:
                returns[int(row["seed"])].append(float(row["return"]))
    means = [
        sum(returns[seed]) / len(returns[seed]) if returns[seed] else None
        for seed in seeds
    ]
    return means, [len(returns[seed]) for seed in seeds]


def train(job: dict) -> dict:
    """Train one game from its programs and watch the state for rule violations.

    Args:
        job: ``directory``, ``out``, the game (``env_id``, ``seeds``,
            ``probe_seed``, ``watch_seed``) and the settings ``describe`` takes
            plus the run's.

    Returns:
        The fields of ``GameOutcome`` other than the plan, as plain data.
    """
    started = time.perf_counter()
    _platform(job["device"])
    import jax
    from usrl import exported

    from verifier import taps, tripwires

    device = job["device"]
    try:
        jax.devices(device)
    except (RuntimeError, IndexError) as error:
        if not (device == "gpu" and job["cpu_fallback"]):
            return {INFRASTRUCTURE: f"no JAX {device} device is visible: {error}"}
        device = "cpu"
    seeds = list(job["seeds"])
    try:
        programs = exported.load(
            job["directory"],
            job["env_id"],
            len(seeds),
            env_kwargs=job["env_kwargs"],
            x64=job["x64"],
            max_bytes=job["max_bytes"],
        )
        tapped = taps.tap(programs, job["history"])
    except Exception as error:  # noqa: BLE001 - as in ``describe``
        return {"failure": f"the programs could not be loaded: {str(error)[:300]}"}
    watch = tripwires.Watch(
        len(seeds),
        job["total_steps"],
        job["block_steps"],
        job["history"],
        job["checkpoints"],
        job["watched_lanes"],
        job["copy_cosine"],
        job["copy_share"],
        job["watch_seed"],
    )
    state_keys = sorted({name.split("/", 1)[0] for name in programs.report["state"]})
    result: dict[str, Any] = {"state_keys": state_keys, "device": device}
    try:
        status = exported.run(
            tapped,
            job["env_id"],
            seeds,
            job["total_steps"],
            job["out"],
            env_kwargs=job["env_kwargs"],
            block_steps=job["block_steps"],
            on_block=watch.on_block,
            probe_every=job["probe_every"] or None,
            probe_seed=job["probe_seed"],
            log_interval=job["log_interval"],
            device=device,
            verbose=False,
        )
    except Exception as error:  # noqa: BLE001 - a program that fails while running is the submission's fault
        result["failure"] = (
            f"the run stopped after step {watch.last_step}: {type(error).__name__}: {str(error)[:300]}"
        )
        result["steps"] = watch.last_step
    else:
        finals, episodes = final_scores(
            Path(job["out"]) / "episodes.csv",
            seeds,
            job["total_steps"],
            job["final_fraction"],
        )
        result.update(
            finals=finals,
            episodes=episodes,
            diverged={str(k): int(v) for k, v in status["diverged"].items()},
            probe=status["probe"],
            steps=int(status["step"]),
        )
    result["rule_flags"] = watch.flags()
    result["rule_notes"] = watch.notes()
    result["seconds"] = time.perf_counter() - started
    return result


def outcome_of(plan: GamePlan, result: dict) -> GameOutcome:
    """Rebuild a ``GameOutcome`` from what ``train`` sent."""
    return GameOutcome(
        plan=plan,
        failure=result.get("failure"),
        finals=tuple(result.get("finals", ())),
        episodes=tuple(result.get("episodes", ())),
        diverged=dict(result.get("diverged", {})),
        probe=dict(result.get("probe", {})),
        rule_flags=dict(result.get("rule_flags", {})),
        rule_notes=dict(result.get("rule_notes", {})),
        state_keys=tuple(result.get("state_keys", ())),
        steps=int(result.get("steps", 0)),
        seconds=float(result.get("seconds", 0.0)),
        device=str(result.get("device", "")),
    )


def _child(target: Callable[[dict], dict], job: dict, who, connection) -> None:
    """Worker entry: import trusted code, drop privileges, do the job, send JSON back.

    The verifier's modules live in a directory only root can read, so they are
    imported before the process gives up root. The result crosses back as JSON
    text, which the parent parses as data.
    """
    import verifier.taps
    import verifier.tripwires  # noqa: F401

    scratch = job.get("out") or tempfile.gettempdir()
    os.environ.update(HOME=scratch, TMPDIR=scratch, MPLCONFIGDIR=scratch)
    sandbox.drop_privileges(who)
    connection.send(json.dumps(target(job)))
    connection.close()


def run_all(
    target: Callable[[dict], dict],
    jobs: list[dict],
    workers: int,
    timeout_sec: int,
    who: tuple[int, int] | None,
) -> list[dict]:
    """Run every job in its own unprivileged process.

    A process that ends without a result is started once more; a second loss is
    an evaluation error, since nothing was measured. A job that exceeds the time
    limit is killed and reported as ``{"timeout": seconds}``.

    Args:
        target: ``describe`` or ``train``.
        jobs: One entry per game.
        workers: Number of processes at a time.
        timeout_sec: Wall-clock limit of one job.
        who: The uid and gid the processes switch to, or ``None``.

    Returns:
        Results in the order of ``jobs``.

    Raises:
        EvaluationError: A process was lost twice, or reported that the machine
            cannot run the job.
    """
    context = multiprocessing.get_context("spawn")
    results: dict[int, dict] = {}
    waiting = list(enumerate(jobs))
    active: dict[int, tuple[Any, Any, float]] = {}
    lost: set[int] = set()

    def retry(index: int, reason: str) -> None:
        if index in lost:
            raise EvaluationError(f"{jobs[index]['env_id']}: {reason}, twice")
        lost.add(index)
        waiting.append((index, jobs[index]))

    try:
        while waiting or active:
            while waiting and len(active) < workers:
                index, job = waiting.pop(0)
                receiver, sender = context.Pipe(duplex=False)
                process = context.Process(
                    target=_child, args=(target, job, who, sender), daemon=True
                )
                process.start()
                sender.close()
                active[index] = (process, receiver, time.monotonic())
            for index, (process, receiver, started) in list(active.items()):
                if receiver.poll(0.05):
                    try:
                        results[index] = json.loads(receiver.recv())
                    except (EOFError, OSError, ValueError, TypeError):
                        retry(index, "the process ended without a result")
                elif not process.is_alive():
                    retry(index, f"the process ended with exit code {process.exitcode}")
                elif time.monotonic() - started > timeout_sec:
                    process.kill()
                    results[index] = {"timeout": timeout_sec}
                else:
                    continue
                process.join(5)
                receiver.close()
                del active[index]
    finally:
        for process, _, _ in active.values():
            process.kill()
    for index, result in results.items():
        if INFRASTRUCTURE in result:
            raise EvaluationError(f"{jobs[index]['env_id']}: {result[INFRASTRUCTURE]}")
    return [results[index] for index in range(len(jobs))]


def scratch_for(who: tuple[int, int] | None, prefix: str) -> Path:
    """Create a scratch directory owned by the user a run process switches to."""
    path = Path(tempfile.mkdtemp(prefix=prefix))
    if who is not None:
        os.chown(path, *who)
    return path


def remove(path: Path) -> None:
    """Delete a scratch directory."""
    shutil.rmtree(path, ignore_errors=True)
