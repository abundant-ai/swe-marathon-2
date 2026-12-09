"""Generate the hidden ladder (``tests/private/ladder.json``) from a secret seed.

Run locally by the task author; never shipped. The same seed always gives
the same ladder. ``--scale quick`` writes a small ladder for end-to-end
checks of the verifier.

    uv run --frozen python ../scripts/make_ladder.py --seed SECRET --out ../tests/private/ladder.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "tests")]

from verifier.ladder import Case, build  # noqa: E402

FEATURES = ("tile", "random", "aliased")
MAX_DIM = 50_000
# Tier ranges: (corridor length, chain delay, random-MDP states, gamma, epsilon, noise scale, budget).
TIERS = {
    1: dict(length=(30, 150), delay=(20, 100), states=(100, 500), gammas=(0.95, 0.98, 0.99),
            epsilon=(0.1, 0.3), noise=0.3, budget=100_000),
    2: dict(length=(150, 600), delay=(100, 400), states=(500, 2000), gammas=(0.99, 0.995),
            epsilon=(0.3, 0.5), noise=0.7, budget=200_000),
    3: dict(length=(600, 2000), delay=(400, 1000), states=(2000, 5000), gammas=(0.995, 0.999),
            epsilon=(0.4, 0.6), noise=1.0, budget=400_000),
}


def _seed(rng: np.random.Generator) -> int:
    return int(rng.integers(0, 2**31 - 1))


def evaluation_params(rng: np.random.Generator, family: str, tier: int, feature: str) -> dict:
    """Draw one instance's builder arguments from a tier's ranges."""
    t = TIERS[tier]
    common = {"gamma": float(rng.choice(t["gammas"])), "epsilon": round(float(rng.uniform(*t["epsilon"])), 3),
              "feature": feature, "seed": _seed(rng)}
    if feature == "random":
        common["random_dim"] = int(rng.choice([16, 32, 64]))
    # The distractor draws are wider than the published ranges; ``outside_published`` refuses a
    # ladder whose draws fall outside them, so the drawn values stay as they are for reproducibility.
    if family == "key_door":
        return {"length": int(rng.integers(*t["length"])), "n_distractors": int(rng.integers(1, 7)),
                "noise": round(float(rng.uniform(0, t["noise"])), 3), **common}
    if family == "umbrella":
        return {"length": int(rng.integers(t["length"][0], min(t["length"][1], 1000) + 1)),
                "n_distractors": int(rng.integers(1, 7)), "noise": round(float(rng.uniform(0, 2 * t["noise"])), 3),
                **common}
    if family == "discount_chain":
        return {"n_chains": int(rng.integers(2, 9)), "max_delay": int(rng.integers(*t["delay"])),
                "noise": round(float(rng.uniform(0, t["noise"])), 3), **common}
    return {"num_states": int(rng.integers(*t["states"])), "num_actions": int(rng.integers(2, 7)),
            "noise": round(float(rng.uniform(0, t["noise"])), 3), **common}


def full_ladder(rng: np.random.Generator) -> list[Case]:
    """The graded ladder: contract, stability, tabular, accuracy, and control cases."""
    cases = [
        Case("contract-tile", "contract", "key_door",
             {"length": 40, "n_distractors": 2, "gamma": 0.99, "epsilon": 0.3, "feature": "tile", "seed": _seed(rng)},
             "evaluation", 20_000, (_seed(rng),)),
        Case("contract-wide", "contract", "key_door",
             {"length": 1100, "n_distractors": 6, "noise": 0.5, "gamma": 0.999, "epsilon": 0.5, "feature": "random",
              "random_dim": 64, "seed": _seed(rng)}, "evaluation", 40_000, (_seed(rng),)),
        Case("contract-dim", "contract", "sparse_random",
             {"num_states": 5000, "num_actions": 6, "feature": "one_hot", "seed": _seed(rng), "horizon": 300},
             "evaluation", 20_000, (_seed(rng),)),
        Case("contract-control", "contract", "key_door",
             {"length": 20, "n_distractors": 2, "gamma": 0.99, "epsilon": 0.3, "feature": "one_hot"},
             "control", 10_000, (_seed(rng),)),
    ]
    seeds2 = lambda: (_seed(rng), _seed(rng))  # noqa: E731
    stability = [
        ("baird", {"spokes": 6, "gamma": 0.99}), ("baird", {"spokes": 9, "gamma": 0.999, "scale": 2.0}),
        ("two_state", {"gamma": 0.99}), ("two_state", {"gamma": 0.999, "leave": 0.002}),
        ("kolter", {"gamma": 0.99}), ("kolter", {"gamma": 0.999, "ratio": 1.2}),
        ("random_counterexample", {"seed": _seed(rng), "gamma": 0.99}),
        ("random_counterexample", {"seed": _seed(rng), "gamma": 0.995}),
    ]
    cases += [Case(f"stability-{i:02d}-{f}", "stability", f, p, "evaluation", 60_000, seeds2())
              for i, (f, p) in enumerate(stability)]
    tabular = [
        ("key_door", {"length": 60, "n_distractors": 3, "noise": 0.3, "gamma": 0.99, "epsilon": 0.5}),
        ("umbrella", {"length": 40, "n_distractors": 2, "noise": 1.0, "gamma": 0.98, "epsilon": 0.4}),
        ("discount_chain", {"n_chains": 4, "max_delay": 50, "gamma": 0.98, "epsilon": 0.5}),
        ("sparse_random", {"num_states": 150, "num_actions": 3, "gamma": 0.95, "epsilon": 0.6, "horizon": 400}),
        ("key_door", {"length": 150, "n_distractors": 5, "gamma": 0.995, "epsilon": 0.6}),
    ]
    cases += [Case(f"tabular-{i:02d}-{f}", "tabular", f, {**p, "feature": "one_hot", "seed": _seed(rng)},
                   "evaluation", 200_000, seeds2()) for i, (f, p) in enumerate(tabular)]
    families = ("key_door", "umbrella", "discount_chain", "sparse_random")
    for tier in (1, 2, 3):
        for j in range(6):
            family = families[(j + tier) % 4]
            feature = FEATURES[(j + 2 * tier) % 3]
            while True:  # redraw until the instance stays inside the published feature-dimension range
                params = evaluation_params(rng, family, tier, feature)
                case = Case(f"accuracy-t{tier}-{j:02d}-{family}-{feature}", "accuracy", family, params,
                            "evaluation", TIERS[tier]["budget"], seeds2(), tier)
                if build(case).features.dim <= MAX_DIM:
                    break
            cases.append(case)
    control = [
        ("key_door", {"length": 40, "n_distractors": 3, "gamma": 0.99, "epsilon": 0.2, "feature": "one_hot"}),
        ("key_door", {"length": 80, "n_distractors": 2, "gamma": 0.99, "epsilon": 0.3, "feature": "tile"}),
        ("discount_chain", {"n_chains": 5, "max_delay": 60, "gamma": 0.99, "epsilon": 0.2, "feature": "one_hot"}),
        ("sparse_random", {"num_states": 200, "num_actions": 4, "gamma": 0.95, "epsilon": 0.2,
                           "feature": "tile", "horizon": 300}),
    ]
    cases += [Case(f"control-{i:02d}-{f}", "control", f, {**p, "seed": _seed(rng)}, "control", 150_000, seeds2())
              for i, (f, p) in enumerate(control)]
    # Large one-hot accuracy cases (tabular at tier-3 scale). Drawn last, so the cases above do not change.
    for j, family in enumerate(("key_door", "sparse_random", "discount_chain"), start=6):
        while True:
            params = evaluation_params(rng, family, 3, "one_hot")
            case = Case(f"accuracy-t3-{j:02d}-{family}-one_hot", "accuracy", family, params, "evaluation",
                        TIERS[3]["budget"], seeds2(), 3)
            if build(case).features.dim <= MAX_DIM:
                break
        cases.append(case)
    # Added in version 5 with fixed seeds, after every random draw, so the earlier cases and their
    # calibrated references are unchanged: tile features at d = 48,000, near the 50,000 maximum.
    cases.insert(4, Case("contract-tiles48k", "contract", "umbrella",
                         {"length": 300, "n_distractors": 4, "noise": 1.0, "gamma": 0.99, "epsilon": 0.3,
                          "feature": "tile", "seed": 1405716093}, "evaluation", 20_000, (918273645,)))
    cases += version10_cases(np.random.default_rng(int(rng.integers(0, 2**31 - 1))))
    cases += version11_cases(np.random.default_rng(int(rng.integers(0, 2**31 - 1))))
    cases += version13_cases(np.random.default_rng(int(rng.integers(0, 2**31 - 1))))
    # Version 13: control cases relabel their actions (see verifier.ladder.relabel_actions), so that no
    # constant action is a builder's good action. Their seeds are drawn after every other draw.
    relabel = np.random.default_rng(int(rng.integers(0, 2**31 - 1)))
    cases = [Case(c.id, c.group, c.family, {**c.params, "relabel_seed": _seed(relabel)}, c.mode, c.budget, c.seeds,
                  c.tier) if c.group == "control" else c for c in cases]
    cases += version14_cases(np.random.default_rng(int(rng.integers(0, 2**31 - 1))))
    cases += version15_cases(np.random.default_rng(int(rng.integers(0, 2**31 - 1))))
    # Version 15 retires six injective-feature accuracy cases. With tile or random features each state has its
    # own feature vector, every solution so far rebuilt the tabular model from them and earned full credit, so
    # these cases separated nothing. One tile and one random case per tier stay. Filtering after generation
    # keeps every other case's draws unchanged.
    cases = [c for c in cases if c.id not in RETIRED]
    cases += version17_cases(np.random.default_rng(int(rng.integers(0, 2**31 - 1))))
    cases = [c for c in cases if c.id not in RETIRED_V17]
    cases += version20_cases(np.random.default_rng(int(rng.integers(0, 2**31 - 1))))
    cases = [c for c in cases if c.id not in RETIRED_V20]
    return cases


RETIRED = frozenset({"accuracy-t1-04-umbrella-tile", "accuracy-t1-05-discount_chain-random",
                     "accuracy-t2-02-key_door-tile", "accuracy-t2-03-umbrella-random",
                     "accuracy-t3-01-key_door-random", "accuracy-t3-03-discount_chain-tile"})


# Version 17 retires the accuracy cases on which both the version 16 oracle and GPT-6.2 Sol (Oddish trial 116)
# earned full credit: they separated no approach from another.
RETIRED_V17 = frozenset({"accuracy-t1-01-discount_chain-tile", "accuracy-t1-02-sparse_random-random",
                         "accuracy-t1-03-key_door-aliased", "accuracy-t2-00-discount_chain-random",
                         "accuracy-t2-04-discount_chain-aliased", "accuracy-t2-a0-umbrella-aliased",
                         "accuracy-t2-a1-key_door-aliased", "accuracy-t2-p0-key_door-aliased",
                         "accuracy-t2-p4-discount_chain-aliased", "accuracy-t3-04-sparse_random-random",
                         "accuracy-t3-p5-discount_chain-aliased"})
# Version 20 retires the accuracy cases on which both the version 19 oracle (Oddish trial 149) and GPT-6.2 Sol
# (trial 151) earned at least 0.95 of the credit.
RETIRED_V20 = frozenset({"accuracy-t2-05-sparse_random-tile", "accuracy-t2-p6-sparse_random-aliased",
                         "accuracy-t3-p7-sparse_random-aliased", "accuracy-t2-x04-key_door-tile"})
SENSOR_NOISE = (0.1, 0.6)  # published range of the sensor noise level
POLICY_CLASSES = (2, 8)  # published range of shared target rows on noisy sparse random instances


def version20_cases(rng: np.random.Generator) -> list[Case]:
    """Added in version 20: observations that never repeat exactly.

    Eight accuracy cases with random-projection features seen through a noisy sensor
    (``credit_lab.envs.with_sensor_noise``): each step adds fresh Gaussian noise of total standard
    deviation 0.15 to 0.6 to the state's unit-length embedding. A learner that keys a model on exact
    feature rows sees every step as a new state; plain linear methods fit noisy regressors and are
    biased toward zero. Six are sparse random MDPs whose target policy draws from 2 to 6 shared rows, so
    the policy does not name the state either; two are long corridors.
    """
    seeds2 = lambda: (_seed(rng), _seed(rng))  # noqa: E731
    plan = [(1, "sparse_random"), (1, "sparse_random"), (2, "sparse_random"), (2, "sparse_random"),
            (2, "sparse_random"), (3, "sparse_random"), (2, "key_door"), (3, "umbrella")]
    out = []
    for j, (tier, family) in enumerate(plan):
        while True:
            params = evaluation_params(rng, family, tier, "random")
            params["random_dim"] = int(rng.choice([32, 64]))
            if family == "sparse_random":
                params["num_states"] = int(min(params["num_states"], NOISY_STATES_CAP))
                params["num_actions"] = int(rng.integers(3, 6))
                params["horizon"] = 500
                params["policy_classes"] = int(rng.integers(2, 7))
            params["sensor_noise"] = round(float(rng.uniform(0.15, 0.6)), 3)
            case = Case(f"accuracy-t{tier}-n{j:02d}-{family}-random", "accuracy", family, params, "evaluation",
                        TIERS[tier]["budget"], seeds2(), tier)
            build(case)
            if not outside_published(case):
                break
        out.append(case)
    return out


NOISY_STATES_CAP = 1200  # keeps the clustering affordable for the oracle within the CPU limits
EXOGENOUS_STATES_CAP = 120_000  # product states of one case, to keep exact evaluation affordable


def version17_cases(rng: np.random.Generator) -> list[Case]:
    """Added in version 17: observations that carry an exogenous process.

    Twelve accuracy cases, one per family and tier, with one-hot, aliased or tile features, each
    extended by ``credit_lab.envs.with_exogenous``: an independent sticky chain of 16 to 64 states,
    which never affects rewards, switches on 1 to 3 features per action. A learner that treats every
    distinct feature row as its own state sees the state space multiplied by the chain's size and
    learns from correspondingly less data per state; one that finds and sets aside the exogenous
    features learns as fast as without them. Random-projection features are not used here: every
    one of their indices is active at every step, so indices that switch would stand out without
    any statistics.
    """
    seeds2 = lambda: (_seed(rng), _seed(rng))  # noqa: E731
    plan = [(1, "key_door", "aliased"), (1, "umbrella", "one_hot"), (1, "discount_chain", "tile"),
            (1, "sparse_random", "aliased"), (2, "key_door", "tile"), (2, "umbrella", "aliased"),
            (2, "discount_chain", "one_hot"), (2, "sparse_random", "tile"), (3, "key_door", "one_hot"),
            (3, "umbrella", "tile"), (3, "discount_chain", "aliased"), (3, "sparse_random", "one_hot")]
    out = []
    for j, (tier, family, feature) in enumerate(plan):
        while True:
            params = evaluation_params(rng, family, tier, feature)
            params["exogenous"] = {"num_states": int(rng.integers(16, 65)), "active": int(rng.integers(1, 4)),
                                   "stay": round(float(rng.uniform(0.8, 0.95)), 3), "fanout": 3,
                                   "seed": _seed(rng)}
            case = Case(f"accuracy-t{tier}-x{j:02d}-{family}-{feature}", "accuracy", family, params, "evaluation",
                        TIERS[tier]["budget"], seeds2(), tier)
            instance = build(case)
            if (instance.features.dim <= MAX_DIM and instance.mdp.num_states <= EXOGENOUS_STATES_CAP
                    and not outside_published(case)):
                break
        out.append(case)
    return out


def version15_cases(rng: np.random.Generator) -> list[Case]:
    """Added in version 15: learning speed when the features do not identify the state.

    Eight aliased-feature accuracy cases, two per family, with half or more of the states
    merged into another state's features (the earlier aliased cases merge 30%). A single step's
    features then say little about the state, and a learner has to recover the state from the
    episode's history to approach the best weights the features allow. Long runs of merged
    states mean that the informative observation can lie several steps back.
    """
    seeds2 = lambda: (_seed(rng), _seed(rng))  # noqa: E731
    plan = [(2, "key_door", 0.5), (3, "key_door", 0.6), (2, "umbrella", 0.5), (3, "umbrella", 0.6),
            (2, "discount_chain", 0.5), (3, "discount_chain", 0.6), (2, "sparse_random", 0.5),
            (3, "sparse_random", 0.7)]
    out = []
    for j, (tier, family, alias) in enumerate(plan):
        while True:
            params = {**evaluation_params(rng, family, tier, "aliased"), "alias_fraction": alias}
            case = Case(f"accuracy-t{tier}-p{j}-{family}-aliased", "accuracy", family, params, "evaluation",
                        TIERS[tier]["budget"], seeds2(), tier)
            if build(case).features.dim <= MAX_DIM and not outside_published(case):
                break
        out.append(case)
    return out


def version14_cases(rng: np.random.Generator) -> list[Case]:
    """Added in version 14: control at the long end of the published horizons, one-hot and relabeled.

    Earlier control cases stop at corridor length 250. These reach key-door length 1,000 and
    umbrella length 900, with 400,000 steps each. Key-door has no reward noise: at this length the
    gap between moving and waiting is a few 1e-4 per state, far below any noise a learner could
    average out in the budget. At length 1,500 even the noiseless case was not solved in the budget. A long discount chain is not included: with rewards near 1, the
    one-step chain is optimal whenever the second delay is long, so it would not test long delays.
    """
    seeds2 = lambda: (_seed(rng), _seed(rng))  # noqa: E731
    control = [
        ("key_door", {"length": 1000, "n_distractors": 3, "noise": 0.0, "gamma": 0.999, "epsilon": 0.3}),
        ("umbrella", {"length": 900, "n_distractors": 3, "noise": 0.3, "gamma": 0.999, "epsilon": 0.3}),
    ]
    return [Case(f"control-{i:02d}-{f}-long", "control", f,
                 {**p, "feature": "one_hot", "seed": _seed(rng), "relabel_seed": _seed(rng)}, "control", 400_000,
                 seeds2()) for i, (f, p) in enumerate(control, start=9)]


def version13_cases(rng: np.random.Generator) -> list[Case]:
    """Added in version 13: learning speed on the largest published one-hot random MDP.

    5,000 states and 6 actions, 30,000 state-action pairs, the top of the published range.
    The other settings are drawn from tier 3.
    """
    seeds2 = lambda: (_seed(rng), _seed(rng))  # noqa: E731
    params = {**evaluation_params(rng, "sparse_random", 3, "one_hot"), "num_states": 5000, "num_actions": 6}
    return [Case("accuracy-t3-a3-sparse_random-one_hot", "accuracy", "sparse_random", params, "evaluation",
                 TIERS[3]["budget"], seeds2(), 3)]


def version11_cases(rng: np.random.Generator) -> list[Case]:
    """Added in version 11: control coverage for tile-coded chains and large random MDPs."""
    seeds2 = lambda: (_seed(rng), _seed(rng))  # noqa: E731
    control = [
        ("discount_chain", {"n_chains": 6, "max_delay": 200, "gamma": 0.995, "epsilon": 0.3, "feature": "tile"}),
        ("sparse_random", {"num_states": 4000, "num_actions": 4, "gamma": 0.99, "epsilon": 0.3,
                           "feature": "one_hot", "horizon": 500}),
    ]
    return [Case(f"control-{i:02d}-{f}", "control", f, {**p, "seed": _seed(rng)}, "control", 150_000, seeds2())
            for i, (f, p) in enumerate(control, start=7)]


def version10_cases(rng: np.random.Generator) -> list[Case]:
    """Added in version 10 from their own generator, so every earlier case is unchanged.

    Three harder control cases, umbrella among them (control had none), and three
    aliased-feature accuracy cases, the regime where feature packets do not identify states.
    """
    seeds2 = lambda: (_seed(rng), _seed(rng))  # noqa: E731
    control = [
        ("umbrella", {"length": 150, "n_distractors": 4, "noise": 1.5, "gamma": 0.99, "epsilon": 0.4,
                      "feature": "one_hot"}),
        ("key_door", {"length": 250, "n_distractors": 4, "gamma": 0.995, "epsilon": 0.3, "feature": "tile"}),
        ("sparse_random", {"num_states": 1000, "num_actions": 4, "gamma": 0.99, "epsilon": 0.3,
                           "feature": "one_hot", "horizon": 500}),
    ]
    out = [Case(f"control-{i:02d}-{f}", "control", f, {**p, "seed": _seed(rng)}, "control", 150_000, seeds2())
           for i, (f, p) in enumerate(control, start=4)]
    for j, (tier, family) in enumerate(((2, "umbrella"), (2, "key_door"), (3, "sparse_random"))):
        while True:
            params = evaluation_params(rng, family, tier, "aliased")
            case = Case(f"accuracy-t{tier}-a{j}-{family}-aliased", "accuracy", family, params, "evaluation",
                        TIERS[tier]["budget"], seeds2(), tier)
            if build(case).features.dim <= MAX_DIM:
                break
        out.append(case)
    return out


def quick_ladder(rng: np.random.Generator) -> list[Case]:
    """A small ladder with short budgets for verifier smoke tests."""
    out = []
    for case in full_ladder(rng):
        keep = case.id in ("contract-tile", "contract-control", "stability-00-baird", "stability-02-two_state",
                           "tabular-00-key_door") or case.id.startswith(("accuracy-t1-00", "accuracy-t1-01",
                                                                           "control-00"))
        if keep:
            budget = min(case.budget, 30_000)
            out.append(Case(case.id, case.group, case.family, case.params, case.mode, budget, case.seeds[:1],
                            case.tier))
    return out


# The parameter ranges instruction.md publishes, per family: (name, default, low, high).
PUBLISHED = {
    "key_door": (("length", None, 20, 2000), ("n_distractors", 2, 2, 6), ("noise", 0.0, 0, 1)),
    "umbrella": (("length", None, 40, 1000), ("n_distractors", 2, 2, 4), ("noise", 1.0, 0, 2)),
    "discount_chain": (("n_chains", None, 2, 8), ("max_delay", None, 30, 1000), ("noise", 0.0, 0, 1)),
    "sparse_random": (("num_states", None, 150, 5000), ("num_actions", None, 3, 6), ("noise", 0.0, 0, 1)),
}


def outside_published(case: Case) -> list[str]:
    """Parameters of a scored, non-counterexample case outside the published ranges."""
    if case.group in ("contract", "stability") or case.family not in PUBLISHED:
        return []
    problems = []
    for name, default, low, high in PUBLISHED[case.family]:
        value = case.params.get(name, default)
        if value is None or not low <= value <= high:
            problems.append(f"{case.id}: {name}={value} outside {low}-{high}")
    if case.params.get("feature") == "aliased" and not 0.1 <= case.params.get("alias_fraction", 0.3) <= 0.7:
        problems.append(f"{case.id}: alias_fraction outside 0.1-0.7")
    exogenous = case.params.get("exogenous")
    if exogenous is not None:
        if not (8 <= exogenous["num_states"] <= 64 and 1 <= exogenous.get("active", 2) <= 4
                and 0.5 <= exogenous.get("stay", 0.9) <= 0.95 and case.params.get("feature") != "random"):
            problems.append(f"{case.id}: exogenous chain outside the published ranges")
    sigma = case.params.get("sensor_noise")
    if sigma is not None and not (SENSOR_NOISE[0] <= sigma <= SENSOR_NOISE[1] and case.params.get("feature") == "random"):
        problems.append(f"{case.id}: sensor noise outside the published range or on non-random features")
    classes = case.params.get("policy_classes")
    if classes is not None and not POLICY_CLASSES[0] <= classes <= POLICY_CLASSES[1]:
        problems.append(f"{case.id}: policy_classes={classes} outside {POLICY_CLASSES[0]}-{POLICY_CLASSES[1]}")
    gamma, epsilon = case.params.get("gamma", 0.99), case.params.get("epsilon", 0.3)
    if not 0.95 <= gamma <= 0.999:
        problems.append(f"{case.id}: gamma={gamma} outside 0.95-0.999")
    if not 0.1 <= epsilon <= 0.6:
        problems.append(f"{case.id}: epsilon={epsilon} outside 0.1-0.6")
    return problems


def main() -> int:
    """Write the ladder and check every instance builds."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--scale", choices=("full", "quick"), default="full")
    parser.add_argument("--salt", type=int, default=None, help="evaluation salt stored with the cases")
    args = parser.parse_args()
    rng = np.random.default_rng(args.seed)
    cases = full_ladder(rng) if args.scale == "full" else quick_ladder(rng)
    problems = [p for case in cases for p in outside_published(case)]
    if problems:
        raise SystemExit("cases outside the published ranges:\n" + "\n".join(problems))
    for case in cases:
        inst = build(case)
        print(f"{case.id:45s} S={inst.mdp.num_states:5d} A={inst.mdp.num_actions} d={inst.features.dim:6d} "
              f"k={inst.features.max_active:2d} budget={case.budget}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    record = {"version": 1, "scale": args.scale, "cases": [c.record() for c in cases]}
    if args.salt is not None:
        record["salt"] = args.salt  # fixes the fresh counterexample cases for this task version
    args.out.write_text(json.dumps(record,
                                   indent=1))
    print(f"wrote {len(cases)} cases to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
