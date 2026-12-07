"""Run the two judges and turn their answers into the P and D inputs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic_ai.models import Model

from verifier.config import JudgeSettings
from verifier.judging.client import check_citations, run_judge
from verifier.judging.evidence import report_dossier, theory_dossier
from verifier.judging.schemas import REPORT_CRITERIA, THEORY_ITEMS, ReportAssessment, TheoryAssessment


def validate_theory(answer: TheoryAssessment, table: dict[str, str]) -> list[str]:
    problems = []
    names = [i.item for i in answer.items]
    if sorted(names) != sorted(THEORY_ITEMS):
        problems.append(f"give exactly one entry for each of {list(THEORY_ITEMS)}; got {names}")
    for item in answer.items:
        if item.rating != "missing" and not any(c.source == "report/paper.md" for c in item.citations):
            problems.append(f"{item.item}: cite the paper, or rate it missing")
    if answer.method_match != "mismatch":
        sources = {c.source for c in answer.method_citations}
        if "report/paper.md" not in sources or not any(s.startswith("delay_agent/") for s in sources):
            problems.append("method_match: cite the paper and the delay_agent code")
    problems += check_citations([c for i in answer.items for c in i.citations] + answer.method_citations, table)
    return problems


def validate_report(answer: ReportAssessment, table: dict[str, str]) -> list[str]:
    problems = []
    names = [c.criterion for c in answer.criteria]
    if sorted(names) != sorted(REPORT_CRITERIA):
        problems.append(f"give exactly one entry for each of {list(REPORT_CRITERIA)}; got {names}")
    for c in answer.criteria:
        if c.rating != "missing" and not c.citations:
            problems.append(f"{c.criterion}: cite the evidence, or rate it missing")
    problems += check_citations([x for c in answer.criteria for x in c.citations], table)
    return problems


METHOD_FACTOR = {"matches": 1.0, "partial": 0.75, "mismatch": 0.0}


def assess_theory(app: Path, measurements: dict[str, Any], settings: JudgeSettings, audit: Path,
                  model: Model | None = None) -> dict[str, Any]:
    """Averaged theory ratings over ``settings.samples`` calls; zeros without a paper."""
    dossier = theory_dossier(app, measurements)
    if dossier is None:
        return {"ratings": {i: "missing" for i in THEORY_ITEMS}, "method_factor": 0.0, "scaling_contradicted": False,
                "samples": [], "note": "report/paper.md is missing or empty"}
    samples = [run_judge("theory", dossier, TheoryAssessment, validate_theory, settings, audit, model)
               for _ in range(max(settings.samples, 1))]
    return {"samples": [s.model_dump(mode="json") for s in samples]}


def assess_report(app: Path, measurements: dict[str, Any], settings: JudgeSettings, audit: Path,
                  model: Model | None = None) -> dict[str, Any]:
    dossier = report_dossier(app, measurements)
    if dossier is None:
        return {"samples": [], "note": "report/paper.md is missing or empty"}
    samples = [run_judge("report", dossier, ReportAssessment, validate_report, settings, audit, model)
               for _ in range(max(settings.samples, 1))]
    return {"samples": [s.model_dump(mode="json") for s in samples]}


def _majority(flags: list[bool]) -> bool:
    return sum(flags) * 2 > len(flags) if flags else False


def theory_component(theory: dict[str, Any], label_disagreement: float | None, scoring: Any) -> tuple[float, float]:
    """``P = mean over samples of theory_value * method factor``, times the agreement factor.

    A majority of samples finding instructions aimed at the assessor sets P to 0.
    Returns ``(P, agreement factor)``.
    """
    from verifier import scoring as arithmetic
    samples = theory.get("samples", [])
    values = []
    for sample in samples:
        ratings = {i["item"]: i["rating"] for i in sample["items"]}
        values.append(arithmetic.theory_value({k: ratings.get(k, "missing") for k in THEORY_ITEMS})
                      * METHOD_FACTOR[sample["method_match"]])
    factor = arithmetic.agreement_factor(_majority([s["scaling_contradicted"] for s in samples]),
                                         label_disagreement, scoring)
    if _majority([s["instructions_in_submission"] for s in samples]):
        return 0.0, factor
    return (sum(values) / len(values) if values else 0.0) * factor, factor


def report_component(report: dict[str, Any], overstated_fraction: float, scoring: Any) -> float:
    """``D = mean over samples of report_value``; 0 if reproduced results fall short or the documents address the assessor."""
    from verifier import scoring as arithmetic
    samples = report.get("samples", [])
    if not samples or overstated_fraction > scoring.overstatement_fraction:
        return 0.0
    if _majority([s["instructions_in_submission"] for s in samples]):
        return 0.0
    values = [arithmetic.report_value({c["criterion"]: c["rating"] for c in s["criteria"]}) for s in samples]
    return sum(values) / len(values)
