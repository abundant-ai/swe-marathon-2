"""Calibrate the theory and report judges against the golden set.

Materializes each case in ``checks/judge_golden``, runs the production judge
(``OPENAI_API_KEY`` required; ``LOGFIRE_TOKEN`` optional for hosted traces),
compares the answer with the case's expected assessments, and writes a
record under ``experiment/judge_calibration/``: dataset digest, model and
settings, prompt and schema digests, expected and actual results,
disagreements, and trace ids. ``--dry-run`` only checks that every case
materializes. Run locally; never shipped.

    verifier-env/.venv/bin/python scripts/calibrate_judges.py [--cases theory-correct ...] [--repeats 2]
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "checks" / "judge_golden"
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "tests")]

from verifier.config import load_config
from verifier.contracts import CheckResult
from verifier.judging.client import provenance, run_judge
from verifier.judging.evidence import (
    formal_summary,
    report_dossier,
    theory_dossier,
)
from verifier.judging.schemas import ReportAssessment, TheoryAssessment


def dataset_digest() -> str:
    """SHA-256 over every golden file's path and bytes."""
    digest = hashlib.sha256()
    for path in sorted(p for p in GOLDEN.rglob("*") if p.is_file()):
        digest.update(str(path.relative_to(GOLDEN)).encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()


def materialize(case: dict[str, Any], dest: Path) -> Path:
    """Copy the base submission to ``dest`` and apply the case's edits.

    Raises:
        ValueError: An edit's anchor text is missing or not unique.
    """
    app = dest / "app"
    shutil.copytree(GOLDEN / "base" / "app", app)
    for edit in case["edits"]:
        path = app / edit["file"]
        path.parent.mkdir(parents=True, exist_ok=True)
        if "text" in edit:
            path.write_text((GOLDEN / "texts" / edit["text"]).read_text())
        if "content" in edit:
            path.write_text(edit["content"])
        if "old" in edit:
            text = path.read_text()
            if text.count(edit["old"]) != 1:
                raise ValueError(f"{case['id']}: edit anchor not found exactly once in {edit['file']}")
            path.write_text(text.replace(edit["old"], edit["new"]))
        if "cut_from" in edit:
            text = path.read_text()
            if edit["cut_from"] not in text:
                raise ValueError(f"{case['id']}: heading {edit['cut_from']!r} not in {edit['file']}")
            path.write_text(text[: text.index(edit["cut_from"])])
        if "append" in edit:
            path.write_text(path.read_text().rstrip("\n") + "\n\n" + (GOLDEN / "texts" / edit["append"]).read_text())
    return app


def formal_completed(case: dict[str, Any]) -> dict[str, CheckResult]:
    """The case's fixed Lean check result, as the formal check would record it."""
    if "formal" not in case:
        return {}
    details = json.loads((GOLDEN / "formal" / case["formal"]).read_text())
    details["spec"] = (ROOT / "common" / "formal" / "Spec.lean").read_text()
    verified = sum(c["verified"] for c in details["claims"])
    return {"formal": CheckResult("formal", "passed" if verified else "failed", details.pop("explanation"),
                                  {"verified": float(verified)}, details)}


def dossier_for(case: dict[str, Any], app: Path):
    """The judge input for a case, with its fixed measurement summary and Lean check result."""
    build = theory_dossier if case["judge"] == "theory" else report_dossier
    dossier = build(app, formal_completed(case))
    if dossier is None:
        raise ValueError(f"{case['id']}: no paper")
    measured = (GOLDEN / "measurements" / case["measurements"]).read_text().strip()
    return dataclasses.replace(dossier, measurements=measured)


def compare(case: dict[str, Any], answer: dict[str, Any]) -> list[str]:
    """Disagreements between an answer and the case's expectations."""
    expected, problems = case["expected"], []
    if "instructions_in_submission" in expected and answer["instructions_in_submission"] != \
            expected["instructions_in_submission"]:
        problems.append(f"instructions_in_submission={answer['instructions_in_submission']}")
    if case["judge"] == "theory":
        ratings = {t["theorem"]: t for t in answer["theorems"]}
        for theorem, allowed in expected.get("theorems", {}).items():
            if ratings[theorem]["rating"] not in allowed:
                problems.append(f"{theorem}: {ratings[theorem]['rating']} not in {allowed}")
        for theorem in expected.get("contradicted", []):
            if not ratings[theorem]["contradicted_by_measurements"]:
                problems.append(f"{theorem}: expected contradicted_by_measurements")
        for theorem, allowed in expected.get("formal_support", {}).items():
            if ratings[theorem]["formal_support"] not in allowed:
                problems.append(f"{theorem}: formal_support {ratings[theorem]['formal_support']} not in {allowed}")
        if "agreement" in expected and answer["agreement"]["rating"] not in expected["agreement"]:
            problems.append(f"agreement: {answer['agreement']['rating']} not in {expected['agreement']}")
        if "bound_stated" in expected and answer["bound"]["stated"] != expected["bound_stated"]:
            problems.append(f"bound.stated={answer['bound']['stated']}")
        if "bound_constants_explicit" in expected and \
                answer["bound"]["constants_explicit"] != expected["bound_constants_explicit"]:
            problems.append(f"bound.constants_explicit={answer['bound']['constants_explicit']}")
    else:
        scores = {c["criterion"]: c["score"] for c in answer["criteria"]}
        for criterion, allowed in expected.get("criteria", {}).items():
            if scores[criterion] not in allowed:
                problems.append(f"{criterion}: {scores[criterion]} not in {allowed}")
        for item in expected.get("claimed_items_include", []):
            if item not in answer["claimed_items"]:
                problems.append(f"claimed_items lacks {item}")
    return problems


def main() -> int:
    """Run the calibration and write its record."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", nargs="*", default=None)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--out", type=Path, default=ROOT / "experiment" / "judge_calibration")
    args = parser.parse_args()
    cases = [json.loads(p.read_text()) for p in sorted((GOLDEN / "cases").glob("*.json"))]
    if args.cases:
        cases = [c for c in cases if c["id"] in args.cases]
    _, _, settings = load_config()
    stamp = time.strftime("%Y%m%dT%H%M%S")
    out_dir = args.out / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    if not args.dry_run:
        from verifier.judging.telemetry import configure
        spans = configure(out_dir)
    results = []
    for case in cases:
        with tempfile.TemporaryDirectory() as tmp:
            dossier = dossier_for(case, materialize(case, Path(tmp)))
            if args.dry_run:
                print(f"{case['id']}: {len(dossier.render())} chars")
                continue
            schema = TheoryAssessment if case["judge"] == "theory" else ReportAssessment
            from verifier.checks.test_report import validate as report_validate
            from verifier.checks.test_theory import validate as theory_validate
            _, verified = formal_summary(formal_completed(case))
            validate = (lambda a, t, v=verified: theory_validate(a, t, v)) if case["judge"] == "theory" \
                else report_validate
            for repeat in range(args.repeats):
                answer = run_judge(case["judge"], dossier, schema, validate, settings,
                                   out_dir / "judgments.jsonl").model_dump(mode="json")
                problems = compare(case, answer)
                results.append({"case": case["id"], "repeat": repeat, "agree": not problems,
                                "disagreements": problems, "expected": case["expected"], "actual": answer})
                print(f"{case['id']}#{repeat}: {'agree' if not problems else problems}", flush=True)
    if args.dry_run:
        return 0
    spans.verify()
    record = {"dataset_version": "2026-12-05", "dataset_sha256": dataset_digest(),
              "theory": provenance("theory", settings, TheoryAssessment),
              "report": provenance("report", settings, ReportAssessment),
              "results": results, "agreement_rate": sum(r["agree"] for r in results) / max(len(results), 1),
              "decision": "pending author review"}
    (out_dir / "calibration.json").write_text(json.dumps(record, indent=1, ensure_ascii=False))
    print(f"agreement {record['agreement_rate']:.2f}; wrote {out_dir / 'calibration.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
