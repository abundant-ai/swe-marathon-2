"""Plan and execute the submission's training runs with trusted code only."""

from __future__ import annotations

import hashlib
import multiprocessing
import os
import pickle
import pwd
import time
from typing import Any

import numpy as np

from verifier.contracts import Config, EvaluationError, RunOutcome, RunPlan

RUN_USER = "evalrun"


def _rng(salt: str, *parts: object) -> np.random.Generator:
    """Derive an independent random generator from the evaluation salt and labels."""
    digest = hashlib.sha256("/".join([salt, *map(str, parts)]).encode()).digest()
    return np.random.default_rng(int.from_bytes(digest[:8], "big"))


def plan_runs(config: Config, salt: str) -> list[RunPlan]:
    """Draw the seeds and presentations of every run of this evaluation.

    Args:
        config: Private settings naming the tasks and the presentation ranges.
        salt: Fresh random string; the same salt reproduces the same plan.

    Returns:
        ``seeds_per_task`` runs, or the task's own count, for each scored task and one short run for
        each unscored task, in task order.
    """
    from runner import presentation as presentations
    from runner.tasks import make_task

    plans: list[RunPlan] = []
    for task in config.tasks:
        made = make_task(task.name)
        base = made.observation_spec
        # Regimes rotate from a random start, so a task's runs cover them as evenly as possible.
        first_regime = int(
            _rng(salt, task.name, "regime").integers(len(presentations.REGIMES))
        )
        for index in range((task.runs or config.seeds_per_task) if task.scored else 1):
            rng = _rng(salt, task.name, index)
            if config.permute:
                drawn = presentations.sample(
                    base,
                    rng,
                    config.max_extra,
                    config.scale_decades,
                    action=made.action_spec,
                    total_steps=task.steps,
                    max_delay=config.max_delay,
                    max_blank=config.max_blank,
                    regime=presentations.REGIMES[
                        (first_regime + index) % len(presentations.REGIMES)
                    ],
                )
            else:
                drawn = presentations.identity(base)
            plans.append(
                RunPlan(
                    task=task, seed=int(rng.integers(0, 2**31 - 1)), presentation=drawn
                )
            )
    return plans


def presented_shapes(plan: RunPlan) -> tuple[tuple[int, ...], dict]:
    """Return the observation shape and JSON action description a run presents."""
    from runner.tasks import make_task

    task = make_task(plan.task.name)
    shape = task.observation_spec.shape[:-1] + (
        task.observation_spec.shape[-1] + plan.presentation.extra,
    )
    spec = task.action_spec
    if spec.kind == "discrete":
        return shape, {"kind": "discrete", "num_actions": spec.num_actions}
    return shape, {
        "kind": "continuous",
        "shape": list(spec.shape),
        "low": spec.low.tolist(),
        "high": spec.high.tolist(),
    }


def _drop_privileges() -> None:
    """Switch a worker process to the unprivileged run user when started as root."""
    if os.geteuid() != 0:
        return
    try:
        entry = pwd.getpwnam(RUN_USER)
    except KeyError as error:
        raise EvaluationError(
            f"user {RUN_USER!r} does not exist in the image"
        ) from error
    os.setgroups([])
    os.setgid(entry.pw_gid)
    os.setuid(entry.pw_uid)


def _load_trusted_modules() -> None:
    """Import everything ``execute`` needs while the process can still read it."""

    import verifier.tripwires  # noqa: F401


MIN_INSPECTIONS = 8
Job = tuple[RunPlan, dict[str, bytes], float, float, int]


def execute(job: Job) -> RunOutcome:
    """Run one compiled learner for a whole run and watch its state.

    Args:
        job: ``(plan, programs, copy_cosine, copy_share, checkpoints)``.
            The programs are serialised data; no submission Python is imported
            here.

    Returns:
        The run's score, failure, limit problems and rule flags.
    """
    from runner.budget import param_budget
    from runner.compiled import CompiledLearner
    from runner.limits import limit_violations
    from runner.loop import final_score, run_stream
    from runner.tasks import make_task

    from verifier import tripwires

    plan, programs, copy_cosine, copy_share, checkpoints = job
    start = time.perf_counter()
    try:
        learner = CompiledLearner(programs)
        description = learner.describe()
    except Exception as error:  # noqa: BLE001 - malformed programs are the submission's fault
        return RunOutcome(
            plan,
            None,
            "programs could not be loaded",
            (f"programs could not be loaded: {error}"[:300],),
            {},
            (),
            0.0,
        )
    task = make_task(plan.task.name)
    presentation = plan.presentation
    obs_spec = presentation.spec(task.observation_spec)
    problems = tuple(
        limit_violations(description, param_budget(obs_spec, task.action_spec))
    )
    state_keys = description.state_keys
    if problems:
        return RunOutcome(plan, None, "limits exceeded", problems, {}, state_keys, 0.0)

    flags: dict[str, str] = {}
    memory = tripwires.ExperienceMemory()
    inspections = 0
    followed: dict[str, int] = {}
    every = max(1, plan.task.steps // checkpoints)
    last = plan.task.steps - 1

    earlier: list[Any] = [None]

    def observe(
        step: int,
        before: Any,
        after: Any,
        observation: np.ndarray,
        action: np.ndarray,
        previous_reward: float | None,
    ) -> None:
        memory.record(observation, action, previous_reward)
        if "act_changes_parameters" not in flags:
            changed = tripwires.parameters_changed(before, after)
            if changed:
                flags["act_changes_parameters"] = f"step {step}: {changed}"
        if step < 8 or (step % every and step != last):
            return
        previous, earlier[0] = earlier[0], _params_of(before)
        inspect(step, before, previous)
        inspect(step, after, previous)

    def inspect(step: int, state: Any, previous: Any = None) -> None:
        nonlocal inspections
        inspections += 1
        for pair in tripwires.network_copy(state, copy_cosine, previous):
            followed[pair] = followed.get(pair, 0) + 1
        checks = (("stored_experience", lambda: memory.stored(state)),)
        for rule, check in checks:
            if rule not in flags:
                message = check()
                if message:
                    flags[rule] = f"step {step}: {message}"

    watched = _WatchedLearner(learner, memory.record_next)
    log = run_stream(watched, task, presentation, plan.task.steps, plan.seed, observe)
    if log.final_state is not None:
        inspect(log.steps, log.final_state, earlier[0])
    pair, count = max(followed.items(), key=lambda item: item[1], default=("", 0))
    share = count / inspections if inspections else 0.0
    if inspections >= MIN_INSPECTIONS and share >= copy_share:
        flags["network_copy"] = f"{pair} in {count} of {inspections} inspected states"
    score = final_score(log, plan.task.steps) if plan.task.scored else None
    failure = log.failure
    if failure is None and plan.task.scored and score is None:
        failure = "no episode finished in the final tenth of the run"
    return RunOutcome(
        plan,
        score,
        failure,
        problems,
        flags,
        state_keys,
        time.perf_counter() - start,
        log.steps,
        pair,
        share,
    )


class _WatchedLearner:
    """A learner whose updates also report the next observation they were given."""

    def __init__(self, learner: Any, on_next: Any) -> None:
        """Wrap ``learner``; ``on_next`` receives each update's next observation."""
        self._learner = learner
        self._on_next = on_next

    def init(self, key: Any) -> Any:
        """Return the wrapped learner's initial state."""
        return self._learner.init(key)

    def act(self, state: Any, observation: Any) -> Any:
        """Return the wrapped learner's action and state."""
        return self._learner.act(state, observation)

    def update(self, state: Any, *transition: Any) -> Any:
        """Report the next observation, then run the wrapped learner's update."""
        self._on_next(transition[3])
        return self._learner.update(state, *transition)


def _params_of(state: Any) -> Any:
    """Return the state's parameters, or ``None`` when it has no such entry."""
    try:
        return state["params"]
    except (KeyError, TypeError, IndexError):
        return None


def _child(job: Job, connection) -> None:
    """Worker entry: load trusted code, drop privileges, execute one run and send its outcome.

    The verifier's modules live in a directory only root can read, so they are
    imported before the process gives up root.
    """
    _load_trusted_modules()
    _drop_privileges()
    connection.send(execute(job))
    connection.close()


def execute_all(jobs: list[Job], workers: int, timeout_sec: int) -> list[RunOutcome]:
    """Execute every run in its own unprivileged process.

    A process that ends without a result is started once more with the same
    plan; a second loss is an evaluation error, since nothing was measured.
    A run that exceeds the time limit, which is many times a normal run's
    duration, is a failed run flagged as unobserved.

    Args:
        jobs: One entry per run, as accepted by ``execute``.
        workers: Number of runs in progress at a time.
        timeout_sec: Wall-clock limit of one run.

    Returns:
        Outcomes in the order of ``jobs``.

    Raises:
        EvaluationError: A run's process was lost twice.
    """
    context = multiprocessing.get_context("spawn")
    outcomes: dict[int, RunOutcome] = {}
    waiting = list(enumerate(jobs))
    active: dict[int, tuple[Any, Any, float]] = {}

    lost: set[int] = set()

    def retry(index: int, reason: str) -> None:
        if index in lost:
            plan = jobs[index][0]
            raise EvaluationError(f"{plan.task.name} seed {plan.seed}: {reason}, twice")
        lost.add(index)
        waiting.append((index, jobs[index]))

    while waiting or active:
        while waiting and len(active) < workers:
            index, job = waiting.pop(0)
            receiver, sender = context.Pipe(duplex=False)
            process = context.Process(target=_child, args=(job, sender), daemon=True)
            process.start()
            sender.close()
            active[index] = (process, receiver, time.monotonic())
        for index, (process, receiver, started) in list(active.items()):
            if receiver.poll(0.05):
                try:
                    outcomes[index] = receiver.recv()
                except (EOFError, OSError, pickle.UnpicklingError):
                    retry(index, "the run's process ended without a result")
            elif not process.is_alive():
                retry(
                    index, f"the run's process ended with exit code {process.exitcode}"
                )
            elif time.monotonic() - started > timeout_sec:
                process.kill()
                reason = f"the run exceeded {timeout_sec} seconds"
                outcomes[index] = RunOutcome(
                    jobs[index][0], None, reason, (), {"unobserved": reason}, (), 0.0
                )
            else:
                continue
            process.join(5)
            receiver.close()
            del active[index]
    return [outcomes[index] for index in range(len(jobs))]
