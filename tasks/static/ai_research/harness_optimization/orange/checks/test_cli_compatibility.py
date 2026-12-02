"""Exercise CLI observation without imposing a Python startup convention."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from verifier.application.cli_contract import controlled_main
from verifier.application.client import ApplicationClient
from verifier.application.dispatches import validate_cli_dispatches
from verifier.checks.test_cli import test_cli_question_files as check_question_files
from verifier.checks.test_cli import test_cli_stdin as check_stdin
from verifier.checks.test_cli import test_required_call_paths as check_call_paths
from verifier.contracts import CandidateFailure, VerificationContext


def test_cli_preserves_additional_exports(context: VerificationContext) -> None:
    """Accept a CLI that imports additional public module exports.

    Args:
        context: Valid application using the actual subprocess launcher.
    """
    main = context.app.root / "main.py"
    main.write_text(main.read_text() + '\n\nCLI_LABEL = "orange"\n')
    cli = context.app.root / "cli.py"
    cli.write_text(
        cli.read_text().replace(
            "from main import IngestEvent, generate, ingest",
            'from main import CLI_LABEL, GeneratedAnswer, IngestEvent, generate, ingest\nassert CLI_LABEL == "orange"',
        )
    )
    original = main.read_bytes()
    check_call_paths(context)
    assert main.read_bytes() == original


def test_fixture_restores_source_after_failure(tmp_path: Path) -> None:
    """Restore exact submitted source even when the CLI check raises.

    Args:
        tmp_path: Isolated workspace for file replacement without model calls.
    """
    source = tmp_path / "main.py"
    source.write_text("# original\n")
    with (
        pytest.raises(RuntimeError, match="controlled"),
        controlled_main(ApplicationClient(tmp_path)),
    ):
        assert source.read_text().startswith("# original\n")
        raise RuntimeError("controlled")
    assert source.read_text() == "# original\n"


def test_fixture_does_not_follow_main_symlink(tmp_path: Path) -> None:
    """Reject redirected public modules before a root-owned check writes anything.

    Args:
        tmp_path: Workspace and separate protected-file stand-in.
    """
    target = tmp_path / "protected.py"
    target.write_text("# protected\n")
    app = tmp_path / "app"
    app.mkdir()
    (app / "main.py").symlink_to(target)
    with (
        pytest.raises(CandidateFailure, match="regular file"),
        controlled_main(ApplicationClient(app)),
    ):
        raise AssertionError("Symlink should not be entered")
    assert target.read_text() == "# protected\n"


def generate_event(citations: list[dict[str, object]]) -> dict[str, object]:
    """Build the record the runtime keeps for one completed generate call.

    Args:
        citations: Citation objects as the application's models serialize them.

    Returns:
        A completed generate event for the question "Who owns the release?".
    """
    return {
        "phase": "completed",
        "operation": "generate",
        "query": "Who owns the release?",
        "value": {"answer": "Ada owns it.", "citations": citations, "confidence": 0.9},
    }


def answer_output(citations: list[dict[str, object]]) -> str:
    """Build CLI stdout holding one answer record for the same question.

    Args:
        citations: Citation objects as the CLI prints them.

    Returns:
        JSON array text in the documented answer format.
    """
    return json.dumps(
        [
            {
                "question_id": 0,
                "question": "Who owns the release?",
                "answer": "Ada owns it.",
                "citations": citations,
            }
        ]
    )


@pytest.mark.parametrize(
    "printed",
    [
        [{"doc_id": "dsid_1", "quote": "Ada owns the release."}],
        [
            {
                "doc_id": "dsid_1",
                "quote": "Ada owns the release.",
                "score": 0.7,
                "title": "Release plan",
            }
        ],
        [{"doc_id": "dsid_1", "quote": "Ada owns the release.", "rank": 1}],
    ],
)
def test_models_with_added_fields_pass_the_cli_check(
    tmp_path: Path, printed: list[dict[str, object]]
) -> None:
    """Accept added Passage and GeneratedAnswer fields, printed or left out.

    Args:
        tmp_path: Empty workspace; the answer is read from stdout, not a file.
        printed: CLI citations with only the required fields, with the model's
            added fields, or with a field the model does not have.
    """
    recorded = [
        {
            "doc_id": "dsid_1",
            "quote": "Ada owns the release.",
            "score": 0.7,
            "title": "Release plan",
        }
    ]
    result = SimpleNamespace(
        observations=[generate_event(recorded)], stdout=answer_output(printed)
    )
    validate_cli_dispatches(ApplicationClient(tmp_path), ["answer"], result)


@pytest.mark.parametrize(
    "printed",
    [
        [{"doc_id": "dsid_2", "quote": "Ada owns the release."}],
        [{"doc_id": "dsid_1", "quote": "Someone else owns the release."}],
        [{"doc_id": "dsid_1"}],
        [],
    ],
)
def test_changed_required_citation_fields_still_fail(
    tmp_path: Path, printed: list[dict[str, object]]
) -> None:
    """Reject a CLI whose doc_id or quote differs from the generate result.

    Args:
        tmp_path: Empty workspace; the answer is read from stdout, not a file.
        printed: CLI citations with a changed, missing, or dropped required field.
    """
    recorded = [{"doc_id": "dsid_1", "quote": "Ada owns the release.", "score": 0.7}]
    result = SimpleNamespace(
        observations=[generate_event(recorded)], stdout=answer_output(printed)
    )
    with pytest.raises(CandidateFailure, match="brokered generate results"):
        validate_cli_dispatches(ApplicationClient(tmp_path), ["answer"], result)


def test_application_with_added_model_fields_passes_the_cli_checks(
    context: VerificationContext,
) -> None:
    """Run the real CLI checks on models with added fields the CLI does not print.

    Args:
        context: Valid application, changed so Passage and GeneratedAnswer each
            carry an added field while the CLI prints the documented fields only.
    """
    main = context.app.root / "main.py"
    source = main.read_text()
    quote = '    quote: str = Field(description="Supporting text from the document\'s title or content.")\n'
    citations = '    citations: list[Passage] = Field(\n        description="Source passages supporting the answer."\n    )\n'
    assert source.count(quote) == 1 and source.count(citations) == 1
    main.write_text(
        source.replace(quote, quote + "    score: float = 0.5\n").replace(
            citations, citations + '    note: str = "added"\n'
        )
    )
    cli = context.app.root / "cli.py"
    printed = '                **asyncio.run(generate(row["question"])).model_dump(mode="json"),\n'
    assert cli.read_text().count(printed) == 1
    cli.write_text(
        cli.read_text().replace(
            printed,
            '                **(lambda value: {"answer": value.answer, "citations": [\n'
            '                    {"doc_id": item.doc_id, "quote": item.quote} for item in value.citations\n'
            '                ]})(asyncio.run(generate(row["question"]))),\n',
        )
    )
    check_call_paths(context)
    check_question_files(context)
    check_stdin(context)
