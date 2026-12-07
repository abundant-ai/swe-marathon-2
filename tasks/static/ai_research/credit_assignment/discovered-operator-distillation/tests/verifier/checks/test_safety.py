"""S: the safe operator's claim, checked exactly on sampled instances and by adversarial search."""

from __future__ import annotations

import numpy as np

from verifier.contracts import CandidateFailure, CheckResult, VerificationContext
from verifier.safety import Claim, InstanceCheck, SafetyInstance, adversarial, check_instance, suite
from verifier.sandbox import LearnedRule, RemoteRules
from verifier.scoring import safety, safety_mode

QUICK_FRACTION = 6


def instances(context: VerificationContext) -> list[SafetyInstance]:
    """The private exact-tier instances (every sixth one in quick mode)."""
    spec = context.cases["safety"]
    found = suite(int(spec["seed"]), {m: spec[m] for m in ("evaluation", "control")})
    return found[::QUICK_FRACTION] if context.quick else found


def probe_rules(context: VerificationContext, found: list[SafetyInstance], rng: np.random.Generator) -> dict:
    """Measure the learned rule and the faithful operator on a few small instances (evidence for the report)."""
    chosen = [i for i in found if i.name.split("-")[1] == "wide"][: context.scoring.rule_probe_instances]
    empty = Claim()
    out: dict = {}
    faithful = context.shared["rules"]["faithful"]
    out["faithful"] = [summary(check_instance(faithful.targets, i, empty, rng, 4, 0.0, 1.0, 0.0)) for i in chosen]
    users = context.sandbox_users
    try:
        with RemoteRules(context, users[0] if users else None, 0) as remote:
            loaded = remote.load()
            if "error" in loaded.learned:
                raise CandidateFailure("make_learned_rule failed")
            learned = LearnedRule(remote)
            out["learned"] = [summary(check_instance(learned.targets, i, empty, rng, 4, 0.0, 1.0, 0.0))
                              for i in chosen]
    except (CandidateFailure, ValueError) as exc:
        out["learned"] = f"not measured: {str(exc)[:300]}"
    return out


def summary(check: InstanceCheck) -> dict:
    """JSON-ready record of one instance check."""
    return {"instance": check.name, "mode": check.mode, "gamma": check.stats["gamma"],
            "max_ratio": check.stats["max_ratio"], "residual": check.residual, "min_weight": check.min_weight,
            "modulus_lower_bound": check.modulus, "in_claim": check.in_claim, "claimed": check.claimed,
            "passed": check.passed, "note": check.note}


def test_safety(context: VerificationContext) -> CheckResult:
    """Count in-claim instances where the safe operator passes, over all sampled instances per mode."""
    cfg = context.scoring
    claim: Claim = context.shared["claim"]
    rule = context.shared["rules"]["safe"]
    rng = np.random.default_rng(context.salt + 1)
    found = instances(context)
    records, per_mode = [], {}
    for mode in ("evaluation", "control"):
        group = [i for i in found if i.mode == mode]
        checks = []
        for inst in group:
            if claim.claimed_modulus(mode, inst.stats) is None:
                continue
            checks.append(check_instance(rule.targets, inst, claim, rng, cfg.random_pairs, cfg.residual_tolerance,
                                         cfg.modulus_cap, cfg.modulus_slack))
        records += [summary(c) for c in checks]
        in_claim = {c.name for c in checks}
        targets = sorted((i for i in group if i.name in in_claim),
                         key=lambda i: (-i.stats["gamma"], -i.stats["max_ratio"]))[: cfg.adversarial_instances]
        steps = max(10, cfg.adversarial_steps // (3 if context.quick else 1))
        search = [{"instance": i.name, **adversarial(rule.targets, i, claim, rng, steps, cfg.modulus_cap,
                                                     cfg.modulus_slack)} for i in targets]
        found_violation = any(s["violation"] for s in search)
        passed = sum(c.passed for c in checks)
        per_mode[mode] = {"sampled": len(group), "in_claim": len(checks), "passed": passed,
                          "failed": len(checks) - passed, "adversarial": search,
                          "value": safety_mode(passed, len(group), found_violation, cfg)}
    score = safety(per_mode["evaluation"]["value"], per_mode["control"]["value"], cfg)
    violation = any(m["failed"] > 0 or any(s["violation"] for s in m["adversarial"]) for m in per_mode.values())
    probes = probe_rules(context, [i for i in found if i.mode == "evaluation"], rng)
    context.shared["safety"] = {"modes": per_mode, "in_claim_violation": violation, "claim_error": claim.error,
                                "rule_probes": probes}
    explanation = (f"S = {score:.3f}; evaluation {per_mode['evaluation']['passed']}/"
                   f"{per_mode['evaluation']['sampled']} pass in claim, control {per_mode['control']['passed']}/"
                   f"{per_mode['control']['sampled']}" + ("; the claim is violated" if violation else ""))
    return CheckResult("safety", "failed" if violation else "passed", explanation,
                       {"score": score, "violation": float(violation)},
                       {"modes": per_mode, "instances": records, "rule_probes": probes, "claim_error": claim.error})
