"""Paired, defect-positive comparisons for saved CUA predictions."""

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def _index(path: Path) -> dict[str, dict[str, Any]]:
    """Read one JSONL file, refusing duplicate or empty case sets."""
    rows = {}
    for line in path.read_text().splitlines():
        row = json.loads(line)
        key = row["case_id"]
        if not key or key in rows:
            raise ValueError(f"{path}: empty or duplicate case ID {key}")
        rows[key] = row
    if not rows:
        raise ValueError(f"{path}: no cases")
    return rows


def _metrics(pairs: list[tuple[str, str]]) -> dict[str, Any]:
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


def compare(files: list[Path], labels: Path | None) -> dict[str, Any]:
    """Compare matching case sets, keeping each app family in one split.

    Each file contains one configuration across all included trials. Only
    labeled cases enter scores. Split checks cover the supplied rows only.
    """
    runs = [_index(path) for path in files]
    truth = _index(labels) if labels else {}
    keys = runs[0].keys()
    if any(run.keys() != keys for run in runs) or (labels and truth.keys() != keys):
        raise ValueError(
            "Case sets differ. Check trial, split, selection pool and labels."
        )
    groups = defaultdict(list)
    families: dict[str, str] = {}
    splits: dict[str, str] = {}
    changes = []
    valid = {"pass", "partial", "fail"}
    for key, original in runs[0].items():
        task, split, source, cid = (
            original[k] for k in ("task_id", "split", "source", "criterion_id")
        )
        family = original.get("family", task)
        if families.setdefault(task, family) != family:
            raise ValueError(f"Conflicting app families for task {task}")
        if splits.setdefault(family, split) != split:
            raise ValueError(f"App family {family} appears in multiple splits")
        groups[task, split, source].append(key)
        expected = None
        if labels:
            row = truth[key]
            expected = row["expected"]
            if row["criterion_id"] != cid or (
                expected is not None
                and (expected not in valid or not row["basis"].strip())
            ):
                raise ValueError(f"Invalid or unsupported label for {cid}")
        if any(
            run[key].get("family", task) != family
            or any(
                run[key][field] != original[field]
                for field in ("trial_id", "task_id", "split", "source", "criterion_id")
            )
            for run in runs[1:]
        ):
            raise ValueError(f"Conflicting case metadata for {cid}")
        statuses = [run[key]["status"] for run in runs]
        if any(status not in valid for status in statuses):
            raise ValueError(f"Unscored verdict for {cid}")
        failures = [run[key]["failure_source"] for run in runs]
        if (
            len(set(statuses)) > 1
            or len(set(failures)) > 1
            or (expected and expected != statuses[0])
        ):
            changes.append(
                {
                    "case_id": key,
                    "trial_id": original["trial_id"],
                    "criterion_id": cid,
                    "expected": expected,
                    "statuses": statuses,
                    "failure_sources": failures,
                    "reasons": [run[key]["reason"] for run in runs],
                }
            )

    summaries = []
    for (task, split, source), ids in sorted(groups.items()):
        for path, run in zip(files, runs, strict=True):
            pairs = [
                (truth[k]["expected"], run[k]["status"])
                for k in ids
                if truth and truth[k]["expected"] is not None
            ]
            missing = sum(
                run[k]["failure_source"] == "insufficient_evidence" for k in ids
            )
            summary = {
                "family": families[task],
                "task_id": task,
                "split": split,
                "source": source,
                "file": str(path),
                "cases": len(ids),
                "labeled": len(pairs),
                "images": sum(len(run[k]["shots_judged"]) for k in ids),
                "insufficient_evidence_rate": round(missing / len(ids), 4),
            }
            if pairs:
                summary.update(_metrics(pairs))
            summaries.append(summary)
    return {
        "files": [str(p) for p in files],
        "summaries": summaries,
        "discrepancies": changes,
    }
