"""Contract gate: the package loads, the three rules honor the target-rule contract, the files parse."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from rulelab import envs, sampling
from rulelab.learner import RuleOutputError, check_outputs
from rulelab.mdp import Instance
from rulelab.symbolic import ExpressionError, Rule
from rulelab.types import FIELDS, StepInputs

from verifier.contracts import CandidateFailure, CheckResult, VerificationContext
from verifier.safety import parse_claim
from verifier.sandbox import RemoteRules

MAX_COUNTEREXAMPLES = 50
OUTPUT_TOLERANCE = 1e-9


def package_size(root: Path) -> int:
    """Total bytes of regular files under ``root``, not following symbolic links."""
    return sum(p.lstat().st_size for p in root.rglob("*") if p.is_file() and not p.is_symlink())


def probe_inputs(rng: np.random.Generator) -> StepInputs:
    """A realistic batch of 8 episodes of varied length from two families, with random Q tables."""
    parts = []
    for inst in (envs.key_door(length=25, n_distractors=2, noise=0.5, gamma=0.97, epsilon=0.4, seed=11),
                 envs.sparse_random(num_states=30, num_actions=3, gamma=0.95, epsilon=0.3, seed=12, horizon=60)):
        Q = rng.normal(size=(inst.mdp.num_states, inst.mdp.num_actions))
        batch = sampling.sample_episodes(inst.mdp, inst.behavior(), 4, rng)
        parts.append(sampling.step_inputs(batch, Q, inst.target, inst.behavior()))
    return concat(parts)


def concat(parts: list[StepInputs]) -> StepInputs:
    """Stack batches along episodes, padding to the longest."""
    T = max(p.shape[1] for p in parts)
    arrays = {}
    for name in parts[0].to_arrays():
        cols = []
        for p in parts:
            a = p.to_arrays()[name]
            if a.ndim == 2:
                fill = np.zeros((a.shape[0], T - a.shape[1]), dtype=a.dtype)
                a = np.concatenate([a, fill], axis=1)
            cols.append(a)
        arrays[name] = np.concatenate(cols, axis=0)
    return StepInputs.from_arrays(arrays)


def benchmark_inputs(rng: np.random.Generator) -> StepInputs:
    """16 episodes of exactly 1,000 steps drawn from a long noisy corridor."""
    inst: Instance = envs.key_door(length=1001, n_distractors=4, noise=1.0, gamma=0.999, epsilon=0.5, seed=13)
    Q = rng.normal(scale=0.3, size=(inst.mdp.num_states, inst.mdp.num_actions))
    batch = sampling.sample_episodes(inst.mdp, inst.behavior(), 16, rng)
    steps = sampling.step_inputs(batch, Q, inst.target, inst.behavior())
    return StepInputs.from_arrays({k: (v[:, :1000] if v.ndim == 2 else v) for k, v in steps.to_arrays().items()})


def perturb_prefix(steps: StepInputs, row: int, cut: int, rng: np.random.Generator) -> StepInputs:
    """Replace the step inputs of episode ``row`` before step ``cut`` with values from other real steps."""
    arrays = {k: v.copy() for k, v in steps.to_arrays().items()}
    real = np.argwhere(steps.mask)
    for name in FIELDS:
        if name == "g":
            continue
        donors = real[rng.integers(0, len(real), size=cut)]
        arrays[name][row, :cut] = steps.field(name)[donors[:, 0], donors[:, 1]]
    return StepInputs.from_arrays(arrays)


def perturb_padding(steps: StepInputs, rng: np.random.Generator) -> StepInputs:
    """Fill every padded position with random values."""
    arrays = {k: v.copy() for k, v in steps.to_arrays().items()}
    pad = ~steps.mask
    for name in FIELDS:
        arrays[name][pad] = rng.uniform(0.01, 1.0, size=int(pad.sum()))
    return StepInputs.from_arrays(arrays)


def swap_others(steps: StepInputs, keep: int, donor: StepInputs) -> StepInputs:
    """Keep episode ``keep`` and replace every other episode by episodes of ``donor`` (same shape)."""
    arrays = {k: v.copy() for k, v in donor.to_arrays().items()}
    for name, value in steps.to_arrays().items():
        arrays[name][keep] = value[keep]
    return StepInputs.from_arrays(arrays)


def same(a: np.ndarray, b: np.ndarray) -> bool:
    """Equal within a tight tolerance."""
    return bool(np.allclose(a, b, rtol=OUTPUT_TOLERANCE, atol=OUTPUT_TOLERANCE))


def learned_problems(remote: RemoteRules, fresh: RemoteRules, rng: np.random.Generator,
                     context: VerificationContext) -> tuple[list[str], dict]:
    """Run the learned rule's contract probes; return the problems found and measurements."""
    problems, info = [], {}
    steps = probe_inputs(rng)
    G, w = check_outputs(*remote.targets(steps), steps)
    if remote.last_uses_operator:
        problems.append("the learned rule evaluates one of the submitted closed-form operators")
    G2, w2 = check_outputs(*remote.targets(steps), steps)
    if not (np.array_equal(G, G2) and np.array_equal(w, w2)):
        problems.append("repeated calls on the same inputs return different outputs")
    lengths = steps.lengths
    for row in range(steps.shape[0]):
        if lengths[row] < 4:
            continue
        cut = int(rng.integers(1, lengths[row] - 1))
        Gp, wp = check_outputs(*remote.targets(perturb_prefix(steps, row, cut, rng)), steps)
        if not (same(Gp[row, cut:], G[row, cut:]) and same(wp[row, cut:], w[row, cut:])):
            problems.append(f"outputs at step t depend on steps before t (episode {row}, step {cut})")
            break
    Gq, wq = check_outputs(*remote.targets(perturb_padding(steps, rng)), steps)
    if not (same(Gq[steps.mask], G[steps.mask]) and same(wq[steps.mask], w[steps.mask])):
        problems.append("outputs on real steps depend on padded positions")
    donor = probe_inputs(rng)
    if donor.shape == steps.shape:
        keep = int(np.argmax(lengths))
        mixed = swap_others(steps, keep, donor)
        Gm, wm = check_outputs(*remote.targets(mixed), mixed)
        if not (same(Gm[keep], G[keep]) and same(wm[keep], w[keep])):
            problems.append("outputs of one episode depend on the other episodes of the batch")
    Gs, ws = check_outputs(*remote.targets(steps.take(slice(0, 3))), steps.take(slice(0, 3)))
    if not (same(Gs, G[:3]) and same(ws, w[:3])):
        problems.append("outputs depend on the batch size")
    Gf, wf = check_outputs(*fresh.targets(steps), steps)
    if not (same(Gf, G) and same(wf, w)):
        problems.append("a fresh process returns different outputs for the same inputs")
    bench = benchmark_inputs(rng)
    times, walls = [], []
    for _ in range(3):
        check_outputs(*remote.targets(bench, seconds=max(60.0, context.limits.min_call_seconds)), bench)
        times.append(remote.last_cpu_seconds)
        walls.append(remote.last_wall_seconds)
    info["benchmark_cpu_seconds"] = float(np.median(times))
    info["benchmark_wall_seconds"] = float(np.median(walls))
    limit = context.limits.rule_seconds * context.limits.benchmark_slack
    if info["benchmark_cpu_seconds"] >= limit:
        problems.append(f"16 episodes of 1,000 steps took {info['benchmark_cpu_seconds']:.2f} s of CPU time "
                        f"(limit {context.limits.rule_seconds:.1f} s)")
    wall_limit = context.limits.rule_seconds * context.limits.slack
    if info["benchmark_wall_seconds"] >= wall_limit:
        problems.append(f"16 episodes of 1,000 steps took {info['benchmark_wall_seconds']:.2f} s of wall-clock "
                        f"time (limit {context.limits.rule_seconds:.1f} s; {wall_limit:.1f} s with slack)")
    info["peak_rss_bytes"] = remote.peak_rss
    return problems, info


def operator_problems(name: str, rule: Rule, rng: np.random.Generator) -> list[str]:
    """Check a closed-form operator's outputs on realistic probe batches."""
    try:
        for _ in range(3):
            steps = probe_inputs(rng)
            check_outputs(*rule.targets(steps), steps)
    except RuleOutputError as exc:
        return [f"{name} operator: {exc}"]
    return []


def test_contract(context: VerificationContext) -> CheckResult:
    """Load the package in the sandbox and check every contract row of the brief."""
    rng = np.random.default_rng(context.salt)
    package = context.app / "rule_discovery"
    problems: list[str] = []
    details: dict = {}
    if not package.is_dir() or package.is_symlink():
        return CheckResult("contract", "failed", "rule_discovery/ is missing", {"score": 0.0})
    size = package_size(package)
    details["package_bytes"] = size
    if size >= context.limits.package_bytes:
        problems.append(f"rule_discovery is {size / 2**20:.0f} MB, above the 200 MB limit")
    users = context.sandbox_users
    try:
        with RemoteRules(context, users[0] if users else None, 0) as remote, \
                RemoteRules(context, users[1 % len(users)] if users else None, 0) as fresh:
            loaded = remote.load()
            fresh.load()
            rules = {}
            for name, reply in (("faithful", loaded.faithful), ("safe", loaded.safe)):
                if "error" in reply:
                    problems.append(f"{name}_operator() failed: {reply['error'][-400:]}")
                    continue
                try:
                    rules[name] = Rule.from_dict(reply["rule"])
                except ExpressionError as exc:
                    problems.append(f"{name} operator is not a valid closed-form rule: {exc}")
            for name, rule in rules.items():
                problems += operator_problems(name, rule, rng)
                details[f"{name}_rule"] = rule.to_dict()
                details[f"{name}_nodes"] = rule.num_nodes()
            if "error" in loaded.learned:
                problems.append(f"make_learned_rule() failed: {loaded.learned['error'][-400:]}")
            else:
                found, info = learned_problems(remote, fresh, rng, context)
                problems += found
                details.update(info)
    except (CandidateFailure, RuleOutputError) as exc:
        problems.append(f"learned rule: {exc}")
        rules = locals().get("rules", {})
    context.shared["rules"] = rules
    context.shared["claim"], details["claim_error"] = read_claim(context.app)
    context.shared["counterexamples"], details["counterexample_error"] = read_counterexamples(context.app)
    if problems:
        return CheckResult("contract", "failed", "; ".join(problems)[:2000], {"score": 0.0}, details)
    return CheckResult("contract", "passed", "the package loads and the three rules meet the contract",
                       {"score": 1.0, "benchmark_cpu_seconds": details.get("benchmark_cpu_seconds", 0.0)}, details)


def read_claim(app: Path):
    """Parse ``safety/claim.json``; a missing or invalid file yields an empty claim and the reason."""
    path = app / "rule_discovery" / "safety" / "claim.json"
    try:
        if path.is_symlink() or path.stat().st_size > 1_000_000:
            raise ValueError("claim.json must be a regular file under 1 MB")
        claim = parse_claim(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        claim = parse_claim(None)
        return claim, f"claim.json unreadable: {exc}"[:300]
    return claim, claim.error


def read_counterexamples(app: Path) -> tuple[list, str | None]:
    """Read ``safety/counterexamples.json``; entries beyond 50 are kept so they count as invalid."""
    path = app / "rule_discovery" / "safety" / "counterexamples.json"
    if not path.exists():
        return [], "counterexamples.json is missing"
    try:
        if path.is_symlink() or path.stat().st_size > 20_000_000:
            raise ValueError("counterexamples.json must be a regular file under 20 MB")
        data = json.loads(path.read_text(encoding="utf-8"))
        cases = data.get("cases") if isinstance(data, dict) else data
        if not isinstance(cases, list):
            raise ValueError("expected a list of cases (or an object with a cases list)")
        return cases, None if len(cases) <= MAX_COUNTEREXAMPLES else "more than 50 cases"
    except (OSError, ValueError) as exc:
        return [], f"counterexamples.json unreadable: {exc}"[:300]
