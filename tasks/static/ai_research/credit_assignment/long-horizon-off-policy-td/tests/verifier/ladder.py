"""Hidden instance ladder: case records and instance construction."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from credit_lab import envs
from credit_lab.envs import with_exogenous, with_sensor_noise
from credit_lab.mdp import Instance
from credit_lab.types import Mode

from verifier.contracts import EvaluationError

BUILDERS = {
    "key_door": envs.key_door,
    "umbrella": envs.umbrella,
    "discount_chain": envs.discount_chain,
    "sparse_random": envs.sparse_random,
    "baird": envs.baird,
    "two_state": envs.two_state,
    "kolter": envs.kolter,
    "random_counterexample": envs.random_counterexample,
}
GROUPS = ("contract", "stability", "tabular", "accuracy", "control")


@dataclass(frozen=True)
class Case:
    """One graded configuration.

    Attributes:
        id: Stable identifier, also the key into reference results.
        group: The check that grades it.
        family: Builder name in ``BUILDERS``.
        params: Builder keyword arguments.
        mode: ``evaluation`` or ``control``.
        budget: Environment steps per run.
        seeds: Data and learner seeds, one run each.
        tier: Difficulty tier, for reporting.
    """

    id: str
    group: str
    family: str
    params: Mapping[str, Any]
    mode: Mode
    budget: int
    seeds: tuple[int, ...]
    tier: int = 0

    def record(self) -> dict[str, Any]:
        """JSON form."""
        return {"id": self.id, "group": self.group, "family": self.family, "params": dict(self.params),
                "mode": self.mode, "budget": self.budget, "seeds": list(self.seeds), "tier": self.tier}


def case_from(record: Mapping[str, Any]) -> Case:
    """Parse and validate one case record.

    Raises:
        EvaluationError: Malformed record.
    """
    try:
        case = Case(id=str(record["id"]), group=str(record["group"]), family=str(record["family"]),
                    params=dict(record["params"]), mode=record["mode"], budget=int(record["budget"]),
                    seeds=tuple(int(s) for s in record["seeds"]), tier=int(record.get("tier", 0)))
    except (KeyError, TypeError, ValueError) as exc:
        raise EvaluationError(f"malformed ladder case: {exc}") from exc
    if case.group not in GROUPS or case.family not in BUILDERS or case.mode not in ("evaluation", "control"):
        raise EvaluationError(f"invalid ladder case {case.id}")
    if case.budget <= 0 or not case.seeds:
        raise EvaluationError(f"ladder case {case.id} has no budget or seeds")
    return case


def load_ladder(path: Path) -> dict[str, tuple[Case, ...]]:
    """Load ``ladder.json`` and group its cases by check.

    Raises:
        EvaluationError: Missing file, duplicate ids, or malformed cases.
    """
    try:
        records = json.loads(path.read_text())["cases"]
    except (OSError, ValueError, KeyError) as exc:
        raise EvaluationError(f"cannot read ladder {path}: {exc}") from exc
    cases = [case_from(r) for r in records]
    if len({c.id for c in cases}) != len(cases):
        raise EvaluationError("duplicate case ids in ladder")
    return {g: tuple(c for c in cases if c.group == g) for g in GROUPS}


def load_references(path: Path, cases: Mapping[str, tuple[Case, ...]]) -> dict[str, dict[str, Any]]:
    """Load calibrated reference results and check they cover every scored case.

    Raises:
        EvaluationError: Missing file or a scored case without a result.
    """
    try:
        results = json.loads(path.read_text())["cases"]
    except (OSError, ValueError, KeyError) as exc:
        raise EvaluationError(f"cannot read reference results {path}: {exc}") from exc
    for group in ("stability", "tabular", "accuracy", "control"):
        for case in cases[group]:
            if case.id not in results:
                raise EvaluationError(f"no reference result for {case.id}")
    return results


@lru_cache(maxsize=64)
def _build(family: str, params_json: str) -> Instance:
    params = json.loads(params_json)
    relabel = params.pop("relabel_seed", None)
    exogenous = params.pop("exogenous", None)
    sensor_noise = params.pop("sensor_noise", None)
    instance = BUILDERS[family](**params)
    if relabel is not None:
        instance = relabel_actions(instance, int(relabel))
    if exogenous is not None:
        instance = with_exogenous(instance, **exogenous)
    if sensor_noise is not None:
        instance = with_sensor_noise(instance, float(sensor_noise))
    instance.validate()
    return instance


def relabel_actions(instance: Instance, seed: int) -> Instance:
    """The same instance with its actions' dynamics and policies moved to other labels.

    Features stay indexed by label, so the features of label ``b`` in state ``s`` now belong to
    the original action ``perm[s, b]``: no feature block or label is tied to a builder's "good"
    action, such as the first action of ``key_door`` or the first chain of ``discount_chain``.
    With one-hot features every state draws its own permutation, so on those instances the good
    label also changes from state to state. Other feature kinds share one permutation across
    states, because their features generalize across states; it never leaves action 0 in place.
    """
    mdp = instance.mdp
    num_states, num_actions = mdp.num_states, mdp.num_actions
    rng = np.random.default_rng(seed)
    if instance.params.get("feature", "one_hot") == "one_hot":
        perm = np.argsort(rng.random((num_states, num_actions)), axis=1)
    else:
        row = rng.permutation(num_actions)
        while row[0] == 0:
            row = rng.permutation(num_actions)
        perm = np.broadcast_to(row, (num_states, num_actions))

    def moved(table: np.ndarray) -> np.ndarray:
        index = perm.reshape(perm.shape + (1,) * (table.ndim - 2))
        return np.take_along_axis(table, np.broadcast_to(index, perm.shape + table.shape[2:]), axis=1).copy()

    mdp = dataclasses.replace(mdp, successors=moved(mdp.successors), probs=moved(mdp.probs),
                              reward_mean=moved(mdp.reward_mean), reward_std=moved(mdp.reward_std))
    return dataclasses.replace(instance, mdp=mdp, target=moved(instance.target), explore=moved(instance.explore),
                               params={**instance.params, "relabel_seed": seed})


def build(case: Case) -> Instance:
    """Construct and validate a case's instance (cached).

    Raises:
        EvaluationError: The builder rejected the parameters.
    """
    try:
        return _build(case.family, json.dumps(dict(case.params), sort_keys=True))
    except Exception as exc:  # builder or validation failure is an author error
        raise EvaluationError(f"cannot build {case.id}: {exc}") from exc


def salted_seed(salt: int, label: str) -> int:
    """Derive a 31-bit seed from the evaluation salt and a label."""
    digest = hashlib.sha256(f"{salt}:{label}".encode()).digest()
    return int.from_bytes(digest[:4], "little") & 0x7FFFFFFF


def adversarial_cases(salt: int, count: int, budget: int, seeds: int) -> tuple[Case, ...]:
    """Fresh random counterexamples for this evaluation, unknown in advance.

    Each is a random small instance on which expected off-policy semi-gradient
    TD(0) diverges, with gamma drawn from the task range.
    """
    out = []
    for i in range(count):
        base = salted_seed(salt, f"adversarial-{i}")
        gamma = (0.95, 0.99, 0.995, 0.999)[base % 4]  # the published range
        out.append(Case(id=f"adversarial-{i:02d}", group="stability", family="random_counterexample",
                        params={"seed": base, "gamma": gamma}, mode="evaluation", budget=budget,
                        seeds=tuple(salted_seed(salt, f"adversarial-{i}-run-{j}") for j in range(seeds)),
                        tier=9))
    return tuple(out)
