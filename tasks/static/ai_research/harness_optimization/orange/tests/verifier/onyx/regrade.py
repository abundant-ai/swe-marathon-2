"""Replay declared saved answers in a fresh trusted container without application code."""

from __future__ import annotations

import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path
from typing import Any

from verifier.contracts import HeldOutCase
from verifier.corpus import file_hash, open_corpus
from verifier.onyx.evaluation import OnyxJudge, aggregate_onyx
from verifier.onyx.transport import JudgeConfig, ModelTransport


def regrade(inputs: Path, output: Path) -> dict[str, Any]:
    """Rejudge every fixed replay row, checkpointing results and provider failures.

    Args:
        inputs: Read-only directory containing records.json and trusted corpus.json.
            Each row supplies a fixed case, saved answer, and baseline judgment.
        output: New private result directory, empty before this invocation.

    Returns:
        Complete replay report with input hashes, versions, raw calls, baseline
        results, and separate diagnostic/control summaries. This is not a trial.

    Raises:
        ValueError: Output already exists or rows reuse a replay identity.
        RuntimeError: Any model call exhausted retries; checkpoints are retained.
    """
    output.mkdir(parents=True, exist_ok=True)
    report_path = output / "report.json"
    if report_path.exists() or (output / "judge-traces.jsonl").exists():
        raise ValueError("Regrading requires a fresh output directory")
    records = json.loads((inputs / "records.json").read_text())
    if len({row["replay_id"] for row in records}) != len(records):
        raise ValueError("Duplicate replay identities")
    config = JudgeConfig.from_environment(os.environ)
    os.environ["ORANGE_JUDGE_TRACE_PATH"] = str(output / "judge-traces.jsonl")
    transport = ModelTransport(config)
    judge = OnyxJudge(transport, open_corpus(inputs / "corpus.json"))
    completed: dict[str, dict[str, Any]] = {}
    failures: dict[str, str] = {}

    def evaluate(row: dict[str, Any]) -> dict[str, Any]:
        """Evaluate one saved answer with unchanged question, facts, and reference.

        Args:
            row: Author-prepared replay record with optional expected labels.

        Returns:
            The original row together with its new raw judgment.
        """
        record = row["case"]
        case = HeldOutCase(
            record["question_id"],
            record["question"],
            record["gold_answer"],
            answer_facts=tuple(record["answer_facts"]),
            expected_doc_ids=tuple(record["expected_doc_ids"]),
            question_type=record["question_type"],
        )
        return row | {"result": judge.evaluate(case, row["answer"])}

    report: dict[str, Any] = {
        "config": asdict(config),
        "evaluator": judge.provenance,
        "input_sha256": {
            name: file_hash(inputs / name) for name in ("records.json", "corpus.json")
        },
        "expected_records": len(records),
        "scope": "Saved-answer calibration; no generation, ingestion, or full trial.",
    }
    try:
        with ThreadPoolExecutor(max_workers=config.concurrency) as pool:
            futures = {pool.submit(evaluate, row): row["replay_id"] for row in records}
            for future in as_completed(futures):
                identity = futures[future]
                try:
                    completed[identity] = future.result()
                except Exception as exc:  # noqa: BLE001 - retain failed replay records without publishing a score.
                    failures[identity] = f"{type(exc).__name__}: {exc}"
                report.update(
                    results=[
                        completed[row["replay_id"]]
                        for row in records
                        if row["replay_id"] in completed
                    ],
                    errors=failures,
                )
                temporary = output / "report.pending.json"
                temporary.write_text(json.dumps(report, indent=2) + "\n")
                temporary.replace(report_path)
                print(
                    f"Completed {len(completed)}/{len(records)}; failures {len(failures)}",
                    flush=True,
                )
    finally:
        transport.close()
    if failures:
        raise RuntimeError("Replay contains failed judge calls; no valid aggregate")
    diagnostics = [row for row in report["results"] if row["group"] == "saved_answers"]
    report["comparison"] = {
        "before": aggregate_onyx([row["baseline"] for row in diagnostics]),
        "after": aggregate_onyx([row["result"] for row in diagnostics]),
    }
    report_path.write_text(json.dumps(report, indent=2) + "\n")
    return report


def main() -> None:
    """Run a declared replay using verifier-only environment credentials."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = regrade(args.inputs, args.output)
    print(json.dumps(report["comparison"], indent=2))


if __name__ == "__main__":
    main()
