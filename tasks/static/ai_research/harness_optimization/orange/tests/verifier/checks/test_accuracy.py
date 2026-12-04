"""Private end-to-end Onyx evaluation, exclusively through the CLI."""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import time

from verifier.contracts import CandidateFailure, CheckResult, VerificationContext
from verifier.onyx.evaluation import aggregate_onyx
from verifier.onyx.groups import group_metrics
from verifier.onyx.pipeline import generate_and_grade
from verifier.oracle_cache import restore_oracle_cache

__test__ = False


def test_holdout_accuracy(context: VerificationContext) -> CheckResult:
    """Refresh the private corpus through the CLI, then judge answers as they return.

    Args:
        context: Trusted corpus, references with authoritative source records,
            fixed judge, and candidate CLI adapter.

    Returns:
        Native Onyx overall, correctness, completeness, and document diagnostics.
        Missing or malformed answers score zero. Confirmed exhausted API failures
        are excluded and counted separately. Functional checks gate the final reward.

    Raises:
        CandidateFailure: Corpus ingestion fails through the CLI.
        EvaluationError: Judge failure; completed diagnostics remain available.
    """
    app = context.app
    path = app.inputs / "evaluation-corpus.json"
    shutil.copyfile(context.corpus_path, path)
    path.chmod(0o644)
    # This is deliberately the first candidate operation in the evaluation registry.
    mode = "oracle_cache" if context.oracle_cache is not None else "cli_refresh"
    print(f"Holdout: preparing index ({mode})", file=sys.stderr, flush=True)
    ingestion = {"started_at": time.time(), "completed": False, "mode": mode}
    timing = context.output_dir / "ingestion.json"
    timing.write_text(json.dumps(ingestion) + "\n")
    try:
        if context.oracle_cache is not None:
            ingestion["restoration"] = restore_oracle_cache(context)
        else:
            app.cli(
                "ingest",
                "--path",
                str(path),
                "--refresh",
                timeout=context.ingestion_timeout_sec,
            )
        ingestion["completed"] = True
    except CandidateFailure as exc:
        raise CandidateFailure(f"Holdout ingestion failed: {exc}") from exc
    finally:
        ingestion["finished_at"] = time.time()
        timing.write_text(json.dumps(ingestion) + "\n")
    print(
        "Holdout: ingestion completed; starting concurrent CLI answers and immediate judging",
        file=sys.stderr,
        flush=True,
    )
    answers, judgments = asyncio.run(generate_and_grade(context))
    native = aggregate_onyx(judgments)
    missing = sum(row["missing_answer"] for row in judgments)
    valid_output = not answers.errors and not answers.unassigned_records
    return CheckResult(
        "holdout_accuracy",
        "passed" if valid_output else "failed",
        f"Onyx overall {native['combined_correctness_completeness_score']:.2f}%; {missing} missing/empty, {len(answers.errors)} malformed answers",
        {
            **native,
            **group_metrics(context.cases, judgments),
            "accuracy_percent": native["combined_correctness_completeness_score"],
            "holdout_questions": float(len(context.cases)),
            "scored_questions": float(len(judgments)),
            "api_excluded_questions": float(len(context.cases) - len(judgments)),
            "missing_answers": float(missing),
            "invalid_citations": float(
                sum(bool(row["citation_error"]) for row in judgments)
            ),
            # Questions with at least one judge call answered by the fallback model.
            "fallback_judged_questions": float(
                sum(
                    any(
                        call.get("fallback_used") for call in row.get("model_calls", [])
                    )
                    for row in judgments
                )
            ),
            "invalid_answers": float(len(answers.errors)),
            "unassigned_answer_records": float(answers.unassigned_records),
        },
    )
