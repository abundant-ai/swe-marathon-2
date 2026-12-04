"""Publish native Onyx metrics, provenance, contract diagnostics, and Harbor reward."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from verifier.contracts import VerificationContext, VerificationResult
from verifier.dataset import DATASET_ID, DATASET_REVISION
from verifier.onyx.prompts import evaluator_provenance
from verifier.onyx.transport import CorrectnessOutput, FactOutput


def write_report(
    output: Path,
    context: VerificationContext | None,
    result: VerificationResult | None,
    error: str | None,
) -> None:
    """Publish a reward only when evaluation completed without infrastructure errors.

    Args:
        output: Trusted verifier log directory, inaccessible to the candidate UID.
        context: Partial observations, if context construction succeeded.
        result: Completed evaluation; None means no valid reward.
        error: Safe diagnostic for an infrastructure failure.
    """
    for name in ("reward.json", "reward.txt"):
        (output / name).unlink(missing_ok=True)
    transport = getattr(context.judge, "transport", None) if context else None
    provenance = json.loads(
        (Path(__file__).parent / "onyx/vendor/provenance.json").read_text()
    )
    payload = {
        "status": "evaluation_error" if result is None else "completed",
        "dataset_id": DATASET_ID,
        "dataset_revision": DATASET_REVISION,
        "upstream_evaluator": provenance,
        "evaluator": evaluator_provenance(),
        "output_schema_sha256": {
            model.__name__: hashlib.sha256(
                json.dumps(model.model_json_schema(), sort_keys=True).encode()
            ).hexdigest()
            for model in (CorrectnessOutput, FactOutput)
        },
        "judge_config": asdict(transport.config) if transport is not None else None,
        "judge_output_mode": "pydantic_ai_native_json_schema_strict; citation stripping uses original plain-text output",
        "evaluation_mode": "fixed_gold_no_correction",
        "document_metrics_input": "deduplicated candidate citation document IDs; not a retrieval trace",
        "scoring_config": asdict(context.scoring) if context else None,
        "ingestion_timeout_sec": context.ingestion_timeout_sec if context else None,
        "generation_config": asdict(context.generation) if context else None,
        "assistant_model": context.app.model_gateway.model
        if context and context.app.model_gateway
        else None,
        "score_definition": "Onyx overall / 100 over nonexcluded questions, preserving upstream rounding, gated to zero unless every functional contract passes. A run that scores fewer than the minimum share of questions is an evaluation error with no reward. Missing or invalid candidate answers remain denominator zeros; exhausted trusted API/output failures are excluded.",
        "error": error,
        "result": asdict(result) if result else None,
        "completed_checks": [asdict(check) for check in context.completed]
        if context
        else [],
    }
    (output / "report.json").write_text(json.dumps(payload, indent=2) + "\n")
    if result is not None:
        (output / "reward.json").write_text(
            json.dumps({"reward": result.metrics["reward"]}) + "\n"
        )
