"""Run registered checks in order and aggregate them into a result."""

from __future__ import annotations

from collections.abc import Sequence

from verifier.judging.evidence import EXPERIMENTS_CHARS, PAPER_CHARS, PROGRESS_CHARS, read_document
from verifier.contracts import CheckResult, RegisteredCheck, VerificationContext, VerificationResult
from verifier.registry import JUDGES
from verifier.scoring import combine


def run_checks(context: VerificationContext, checks: Sequence[RegisteredCheck]) -> VerificationResult:
    """Run each check whose prerequisites passed; skip the rest with a reason.

    ``EvaluationError`` from a check propagates: the evaluation is invalid.
    """
    names = [c.name for c in checks]
    if len(set(names)) != len(names):
        raise ValueError("duplicate check names")
    for check in checks:
        for prerequisite in check.prerequisites:
            if prerequisite not in names[: names.index(check.name)]:
                raise ValueError(f"{check.name} depends on {prerequisite}, which is not registered before it")
    for check in checks:
        failed = [p for p in check.prerequisites if context.completed[p].status != "passed"]
        if failed:
            result = CheckResult(check.name, "skipped", f"prerequisite failed: {', '.join(failed)}", {"score": 0.0})
        elif check.name in JUDGES and not context.judges_enabled:
            result = CheckResult(check.name, "skipped", "judges disabled for this local run", {"score": 0.0})
        else:
            result = check.run(context)
        context.completed[check.name] = result
    results = tuple(context.completed[name] for name in names)
    gate = all(r.status == "passed" for r, c in zip(results, checks, strict=True) if c.mandatory)
    components = {r.requirement: float(r.metrics.get("score", 0.0)) for r in results if r.requirement in
                  context.scoring.weights}
    reward = combine(components, gate, context.scoring)
    # The reward keeps partial credit for earlier priorities; a pass also needs the written work.
    written = {name: document_present(context.app, relative, cap) for name, relative, cap in WRITTEN}
    return VerificationResult(passed=gate and all(written.values()), checks=results,
                              metrics={**components, "reward": reward,
                                       **{f"{name}_present": float(ok) for name, ok in written.items()}})


# The required written deliverables, read with the same caps as the judges.
WRITTEN = (("paper", "report/paper.md", PAPER_CHARS),
           ("experiments", "experiments/README.md", EXPERIMENTS_CHARS),
           ("progress", "dev/PROGRESS.md", PROGRESS_CHARS))


def document_present(app, relative: str, cap: int) -> bool:
    """Whether ``relative`` is a regular file, reached without symbolic links, with text within ``cap``."""
    document = read_document(app, relative, cap)
    return document is not None and bool(document.text.strip())
