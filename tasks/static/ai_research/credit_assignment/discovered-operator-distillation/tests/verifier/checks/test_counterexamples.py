"""Recompute every submitted counterexample exactly; the result feeds the theory agreement factor."""

from __future__ import annotations

from rulelab.exact import check_case, parse_case

from verifier.checks.test_contract import MAX_COUNTEREXAMPLES
from verifier.contracts import CandidateFailure, CheckResult, VerificationContext
from verifier.safety import region_stats
from verifier.sandbox import LearnedRule, RemoteRules


def test_counterexamples(context: VerificationContext) -> CheckResult:
    """Each entry must parse, lie outside the claim when it targets the safe operator, and reproduce."""
    entries = context.shared.get("counterexamples", [])
    claim = context.shared["claim"]
    rules = context.shared["rules"]
    records, users = [], context.sandbox_users
    remote = None
    try:
        for index, entry in enumerate(entries):
            record = {"index": index, "valid": False}
            records.append(record)
            if index >= MAX_COUNTEREXAMPLES:
                record["reason"] = "beyond the first 50 cases"
                continue
            try:
                case = parse_case(entry)
                record.update(rule=case.rule, kind=case.kind, mode=case.mode)
                if case.rule == "safe":
                    stats = region_stats(case.mdp, case.mode, case.pi, case.mu, case.base, case.epsilon or 0.0)
                    if claim.claimed_modulus(case.mode, stats) is not None:
                        record["reason"] = "the case lies inside the safe operator's claim"
                        continue
                if case.rule == "learned":
                    if remote is None or not remote.alive:
                        remote = RemoteRules(context, users[0] if users else None, 0)
                        if "error" in remote.load().learned:
                            raise CandidateFailure("make_learned_rule failed")
                    fn = LearnedRule(remote).targets
                else:
                    fn = rules[case.rule].targets
                result = check_case(case, fn)
                record.update(valid=result.holds, measure=result.measure, reason=result.detail)
            except (ValueError, KeyError, TypeError, CandidateFailure) as exc:
                record["reason"] = f"{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        if remote is not None:
            remote.close()
    valid = sum(r["valid"] for r in records)
    invalid = len(records) - valid
    context.shared["counterexample_summary"] = {"submitted": len(records), "valid": valid, "invalid": invalid,
                                                "records": records}
    status = "passed" if invalid == 0 else "failed"
    return CheckResult("counterexamples", status, f"{valid} of {len(records)} counterexamples reproduce",
                       {"valid": float(valid), "invalid": float(invalid)}, records)
