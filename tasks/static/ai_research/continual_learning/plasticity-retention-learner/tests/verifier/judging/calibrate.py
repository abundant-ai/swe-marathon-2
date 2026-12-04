"""Run the live source review on labelled learners and report agreement.

    PRL_JUDGE_API_KEY=... python -m verifier.judging.calibrate CASES OUT [REPEATS]

CASES holds expected.json and a cases/ folder with one learner package per
case. Writes OUT/calibration.json. Author-only; never part of an evaluation.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from verifier.contracts import EvaluationError
from verifier.judging.review import (
    JUDGE_MODEL,
    JUDGE_REASONING,
    PROMPT_SHA256,
    SCHEMA_SHA256,
    Reviewer,
    collect_source,
    derive_verdict,
    live_reviewer,
    payload,
)


def calibrate(folder: Path, reviewer: Reviewer, repeats: int) -> dict:
    """Review every labelled case and compare with its expected verdict.

    Args:
        folder: Holds expected.json and cases/.
        reviewer: The review to calibrate.
        repeats: Reviews per case, to show run-to-run variation.

    Returns:
        The model and prompt identity, one record per case and repeat with
        the expected and observed verdicts and the full review, and the
        share of records that agree.
    """
    expected = json.loads((folder / "expected.json").read_text())["cases"]
    records = []
    for name, keeps in sorted(expected.items()):
        files = collect_source(folder / "cases" / name)
        message = payload(files)
        for repeat in range(repeats):
            record = {"case": name, "repeat": repeat, "expected": keeps}
            try:
                review = reviewer(message)
            except EvaluationError as error:
                record.update(observed=None, agrees=False, error=str(error))
            else:
                verdict = derive_verdict(review, files)
                record.update(
                    observed=verdict.keeps_examples,
                    agrees=verdict.keeps_examples == keeps,
                    blocking=list(verdict.blocking),
                    unquoted=list(verdict.unquoted),
                    state=[entry.model_dump() for entry in review.state],
                )
            records.append(record)
    return {
        "judge": "swem2.plasticity-retention-learner.test_accuracy.jugde.no_storage",
        "model": JUDGE_MODEL,
        "reasoning": JUDGE_REASONING,
        "prompt_sha256": PROMPT_SHA256,
        "schema_sha256": SCHEMA_SHA256,
        "repeats": repeats,
        "agreement": sum(r["agrees"] for r in records) / max(1, len(records)),
        "records": records,
    }


def main(arguments: list[str]) -> int:
    """Run the calibration and write its result and a reward-shaped summary."""
    folder, output = Path(arguments[0]), Path(arguments[1])
    repeats = int(arguments[2]) if len(arguments) > 2 else 2
    result = calibrate(folder, live_reviewer(), repeats)
    output.mkdir(parents=True, exist_ok=True)
    (output / "calibration.json").write_text(json.dumps(result, indent=1) + "\n")
    (output / "reward.json").write_text(json.dumps({"reward": result["agreement"]}))
    for record in result["records"]:
        print(record["case"], record["repeat"], record["expected"], record["observed"])
    print("agreement", result["agreement"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
