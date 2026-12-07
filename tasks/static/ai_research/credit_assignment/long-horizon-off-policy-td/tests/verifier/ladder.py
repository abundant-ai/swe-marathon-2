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
    instance = BUILDERS[family](**params)
    if relabel is not None:
        instance = relabel_actions(instance, int(relabel))
    instance.validate()
    return instance


def relabel_actions(instance: Instance, seed: int) -> Instance:
    """The same instance with its actions' dynamics and policies moved to other labels.

    One permutation for all states, which never leaves action 0 in place. Features stay
    indexed by label, so the features of label ``b`` now belong to the original action
    ``perm[b]``: no feature block or label is tied to a builder's "good" action, such as
    the first action of ``key_door`` or the first chain of ``discount_chain``.
    """
    num_actions = instance.mdp.num_actions
    rng = np.random.default_rng(seed)
    perm = rng.permutation(num_actions)
    while perm[0] == 0:
        perm = rng.permutation(num_actions)
    mdp = instance.mdp
    moved = dataclasses.replace(mdp, successors=mdp.successors[:, perm].copy(), probs=mdp.probs[:, perm].copy(),
                                reward_mean=mdp.reward_mean[:, perm].copy(),
                                reward_std=mdp.reward_std[:, perm].copy())
    return dataclasses.replace(instance, mdp=moved, target=instance.target[:, perm].copy(),
                               explore=instance.explore[:, perm].copy(),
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
