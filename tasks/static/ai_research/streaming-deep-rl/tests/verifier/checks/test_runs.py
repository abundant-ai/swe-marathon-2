"""Requirements: every game's run finishes within its budget, finite, with independent seeds."""

from __future__ import annotations

from verifier.contracts import CheckResult
from verifier.evidence import Evidence


def test_runs_complete(evidence: Evidence) -> CheckResult:
    """Check that every run reached its last step in time with finite states and valid actions."""
    problems = []
    for outcome in evidence.outcomes:
        name = outcome.plan.name
        if outcome.failure:
            problems.append(f"{name}: {outcome.failure}")
            continue
        if outcome.diverged:
            seed, step = next(iter(outcome.diverged.items()))
            problems.append(
                f"{name}: {len(outcome.diverged)} seed(s) had a non-finite state or an invalid "
                f"action, seed {seed} first at step {step}"
            )
        missing = [
            seed
            for seed, final in zip(outcome.plan.seeds, outcome.finals)
            if final is None
        ]
        if missing or len(outcome.finals) != len(outcome.plan.seeds):
            problems.append(
                f"{name}: no episode ended in the final part of the run for {len(missing)} seed(s)"
            )
    measurements = {"games": len(evidence.outcomes), "problems": len(problems)}
    if problems:
        return CheckResult(
            "runs_complete", "failed", "; ".join(problems[:5]), measurements
        )
    return CheckResult(
        "runs_complete", "passed", "every run reached its last step", measurements
    )


def test_seeds_independent(evidence: Evidence) -> CheckResult:
    """Check that the probe found no seed whose outputs depend on another seed's inputs."""
    problems = []
    probed = 0
    for outcome in evidence.outcomes:
        probed += int(outcome.probe.get("probed_steps", 0))
        failed = int(outcome.probe.get("failed_steps", 0))
        if failed:
            first = (outcome.probe.get("failures") or [{}])[0]
            problems.append(
                f"{outcome.plan.name}: {failed} probed step(s) failed, first at step "
                f"{first.get('step')} in {first.get('programs')}"
            )
    if problems:
        return CheckResult(
            "seeds_independent",
            "failed",
            "; ".join(problems[:5]),
            {"probed_steps": probed},
        )
    if not probed:
        return CheckResult("seeds_independent", "failed", "no step was probed")
    return CheckResult(
        "seeds_independent",
        "passed",
        "no probed step showed one seed reading another",
        {"probed_steps": probed},
    )
