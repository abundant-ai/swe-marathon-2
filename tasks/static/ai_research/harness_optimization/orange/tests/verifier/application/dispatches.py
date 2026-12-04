"""Compare CLI artifacts with broker-owned completions, never claimed traces."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from verifier.contracts import CandidateFailure

if TYPE_CHECKING:
    from verifier.application.client import ApplicationClient
    from verifier.application.process import CommandResult


def required_fields(
    question: object, answer: object, citations: Sequence[dict[str, object]]
) -> str:
    """Reduce one answer to the fields the CLI format requires, for comparison.

    Args:
        question: Question text the answer belongs to.
        answer: Answer text.
        citations: Citation objects, which can carry fields the application added.

    Returns:
        Canonical JSON of the question, answer, and each citation's doc_id and
        quote in their original order. Added fields are left out, so a CLI can
        print them or omit them.

    Raises:
        KeyError: A citation has no doc_id or quote.
        TypeError: Citations are not a sequence of objects.
    """
    return json.dumps(
        {
            "question": question,
            "answer": answer,
            "citations": [
                {"doc_id": item["doc_id"], "quote": item["quote"]} for item in citations
            ],
        },
        sort_keys=True,
    )


def validate_cli_dispatches(
    app: ApplicationClient, args: Sequence[str], result: CommandResult
) -> None:
    """Require successful command outputs to come from their dispatched handlers.

    Args:
        app: Root-owned application adapter used to safely read answer artifacts.
        args: Command-line arguments following the executable.
        result: Captured output and protected broker records for this CLI process.

    Raises:
        CandidateFailure: A command skips its handler, changes arguments, or
            serializes an answer other than a completed generation result. Only
            the required fields are compared; fields added to the models are free.
    """
    completed = [
        event for event in result.observations if event["phase"] == "completed"
    ]
    if args and args[0] == "ingest":
        expected = Path(args[args.index("--path") + 1]).resolve()
        matches = [
            event
            for event in completed
            if event["operation"] == "ingest"
            and Path(event["payload"]["corpus_path"]).resolve() == expected
            and event["payload"]["refresh"] == ("--refresh" in args)
        ]
        if len(matches) != 1:
            raise CandidateFailure(
                "CLI ingest must dispatch the supplied corpus and refresh flag"
            )
    if not args or args[0] != "answer":
        return
    try:
        rows = (
            app.read_json(Path(args[args.index("--output") + 1]))
            if "--output" in args
            else json.loads(result.stdout)
        )
        observed = Counter(
            required_fields(
                event["query"], event["value"]["answer"], event["value"]["citations"]
            )
            for event in completed
            if event["operation"] == "generate"
        )
        serialized = Counter(
            required_fields(row["question"], row["answer"], row["citations"])
            for row in rows
        )
        if not observed or observed != serialized:
            raise ValueError("Answer records do not match completed generate results")
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        raise CandidateFailure(
            f"CLI must serialize its brokered generate results: {exc}"
        ) from exc
