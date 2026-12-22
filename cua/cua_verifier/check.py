"""Run trusted author checks or compare labeled controls with CUA reports."""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from cua_verifier.schema import CuaReport, Rubric, lint_task


class Label(BaseModel):
    """The outcome expected for one independently verified control."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    case_id: str = Field(min_length=1)
    criterion_id: str = Field(min_length=1)
    expected: Literal["pass", "partial", "fail"]
    basis: str = Field(min_length=1)


class Control(Label):
    """A label points to a report, never a self-reported verdict."""

    report: Path


class Observation(Label):
    """An author probe or audit, or a grade read directly from a report."""

    kind: Literal["audit", "probe", "run", "rejudge"]
    status: Literal["pass", "partial", "fail", "error"]
    reason: str = ""


def read_controls(task: Path, labels: Path) -> list[Observation]:
    """Resolve report paths relative to the label file and check rubric provenance."""
    reports: dict[Path, CuaReport] = {}
    seen = set()
    rows = []
    for line in labels.read_text(encoding="utf-8").splitlines():
        case = Control.model_validate_json(line)
        path = (labels.parent / case.report).resolve()
        key = (path, case.criterion_id)
        if key in seen:
            raise ValueError(f"{path}: duplicate grade for {case.criterion_id}")
        seen.add(key)
        if path not in reports:
            report = CuaReport.model_validate_json(path.read_bytes())
            rubric = lint_task(task, params=report.params)
            if report.provenance.get("rubric_sha256") != rubric.sha256:
                raise ValueError(
                    f"{path}: wrong or stale rubric, context or parameters"
                )
            reports[path] = report
        rows.append(observed_grade(case, reports[path]))
    return rows


def observed_grade(case: Label, report: CuaReport) -> Observation:
    """Use the same abstention rules for fresh runs and saved grades."""
    matches = [v for v in report.verdicts if v.criterion_id == case.criterion_id]
    if len(matches) != 1:
        raise ValueError(f"{case.case_id}: expected one grade for {case.criterion_id}")
    v = matches[0]
    blocked = (
        report.has_infra_error
        or v.excluded
        or v.failure_source in {"insufficient_evidence", "infra_error"}
    )
    return Observation(
        **case.model_dump(include=set(Label.model_fields)),
        kind="rejudge" if report.backend == "rejudge" else "run",
        status="error" if blocked else v.status,
        reason=report.unmeasured_error
        or (f"{v.failure_source}: {v.reason}" if blocked else v.reason),
    )


def run_checks(task: Path) -> list[Observation]:
    """Run a trusted task's local driver in the active Python environment."""
    driver = Path("checks/cua_check.py")
    if not (task / driver).is_file():
        return []
    proc = subprocess.run(
        [sys.executable, str(driver)],
        cwd=task,
        stdout=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode:
        raise ValueError(
            f"{driver} exited {proc.returncode}, discarding incomplete results"
        )
    rows = [Observation.model_validate_json(line) for line in proc.stdout.splitlines()]
    if any(row.kind not in {"probe", "audit"} for row in rows):
        raise ValueError("Use --cases with saved reports for run or rejudge grades")
    return rows


def metrics(pairs: list[tuple[str, str]]) -> dict[str, Any]:
    """Compute defect-positive metrics on labeled rows. Undefined ratios are null."""

    def ratio(n: int, d: int) -> float | None:
        """Round for JSON output without inventing a value for an empty class."""
        return round(n / d, 4) if d else None

    matrix = Counter(
        (expected != "pass", predicted != "pass") for expected, predicted in pairs
    )
    tp, fp, fn, tn = (
        matrix[t, p]
        for t, p in [(True, True), (False, True), (True, False), (False, False)]
    )
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": ratio(tp, tp + fp),
        "recall": ratio(tp, tp + fn),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
        "status_accuracy": ratio(sum(t == p for t, p in pairs), len(pairs)),
    }


def discrepancy(row: Observation) -> str | None:
    """Name a control discrepancy consistently in the CLI, JSON and author report."""
    if row.expected == row.status:
        return None
    if row.status == "error":
        return "BLOCKED"
    if row.kind == "audit":
        return "AUDIT"
    if row.status == "pass":
        return "FN"
    return "FP" if row.expected == "pass" else "LEVEL"


def summarize(
    rubric: Rubric, rows: list[Observation], selected: set[str]
) -> dict[str, Any]:
    """Require both working and broken controls per selected criterion at the same layer."""
    ids = {c.id for c in rubric.criteria}
    binary = {c.id for c in rubric.criteria if c.type == "binary"}
    for row in rows:
        if row.criterion_id in binary and "partial" in {row.expected, row.status}:
            raise ValueError(
                f"{row.criterion_id}: binary criteria cannot receive partial credit"
            )
    unknown = (selected | {r.criterion_id for r in rows}) - ids
    if unknown:
        raise ValueError(f"Unknown criteria: {sorted(unknown)}")
    scope = selected or ids
    rows = [r for r in rows if r.criterion_id in scope]
    keys = [(r.case_id, r.criterion_id) for r in rows]
    if len(keys) != len(set(keys)):
        raise ValueError("Duplicate case_id and criterion_id")
    errors = [r for r in rows if r.status == "error"]
    mismatches = [r for r in rows if r.status not in (r.expected, "error")]
    paired = set()
    missing_by_layer = {}
    scores = {}
    for kind in ("probe", "run", "rejudge"):
        graded = [r for r in rows if r.kind == kind and r.status != "error"]
        if graded:
            scores[kind] = metrics([(r.expected, r.status) for r in graded])
            good = {r.criterion_id for r in graded if r.expected == "pass"}
            bad = {r.criterion_id for r in graded if r.expected != "pass"}
            paired.update(good & bad)
            missing_by_layer[kind] = {
                "working": sorted(scope - good),
                "defective": sorted(scope - bad),
            }
    missing = sorted(scope - paired)
    result = "FAIL" if mismatches else "INCOMPLETE" if errors or missing else "PASS"
    return {
        "result": result,
        "scope": sorted(selected) if selected else "all",
        "criteria": len(scope),
        "paired": len(paired),
        "unpaired": missing,
        "missing_controls": missing_by_layer,
        "metrics": scores,
        "errors": len(errors),
        "mismatches": len(mismatches),
        "audits": sum(r.kind == "audit" for r in rows),
        "cases": [dict(r.model_dump(), issue=discrepancy(r)) for r in rows],
    }


def compare_baseline(
    path: Path, current: dict[str, Any], rubric: Rubric
) -> dict[str, Any]:
    """Rescore an earlier run only if scope, control identities and expectations match."""
    old = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(old, dict) and "controls" in old:
        old = old["controls"]
    if not isinstance(old, dict) or not isinstance(old.get("cases"), list):
        raise TypeError("Baseline must be a previous check --json result")
    for row in old["cases"]:
        if isinstance(row, dict):
            row.pop("issue", None)
    rows = [Observation.model_validate(row) for row in old["cases"]]
    selected = set() if current["scope"] == "all" else set(current["scope"])
    before = summarize(rubric, rows, selected)

    def labels(report: dict[str, Any]) -> list[tuple]:
        """Ignore presentation order and changing reasons, but never relabel a case."""
        return sorted(
            (r["kind"], r["case_id"], r["criterion_id"], r["expected"])
            for r in report["cases"]
        )

    if (
        old.get("task") != current["task"]
        or old.get("scope") != current["scope"]
        or labels(before) != labels(current)
    ):
        raise ValueError(
            "Test cases or labels changed. Rerun both versions with the same scope and cases."
        )
    return {key: before[key] for key in ("metrics", "mismatches", "errors")}


def print_result(report: dict[str, Any]) -> None:
    """Show the measured scope, baseline, failing cases and next missing controls."""
    scope = "all criteria" if report["scope"] == "all" else ", ".join(report["scope"])
    print(
        f"{report['result']}  {report['task']} ({scope})  "
        f"{report['paired']}/{report['criteria']} criteria with working and broken cases  "
        f"{report['audits']} audit{'s' if report['audits'] != 1 else ''}"
    )
    for title, data in [("before", report.get("before")), ("now", report)]:
        if data is None:
            continue
        print(f"  {title}: {data['mismatches']} mismatches, {data['errors']} blocked")
        for layer, scores in data["metrics"].items():
            values = (f"{k}={v if v is not None else 'n/a'}" for k, v in scores.items())
            print("   ", layer, *values)
    for r in report["cases"]:
        if r["expected"] == r["status"]:
            continue
        print(
            f"  {r['issue']}  {r['criterion_id']} / {r['case_id']}  "
            f"expected {r['expected']}, got {r['status']}  {r['basis']} {r['reason']}".rstrip()
        )
    missing = report["unpaired"]
    if missing:
        rest = f" (+{len(missing) - 8} more, see --json)" if len(missing) > 8 else ""
        print("Missing working or broken cases:", ", ".join(missing[:8]) + rest)
        for kind, gaps in report["missing_controls"].items():
            print(
                f"  {kind}: need working cases for {len(gaps['working'])}, "
                f"broken cases for {len(gaps['defective'])} (IDs in --json)"
            )
    print(
        "Coverage: test cases only. Review app behavior and source coverage separately."
    )
    if not report["cases"]:
        print(
            "Run the full check to generate cases or use --cases with labeled reports."
        )


def check_task(
    task: Path,
    rubric: Rubric,
    cases: Path | None,
    selected: set[str],
    as_json: bool,
    baseline: Path | None = None,
    directory: Path | None = None,
    minutes: int = 30,
    image: str | None = None,
    model: str | None = None,
    challenges: Path | None = None,
    params: dict | None = None,
) -> int:
    """Print the scoped local result. Return 0 for pass, 1 for mismatch, 2 for gaps."""
    if directory is not None:
        print(
            f"Rubric passed · {len(rubric.criteria)} criteria.",
            file=sys.stderr,
        )
    try:
        if image:
            rows = []
        elif cases:
            rows = read_controls(task, cases)
        else:
            rows = run_checks(task)
        report = summarize(rubric, rows, selected)
        report["task"] = task.resolve().name
        if baseline:
            report["before"] = compare_baseline(baseline, report, rubric)
    except (OSError, ValueError, TypeError) as exc:
        report = {
            "result": "INCOMPLETE",
            "task": task.resolve().name,
            "error": str(exc),
        }
    if directory is not None:
        return publish(
            task,
            directory,
            rubric,
            report,
            as_json,
            minutes,
            image,
            model,
            challenges,
            params,
        )
    if as_json:
        print(json.dumps(report))
    elif "error" in report:
        print(report["error"], file=sys.stderr)
    else:
        print_result(report)
    return {"PASS": 0, "FAIL": 1, "INCOMPLETE": 2}[report["result"]]


def publish(
    task: Path,
    directory: Path,
    rubric: Rubric | None,
    controls: dict[str, Any],
    as_json: bool,
    minutes: int = 30,
    image: str | None = None,
    model: str | None = None,
    challenges: Path | None = None,
    params: dict | None = None,
) -> int:
    """Write the unfiltered QA decision even when lint or a control failed."""
    from cua_verifier.report import render
    from cua_verifier.review import consolidate

    try:
        if any(
            private.resolve().is_relative_to((task / folder).resolve())
            for private in (directory, challenges)
            if private is not None
            for folder in ("tests", "checks", "environment", "solution")
        ):
            raise ValueError(
                "Keep reports and challenge labels outside tests, checks, environment and solution"
            )
        directory.mkdir(parents=True, exist_ok=True)
        if rubric:
            if image:
                print(
                    "Isolated desktop review. Skipping host test scripts.",
                    file=sys.stderr,
                )
            elif controls.get("error"):
                print(
                    "Local test cases unavailable. See the check error in the report.",
                    file=sys.stderr,
                )
            elif not controls["cases"]:
                print(
                    "No saved task tests. QA will generate its own cases.",
                    file=sys.stderr,
                )
            else:
                print(
                    f"Local tests · {controls['paired']}/{len(rubric.criteria)} criteria with working and broken cases"
                    f" · {controls['mismatches']} mismatches · {controls['errors']} blocked",
                    file=sys.stderr,
                )
            print(
                f"Reviewing the task. Generating cases and checking coverage (budget {minutes} min)…",
                file=sys.stderr,
            )
        report = consolidate(
            task, directory, rubric, controls, minutes, image, model, challenges, params
        )
        (directory / "report.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
        (directory / "report.md").write_text(
            render(report, markdown=True), encoding="utf-8"
        )
    except (OSError, ValueError, TypeError) as exc:
        print(
            json.dumps({"result": "INCOMPLETE", "error": str(exc)})
            if as_json
            else str(exc)
        )
        return 2
    if as_json:
        print(json.dumps(report))
    else:
        print(render(report), end="")
        print(f"Full report  {directory / 'report.md'}")
    return {"PASS": 0, "FAIL": 1, "INCOMPLETE": 2}[report["result"]]
