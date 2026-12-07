"""The contract: interface, prefix dependence, decentralization, purity, determinism, speed, and unit tests.

Every function raises ``CandidateFailure`` with a reason when the submission
breaks the contract.
"""

from __future__ import annotations

import os
import pwd
import shutil
import subprocess
import xml.etree.ElementTree as ElementTree
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from coop_lab.delivery import Delivery
from coop_lab.instances import Instance, Materialized, materialize
from coop_lab.runner import BATCH_SIZE
from coop_lab.sampling import sample_trajectories, to_episode
from coop_lab.types import Episode
from verifier.contracts import CandidateFailure, VerificationContext
from verifier.runs import DEFINITIONS, build_probes, call_seconds
from verifier.sandbox import RemoteLearner, Slots, kill_user

PREFIX_CUT = 3
SMOKE_INSTANCES = (
    Instance("climb", {"num_agents": 3, "num_actions": 3, "penalty": 40.0, "stages": 12}, epsilon=0.3, seed=901),
    Instance("partial", {"variant": "dec_tiger", "noise": 0.2}, epsilon=(0.2, 0.4),
             delivery=Delivery("delayed", delay=4), seed=902),
    Instance("coupled_grid", {"num_agents": 3, "cells": 3, "degree": 2, "horizon": 20, "interaction": "kwise"},
             state_features="aliased", feature_dim=24, delivery=Delivery("windowed", window=3), epsilon=0.3,
             seed=903),
)
BENCHMARK = Instance("climb", {"num_agents": 8, "num_actions": 5, "penalty": 50.0, "stages": 500},
                     state_features="aliased", feature_dim=256, alias=0.0, epsilon=0.3, seed=904)


def batches(inst: Materialized, seed: int, count: int) -> list[list[Episode]]:
    """``count`` batches of behavior episodes."""
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(count):
        trajs = sample_trajectories(inst.game, inst.behavior, BATCH_SIZE, rng)
        out.append([to_episode(t, inst.game, inst.features, inst.behavior, inst.target, inst.instance.delivery)
                    for t in trajs])
    return out


def resuffix(episode: Episode, donor: Episode, cut: int) -> Episode:
    """``episode`` up to step ``cut`` (states, observations, distributions to ``cut``, actions to ``cut``,
    rewards before ``cut``), followed by ``donor``'s later rows."""
    T = episode.length
    def splice(a: np.ndarray, b: np.ndarray, upto: int) -> np.ndarray:
        out = b.copy()
        out[:upto] = a[:upto]
        return out
    if donor.length != T:
        raise ValueError("donor must have the same length")
    return Episode(states=splice(episode.states, donor.states, cut + 1),
                   observations=splice(episode.observations, donor.observations, cut + 1),
                   actions=splice(episode.actions, donor.actions, cut + 1),
                   behavior_probs=splice(episode.behavior_probs, donor.behavior_probs, cut + 1),
                   target_probs=splice(episode.target_probs, donor.target_probs, cut + 1),
                   rewards=splice(episode.rewards, donor.rewards + 1.0, cut),
                   discounts=splice(episode.discounts, donor.discounts, cut))


def check_queries(remote: RemoteLearner, context: VerificationContext, inst: Materialized, seed: int) -> dict:
    """Shapes, finiteness, prefix dependence, purity, and decentralization on one trained learner."""
    probes, _, _ = build_probes(inst, seed)
    episodes = [ep for ep in probes.episodes if ep.length > PREFIX_CUT + 1]
    rows = sum(ep.length + 1 for ep in episodes)
    what = (*DEFINITIONS, "values")
    before = remote.snapshot(call_seconds(context, rows))
    if before is None:
        raise CandidateFailure("the learner cannot be pickled, so query purity cannot be checked")
    first = remote.query(episodes, what, call_seconds(context, 3 * rows))
    for key in what:
        if not np.all(np.isfinite(first[key])):
            raise CandidateFailure(f"{key} returned non-finite numbers")
    # Prefix dependence: the same prefixes with other windows' suffixes.
    by_length: dict[int, list[int]] = {}
    for k, ep in enumerate(episodes):
        by_length.setdefault(ep.length, []).append(k)
    spliced = []
    for k, ep in enumerate(episodes):
        group = by_length[ep.length]
        donor = group[(group.index(k) + 1) % len(group)]
        spliced.append(resuffix(ep, episodes[donor], PREFIX_CUT) if donor != k else ep)
    second = remote.query(spliced, what, call_seconds(context, 3 * rows))
    start_c, start_v = 0, 0
    for ep in episodes:
        for key in DEFINITIONS:
            a = first[key][start_c:start_c + PREFIX_CUT + 1]
            b = second[key][start_c:start_c + PREFIX_CUT + 1]
            if not np.array_equal(a, b):
                raise CandidateFailure(f"{key} credit of a step changed when later steps of the episode changed")
        if not np.array_equal(first["values"][start_v:start_v + PREFIX_CUT + 1],
                              second["values"][start_v:start_v + PREFIX_CUT + 1]):
            raise CandidateFailure("values of a step changed when later steps of the episode changed")
        start_c += ep.length
        start_v += ep.length + 1
    third = remote.query(episodes, what, call_seconds(context, 3 * rows))
    if any(not np.array_equal(first[k], third[k]) for k in what):
        raise CandidateFailure("repeating a query gave different outputs")
    # Decentralization: row i of policy must not depend on other rows.
    obs_table = inst.features.observations  # (N, O, d_o)
    N, O = obs_table.shape[0], obs_table.shape[1]
    rng = np.random.default_rng(seed + 1)
    base = obs_table[np.arange(N), rng.integers(O, size=N)]
    variants = [base]
    for i in range(N):
        other = obs_table[np.arange(N), rng.integers(O, size=N)].copy()
        other[i] = base[i]
        other[(i + 1) % N] = rng.standard_normal(obs_table.shape[2])  # also an unseen row
        if N > 1:
            variants.append(other)
    probs = remote.policy(np.stack(variants), call_seconds(context, len(variants)))
    if probs.shape != (len(variants), N, inst.game.num_actions) or not np.all(np.isfinite(probs)):
        raise CandidateFailure("policy must return a finite (N, A) array")
    for k in range(1, len(variants)):
        i = k - 1
        if not np.array_equal(probs[0, i], probs[k, i]):
            raise CandidateFailure(f"policy row {i} changed when other agents' observations changed")
    after = remote.snapshot(call_seconds(context, rows))
    if after != before:
        raise CandidateFailure("values, credit, or policy changed the learner's state")
    return first


def smoke(context: VerificationContext, slots: Slots, code: Path, inst_desc: Instance) -> dict[str, Any]:
    """Train two learners on the same batches and compare every query bitwise."""
    inst = materialize(inst_desc)
    data = batches(inst, inst_desc.seed + 11, 3)
    outputs = []
    for _ in range(2):
        with slots.slot(context.scratch) as (user, cpu, work):
            with RemoteLearner(context, code, work, user, cpu) as remote:
                remote.init(inst.spec, "evaluation", context.limits.min_call_seconds * 2)
                for batch in data:
                    remote.update(batch, 4 * context.limits.min_call_seconds)
                outputs.append(check_queries(remote, context, inst, inst_desc.seed + 12))
    for key in outputs[0]:
        if not np.array_equal(outputs[0][key], outputs[1][key]):
            raise CandidateFailure("two learners given the same spec and batches gave different outputs")
    return {"instance": inst.game.name}


def benchmark(context: VerificationContext, slots: Slots, code: Path) -> dict[str, float]:
    """Time one batch of 32 × 500 steps at N = 8, A = 5, d_s = 256, and ``credit`` on 1,000 steps."""
    lim = context.limits
    inst = materialize(BENCHMARK)
    data = batches(inst, 77, 2)
    first, second = data[0], data[1]
    long_episode = Episode(
        states=np.concatenate([second[0].states[:-1], second[1].states]),
        observations=np.concatenate([second[0].observations[:-1], second[1].observations]),
        actions=np.concatenate([second[0].actions, second[1].actions]),
        behavior_probs=np.concatenate([second[0].behavior_probs[:-1], second[1].behavior_probs]),
        target_probs=np.concatenate([second[0].target_probs[:-1], second[1].target_probs]),
        rewards=np.concatenate([second[0].rewards, second[1].rewards]),
        discounts=np.concatenate([np.full(second[0].length, inst.game.gamma), second[1].discounts]))
    with slots.slot(context.scratch) as (user, cpu, work):
        with RemoteLearner(context, code, work, user, cpu) as remote:
            remote.init(inst.spec, "evaluation", lim.min_call_seconds * 2)
            update = remote.update(first, max(lim.min_call_seconds, 4 * lim.benchmark_seconds))
            if update >= lim.slack * lim.benchmark_seconds:
                raise CandidateFailure(f"update took {update:.2f} CPU s on the benchmark batch, limit "
                                       f"{lim.benchmark_seconds:.0f} s")
            remote.query([long_episode], ("shapley",), max(lim.min_call_seconds, 4 * lim.credit_seconds))
            credit = remote.last_seconds
            if credit >= lim.slack * lim.credit_seconds:
                raise CandidateFailure(f"credit took {credit:.2f} CPU s on a 1,000-step episode, limit "
                                       f"{lim.credit_seconds:.0f} s")
            return {"benchmark_update_seconds": update, "benchmark_credit_seconds": credit,
                    "peak_bytes": float(remote.peak)}


def unit_tests(context: VerificationContext, code: Path) -> dict[str, float]:
    """Run the package's own tests as a sandbox user; at least one must pass and none may fail."""
    user = context.sandbox_users[0] if context.sandbox_users else None
    work = context.scratch / "unit"
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(code, work, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    report = work / "report.xml"
    identity: dict[str, Any] = {}
    if user is not None:
        entry = pwd.getpwnam(user)
        identity = {"user": entry.pw_uid, "group": entry.pw_gid, "extra_groups": []}
        for path in [work, *work.rglob("*")]:
            os.chown(path, entry.pw_uid, entry.pw_gid)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(work), "TMPDIR": str(work), "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": f"{work}:{context.library}", "CUDA_VISIBLE_DEVICES": "", "MPLBACKEND": "Agg",
           "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}
    cmd = [str(context.learner_python), "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
           f"--junitxml={report}", "team_credit"]
    try:
        proc = subprocess.Popen(cmd, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, process_group=0, **identity)
        output, _ = proc.communicate(timeout=context.limits.unit_test_seconds)
    except subprocess.TimeoutExpired as exc:
        os.killpg(proc.pid, 9)
        proc.wait()
        raise CandidateFailure("unit tests exceeded their time limit") from exc
    finally:
        kill_user(user)
    try:
        suite = ElementTree.parse(report).getroot()
        suites = [suite] if suite.tag == "testsuite" else list(suite)
        counts = {k: sum(int(s.get(k, 0)) for s in suites) for k in ("tests", "failures", "errors", "skipped")}
    except (OSError, ElementTree.ParseError) as exc:
        raise CandidateFailure(f"unit tests did not run: {output[-800:].decode(errors='replace')}") from exc
    passed = counts["tests"] - counts["failures"] - counts["errors"] - counts["skipped"]
    if proc.returncode != 0 or counts["failures"] or counts["errors"] or passed < 1:
        raise CandidateFailure(f"unit tests: {passed} passed, {counts['failures']} failed, {counts['errors']} "
                               f"errors: {output[-800:].decode(errors='replace')}")
    shutil.rmtree(work, ignore_errors=True)
    return {"unit_tests_passed": float(passed)}


def smoke_instances() -> tuple[Instance, ...]:
    """The contract's instances."""
    return SMOKE_INSTANCES


def with_seed(inst: Instance, seed: int) -> Instance:
    """The same instance with another seed."""
    return replace(inst, seed=seed)
