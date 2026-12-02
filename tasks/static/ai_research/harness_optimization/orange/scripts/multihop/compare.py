"""Describe solver quality and trusted search activity without selecting questions."""

from __future__ import annotations

import argparse
import json
import statistics
import tarfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any


def witness_coverage(
    passages: Sequence[Mapping[str, str]], facts: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """Measure exact author-witness availability without inferring model knowledge.

    Args:
        passages: Retrieved source IDs and exact excerpts from broker completions.
        facts: Frozen reference facts with their reviewed supporting quotations.

    Returns:
        Per-fact quotation counts and full-witness coverage. A missing witness is
        not proof that equivalent supporting text was absent. This diagnostic
        cannot change question admission, answer scores, or reference facts.
    """
    rows = []
    for index, fact in enumerate(facts):
        evidence = fact["evidence"]
        available = [
            position
            for position, witness in enumerate(evidence)
            if any(
                passage["doc_id"] == witness["doc_id"]
                and witness["quote"] in passage.get("quote", "")
                for passage in passages
            )
        ]
        rows.append(
            {
                "fact_index": index,
                "witness_count": len(evidence),
                "available_witness_indices": available,
                "all_witnesses_present": bool(evidence)
                and len(available) == len(evidence),
            }
        )
    return {
        "facts": rows,
        "complete_fact_witnesses": sum(row["all_witnesses_present"] for row in rows),
        "all_annotated_witnesses_present": bool(rows)
        and all(row["all_witnesses_present"] for row in rows),
    }


def retrieval_summary(
    events: Sequence[Mapping[str, Any]],
    expected: set[str],
    facts: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Measure recorded retrievals and annotated source coverage for one attempt.

    The initial wave contains requests dispatched before the first retrieval
    completed. This operational definition uses broker timestamps, not an
    inference about hidden model turns. Source-ID coverage does not establish
    that the returned excerpts contain every necessary fact.

    Args:
        events: Authenticated broker events for one CLI command.
        expected: Reference source IDs; alternatives remain valid for scoring.
        facts: Optional frozen annotated quotations for exact-evidence coverage.

    Returns:
        Completed search counts, query timings, and first-wave/total coverage.
    """
    dispatched = {
        row["dispatch_id"]: row
        for row in events
        if row["operation"] == "retrieve" and row["phase"] == "dispatch"
    }
    completed = [
        row
        for row in events
        if row["operation"] == "retrieve" and row["phase"] == "completed"
    ]
    first_completion = min((row["time"] for row in completed), default=float("inf"))
    initial = {
        identity
        for identity, row in dispatched.items()
        if row["time"] < first_completion
    }
    first_ids = {
        passage["doc_id"]
        for row in completed
        if row["dispatch_id"] in initial
        for passage in row.get("passages", [])
    }
    all_ids = {
        passage["doc_id"] for row in completed for passage in row.get("passages", [])
    }
    searches = [
        {
            "query": row["payload"]["query"],
            "method": row["payload"]["retrieval_method"],
            "seconds": row["time"] - dispatched[row["dispatch_id"]]["time"],
            "document_ids": sorted(
                {item["doc_id"] for item in row.get("passages", [])}
            ),
        }
        for row in completed
        if row["dispatch_id"] in dispatched
    ]
    result = {
        "completed_retrievals": len(completed),
        "initial_wave_requests": len(initial),
        "initial_wave_expected_documents": sorted(first_ids & expected),
        "initial_wave_covers_reference_ids": bool(expected) and expected <= first_ids,
        "all_expected_documents": sorted(all_ids & expected),
        "unretrieved_reference_ids": sorted(expected - all_ids),
        "searches": searches,
    }
    if facts is not None:
        result["initial_wave_witnesses"] = witness_coverage(
            [
                passage
                for row in completed
                if row["dispatch_id"] in initial
                for passage in row.get("passages", [])
            ],
            facts,
        )
        result["all_retrieval_witnesses"] = witness_coverage(
            [passage for row in completed for passage in row.get("passages", [])], facts
        )
    return result


def source_ablation(record: Mapping[str, Any]) -> dict[str, Any]:
    """Report the reviewed ledger's fact and transition dependencies per source.

    Args:
        record: Frozen private author record with exact quotations and necessity
            explanations. This function never changes admission or grading.

    Returns:
        Structural removal witnesses and sole-source fact availability. These
        are ledger checks, not proof that unannotated alternatives do not exist.
    """
    draft = record["draft"]
    facts = draft["facts"]
    identities = {row["doc_id"] for row in draft["necessary_sources"]}
    return {
        "limitations": "Evidence mappings identify reviewed support. They do not prove corpus-wide absence of alternative support.",
        "source_removals": [
            {
                **row,
                "facts_with_no_remaining_annotated_source": [
                    index
                    for index, fact in enumerate(facts)
                    if {item["doc_id"] for item in fact["evidence"]} == {row["doc_id"]}
                ],
            }
            for row in draft["necessary_sources"]
        ],
        "single_source_annotated_fact_counts": {
            identity: sum(
                bool(fact["evidence"])
                and {item["doc_id"] for item in fact["evidence"]} <= {identity}
                for fact in facts
            )
            for identity in sorted(identities)
        },
    }


def summarize(
    run: Path,
    implementation: str,
    ledger: Path | None,
    judgments_directory: Path | None = None,
) -> dict[str, Any]:
    """Join immutable cases, completed judgments, and protected dispatch traces.

    Args:
        run: Finished controller directory containing cases, generation, judges,
            timing events, and the dispatch archive.
        implementation: oracle or opus, selecting the phase artifact names.
        ledger: Optional frozen author ledger for the new question set.
        judgments_directory: Explicit completed recovery report, or None for the
            first judgment pass. Recovery provenance stays in the returned report.

    Returns:
        Report with per-question scores, missing facts, source coverage, and
        explicit infrastructure/contract limitations. No files are modified.
    """
    cases = json.loads((run / "cases.json").read_text())
    phase = json.loads((run / f"{implementation}-questions.json").read_text())
    judged = judgments_directory or run / "judged"
    judgments = json.loads((judged / "judgments.json").read_text())
    quality = json.loads((judged / "report.json").read_text())
    by_id = {row["question_id"]: row for row in judgments["results"]}
    attempts: dict[str, list[list[dict[str, Any]]]] = {}
    with tarfile.open(run / f"{implementation}-questions-dispatches.tar.gz") as archive:
        for member in archive.getmembers():
            stream = archive.extractfile(member)
            if stream is None:
                continue
            events = json.load(stream)["events"]
            starts = [
                row
                for row in events
                if row["operation"] == "generate"
                and row["phase"] == "dispatch"
                and row["time"] >= phase["started"]
            ]
            for start in starts:
                attempts.setdefault(start["query"], []).append(events)
    duration_rows = [
        json.loads(line)
        for line in (run / "generation-events.jsonl").read_text().splitlines()
    ]
    durations = {row["cli_question_id"]: row["elapsed_sec"] for row in duration_rows}
    author = (
        {row["question_id"]: row for row in json.loads(ledger.read_text())}
        if ledger
        else {}
    )
    questions = []
    for index, case in enumerate(cases):
        judged = by_id.get(case["question_id"])
        failed_facts = []
        for call in (judged or {}).get("model_calls", []):
            output = call.get("output")
            if (
                call.get("kind") == "fact"
                and isinstance(output, dict)
                and output.get("verdict") == "no"
            ):
                failed_facts.append({"fact": call.get("statement"), "decision": output})
        record = {
            "question_id": case["question_id"],
            "seconds": durations.get(index),
            "api_excluded": judged is None,
            "answer_correct": (judged or {}).get("answer_correct"),
            "completeness_percent": (judged or {}).get("completeness_pct"),
            "citation_error": (judged or {}).get("citation_error"),
            "input_error": (judged or {}).get("input_error"),
            "failed_facts": failed_facts,
            "attempts": [
                retrieval_summary(
                    events,
                    set(case["expected_doc_ids"]),
                    author[case["question_id"]]["draft"]["facts"]
                    if case["question_id"] in author
                    else None,
                )
                for events in attempts.get(case["question"], [])
            ],
        }
        if case["question_id"] in author:
            record["source_ablation"] = source_ablation(author[case["question_id"]])
        questions.append(record)
    elapsed = list(durations.values())
    return {
        "implementation": implementation,
        "quality_report": quality,
        "generation_wall_seconds": phase["finished"] - phase["started"],
        "question_seconds_median": statistics.median(elapsed) if elapsed else None,
        "question_seconds_max": max(elapsed, default=None),
        "application_sha256": phase.get("application_sha256"),
        "questions": questions,
        "limitations": [
            "Raw quality excludes functional contract gating.",
            "Candidate formatting/citation errors remain visible separately; do not describe them as hard retrieval.",
            "Initial-wave source-ID coverage does not establish complete fact coverage.",
            "Exact witness coverage can establish that annotated excerpts were returned; missing excerpts do not rule out equivalent supporting passages.",
            "Source ablations are reviewed evidence mappings, not exhaustive alternative-source searches.",
        ],
    }


def main() -> None:
    """Write a private diagnostic report after a declared solver run completes."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--implementation", choices=["oracle", "opus"], required=True)
    parser.add_argument("--ledger", type=Path)
    parser.add_argument("--judgments", type=Path)
    args = parser.parse_args()
    report = summarize(args.run, args.implementation, args.ledger, args.judgments)
    (args.run / "comparison.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
