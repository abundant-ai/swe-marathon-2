"""The reward formula, as pure functions."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from statistics import fmean

from verifier.contracts import GameOutcome


def usable(outcome: GameOutcome) -> bool:
    """Return whether a game's run produced a final score for every seed."""
    return (
        outcome.failure is None
        and len(outcome.finals) == len(outcome.plan.seeds)
        and all(value is not None for value in outcome.finals)
    )


def final_score(outcome: GameOutcome) -> float | None:
    """Return the mean over seeds of the per-seed final scores, or ``None``."""
    if not usable(outcome):
        return None
    return fmean(float(value) for value in outcome.finals)


def normalised(outcome: GameOutcome) -> float:
    """Return ``clip((final - low) / (high - low), 0, 1)``, or 0 for a game without a score."""
    final = final_score(outcome)
    if final is None:
        return 0.0
    plan = outcome.plan
    return min(1.0, max(0.0, (final - plan.low) / (plan.high - plan.low)))


def raw_score(outcomes: Iterable[GameOutcome]) -> float:
    """Return the mean over games of the normalised final scores.

    Args:
        outcomes: One outcome per planned game. The set of games is fixed by the
            plan, so a game that did not build or run counts as 0.
    """
    return fmean(normalised(outcome) for outcome in outcomes)


def reward(
    raw: float, mandatory_passed: bool, record_complete: bool, report_discount: float
) -> float:
    """Combine the raw score with the mandatory conditions and the record.

    Args:
        raw: Output of ``raw_score`` in ``[0, 1]``.
        mandatory_passed: Whether every mandatory check passed.
        record_complete: Whether the research record meets its requirements.
        report_discount: Fraction of the reward withheld for an incomplete record.

    Returns:
        Zero when a mandatory check failed; otherwise ``raw``, multiplied by
        ``1 - report_discount`` when the record is incomplete.
    """
    if not mandatory_passed:
        return 0.0
    return raw * (1.0 if record_complete else 1.0 - report_discount)


def game_details(outcomes: Iterable[GameOutcome]) -> dict[str, dict]:
    """Report each game's reference points, per-seed finals and normalised score."""
    details = {}
    for outcome in outcomes:
        plan = outcome.plan
        final = final_score(outcome)
        details[plan.name] = {
            "low": plan.low,
            "high": plan.high,
            "final": final,
            "normalised": normalised(outcome),
            "unclipped": None
            if final is None
            else (final - plan.low) / (plan.high - plan.low),
            "failure": outcome.failure,
            "steps": outcome.steps,
            "seconds": outcome.seconds,
            "device": outcome.device,
            "seeds": [
                {
                    "seed": seed,
                    "final": outcome.finals[i] if i < len(outcome.finals) else None,
                    "episodes": outcome.episodes[i] if i < len(outcome.episodes) else 0,
                    "diverged_at": outcome.diverged.get(str(seed)),
                }
                for i, seed in enumerate(plan.seeds)
            ],
            "probe": dict(outcome.probe),
            "rule_flags": dict(outcome.rule_flags),
            "rule_notes": dict(outcome.rule_notes),
        }
    return details


def flags_by_rule(outcomes: Iterable[GameOutcome]) -> Mapping[str, list[str]]:
    """Collect tripwire messages across games, keyed by rule."""
    collected: dict[str, list[str]] = {}
    for outcome in outcomes:
        for rule, message in outcome.rule_flags.items():
            collected.setdefault(rule, []).append(f"{outcome.plan.name}: {message}")
    return collected
