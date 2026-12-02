"""Controlled application and judge tests; these do not establish dataset accuracy."""

from __future__ import annotations

import ast
import importlib
import json
import pkgutil
import shutil
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
from task_paths import TASK_ROOT
from verifier import checks as requirement_package
from verifier import runner as verifier
from verifier.application.client import ApplicationClient
from verifier.checks import test_accuracy as accuracy
from verifier.checks import (
    test_cli as cli,
)
from verifier.checks import (
    test_progress as progress,
)
from verifier.config import (
    load_generation_config,
    load_ingestion_timeout,
    load_scoring_config,
)
from verifier.contracts import (
    CandidateFailure,
    CheckResult,
    EvaluationError,
    HeldOutCase,
    Judge,
    RegisteredCheck,
    VerificationContext,
)
from verifier.inputs import load_inputs
from verifier.reporting import write_report


class ExactJudge(Judge):
    """Controlled upstream-compatible ratings; never a semantic baseline."""

    def evaluate(self, case: HeldOutCase, answer: dict[str, Any]) -> dict[str, Any]:
        """Return deterministic Onyx metrics for a fixture answer.

        Args:
            case: Synthetic question and reference.
            answer: Validated CLI output or an empty missing-answer record.

        Returns:
            Full or zero quality with native metric keys.
        """
        correct = str(case.reference) in answer.get("answer", "")
        return {
            "question_id": case.question_id,
            "question_type": case.question_type,
            "corrected": False,
            "answer_correct": correct,
            "correctness_reasoning": "Controlled fixture decision",
            "completeness_pct": 100.0 if correct else 0.0,
            "document_recall_pct": None,
            "invalid_extra_docs": None,
        }


@pytest.fixture
def context(tmp_path: Path, chroma_endpoint: dict[str, str]) -> VerificationContext:
    """Create an isolated fixture application, its dev artifacts, and two cases.

    Args:
        tmp_path: Pytest-managed temporary workspace.
        chroma_endpoint: Fresh real HTTP service supplied by the fixture.

    Returns:
        A local context with no production credentials or private dataset content.
    """
    app = tmp_path / "app"
    shutil.copytree(
        Path(__file__).parent / "fixtures",
        app,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    launcher = app / "orange"
    launcher.write_text(f"#!{sys.executable}\nfrom cli import main\nmain()\n")
    launcher.chmod(0o755)
    development = app / "dev/v1"
    development.mkdir(parents=True)
    (app / "dev/PROGRESS.MD").write_text("Started the fixture.")
    document = {
        "doc_id": "dev",
        "source_type": "document",
        "title": "Development",
        "content": "Development release is Friday.",
    }
    question = {
        "question_id": 0,
        "question": "When is the release?",
        "reference_answer": document["content"],
    }
    (development / "corpus.json").write_text(json.dumps([document]) + "\n")
    (development / "questions.json").write_text(json.dumps([question]) + "\n")
    (development / "answers.json").write_text(
        json.dumps(
            [
                {
                    "question_id": 0,
                    "question": question["question"],
                    "answer": document["content"],
                    "citations": [{"doc_id": "dev", "quote": document["content"]}],
                }
            ]
        )
    )
    (development / "report.md").write_text(
        "Exact comparison with the reference. One of one passed.\n"
    )
    corpus = tmp_path / "private-corpus.json"
    rows = [
        {
            "doc_id": f"private-{index}",
            "source_type": "document",
            "title": f"release-{index}",
            "content": f"Release {index} is Friday.",
        }
        for index in range(2)
    ]
    corpus.write_text(json.dumps(rows))
    cases = tuple(
        HeldOutCase(f"q{index}", row["title"], row["content"], (row,))
        for index, row in enumerate(rows)
    )
    output = tmp_path / "logs"
    output.mkdir()
    settings = tomllib.loads((TASK_ROOT / "task.toml").read_text())["verifier"]["env"]
    return VerificationContext(
        ApplicationClient(app),
        corpus,
        cases,
        ExactJudge(),
        output,
        load_scoring_config(settings),
        load_generation_config(settings),
        load_ingestion_timeout(settings),
    )


def test_working_fixture_passes_all_registered_checks(
    context: VerificationContext,
) -> None:
    """Exercise the whole verifier with a deterministic conforming application.

    Args:
        context: Fresh application and exact-reference judge fixture.
    """
    result = verifier.verify(context)
    assert result.passed, [
        (check.requirement, check.explanation)
        for check in result.checks
        if check.status != "passed"
    ]
    assert len(result.checks) == len(verifier.CHECKS)
    assert result.metrics["accuracy_percent"] == 100


@pytest.mark.parametrize(
    "filename,before,after,failed_requirement",
    [
        (
            "main.py",
            "Path to the JSON corpus file.",
            "Path to a JSON corpus file.",
            "interfaces",
        ),
        ("cli.py", "parser.print_help()", 'print("Orange")', "cli_help"),
    ],
)
def test_compliance_failure_does_not_skip_behavior(
    context: VerificationContext,
    filename: str,
    before: str,
    after: str,
    failed_requirement: str,
) -> None:
    """Run the full registry after changing only metadata or help text.

    Args:
        context: Working application with controlled perfect quality judgments.
        filename: Fixture file containing the isolated compliance defect.
        before: Exact source fragment to replace.
        after: Replacement that preserves executable application behavior.
        failed_requirement: The sole check that should lose contract credit.
    """
    path = context.app.root / filename
    source = path.read_text()
    assert before in source
    path.write_text(source.replace(before, after))

    result = verifier.verify(context)

    assert not result.passed
    assert len(result.checks) == len(verifier.CHECKS)
    assert {check.requirement: check.status for check in result.checks} == {
        check.name: "failed" if check.name == failed_requirement else "passed"
        for check in verifier.CHECKS
    }
    assert result.metrics["combined_correctness_completeness_score"] == 100.0
    functional_count = sum(
        check.requirement != "holdout_accuracy" for check in result.checks
    )
    expected_fraction = (functional_count - 1) / functional_count
    assert result.metrics["functional_fraction"] == pytest.approx(expected_fraction)
    assert result.metrics["raw_onyx_reward"] == 1.0
    assert result.metrics["reward"] == 0.0


def test_missing_cli_does_not_skip_executable_api_checks(
    context: VerificationContext,
) -> None:
    """Report command launch failures while still exercising the importable API.

    Args:
        context: Working application whose CLI executable will be removed.
    """
    (context.app.root / "orange").unlink()

    result = verifier.verify(context)

    outcomes = {check.requirement: check.status for check in result.checks}
    assert len(outcomes) == len(verifier.CHECKS)
    assert "skipped" not in outcomes.values()
    for requirement in ("interfaces", "ingestion_and_persistence", "progress_file"):
        assert outcomes[requirement] == "passed"
    for requirement in (
        "holdout_accuracy",
        "cli_help",
        "duplicate_documents",
        "cli_stdin",
    ):
        assert outcomes[requirement] == "failed"
    assert not result.passed


def test_application_uses_runtime_instead_of_judge_interpreter(
    context: VerificationContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Select the application runtime in a container, retaining submitted venv precedence.

    Args:
        context: Local application adapter.
        monkeypatch: Simulate the preinstalled container runtime path.
    """
    original = Path.exists

    def exists(path: Path) -> bool:
        """Expose the container runtime without modifying the local filesystem.

        Args:
            path: Candidate path queried by the adapter.

        Returns:
            True for the container runtime or any existing local path.
        """
        return str(path) in {
            "/opt/application/bin/python",
            "/opt/runtime/bin/python",
        } or original(path)

    monkeypatch.setattr(Path, "exists", exists)
    assert context.app.python() == "/opt/application/bin/python"
    assert context.app.environment["PATH"].split(":")[1:3] == [
        "/opt/application/bin",
        "/opt/runtime/bin",
    ]
    submitted = context.app.root / ".venv/bin/python"
    submitted.parent.mkdir(parents=True)
    submitted.touch()
    assert context.app.python() == str(submitted)


def test_every_requirement_function_is_registered() -> None:
    """Prevent a defined acceptance check from silently escaping orchestration."""
    modules = [
        importlib.import_module(info.name)
        for info in pkgutil.iter_modules(
            requirement_package.__path__, requirement_package.__name__ + "."
        )
        if info.name.rsplit(".", 1)[-1].startswith("test_")
    ]
    defined = {
        value
        for module in modules
        for name, value in vars(module).items()
        if name.startswith("test_")
        and callable(value)
        and value.__module__ == module.__name__
    }
    registered = {check.function for check in verifier.CHECKS}
    assert registered == defined
    seen: set[str] = set()
    for check in verifier.CHECKS:
        assert check.name not in seen
        assert set(check.requires) <= seen
        seen.add(check.name)


@pytest.mark.parametrize(
    "before,after,check",
    [
        ('if row["doc_id"] not in existing:', "if True:", "duplicate_documents"),
        ("if event.refresh:", "if False:", "refresh_replaces_index"),
        (
            'evidence = await retrieve(query, "hybrid")',
            "evidence = RetrievedItem(passages=[])",
            "required_call_paths",
        ),
        ("query: str, retrieval_method: RetrievalMethod", "query: str", "interfaces"),
        (
            "from pydantic import BaseModel, Field",
            "from typing import TypedDict as BaseModel\nfrom pydantic import Field",
            "interfaces",
        ),
    ],
)
def test_targeted_broken_applications_are_rejected(
    context: VerificationContext, before: str, after: str, check: str
) -> None:
    """Exercise ingestion and contract regressions through the public boundary.

    Args:
        context: Fresh fixture application.
        before: Known source fragment to mutate.
        after: Broken replacement behavior.
        check: Requirement expected to reject the mutation.
    """
    path = context.app.root / "main.py"
    assert before in path.read_text()
    modified = path.read_text().replace(before, after)
    if check == "duplicate_documents":
        modified = modified.replace("collection.add(", "collection.upsert(")
    path.write_text(modified)
    function = next(item.function for item in verifier.CHECKS if item.name == check)
    with pytest.raises(CandidateFailure):
        function(context)


@pytest.mark.parametrize(
    "operation,model", [("retrieve", "RetrievedItem"), ("generate", "GeneratedAnswer")]
)
def test_plain_dictionary_returns_are_rejected(
    context: VerificationContext, operation: str, model: str
) -> None:
    """Reject correctly shaped dictionaries where the API promises model instances.

    Args:
        context: Fixture app with valid Pydantic annotations.
        operation: Public function whose return value is changed to a dictionary.
        model: Model constructor identifying the fixture's return statement.
    """
    corpus = context.app.write_json(
        "model-returns.json", json.loads(context.corpus_path.read_text())
    )
    context.app.probe("ingest", {"corpus_path": str(corpus), "refresh": True})
    path = context.app.root / "main.py"
    source = path.read_text()
    function_node = next(
        node
        for node in ast.parse(source).body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == operation
    )
    expressions = [
        ast.get_source_segment(source, node.value)
        for node in ast.walk(function_node)
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Call)
    ]
    for expression in expressions:
        if expression.startswith(model + "("):
            source = source.replace(
                expression, expression + '.model_dump(mode="json")', 1
            )
    path.write_text(source)
    with pytest.raises(CandidateFailure, match="must return"):
        context.app.probe(operation, "release-0")


def test_missing_answers_use_the_full_denominator(context: VerificationContext) -> None:
    """Confirm an omitted answer contributes zero instead of shrinking the mean.

    Args:
        context: Two-case fixture with one answer removed by a CLI regression.
    """
    path = context.app.root / "cli.py"
    path.write_text(
        path.read_text().replace(
            "if args.output:",
            "answers = [row for row in answers if row['question_id'] == 0]\n        if args.output:",
        )
    )
    result = accuracy.test_holdout_accuracy(context)
    assert result.status == "failed"
    assert result.metrics["accuracy_percent"] == 50
    assert result.metrics["missing_answers"] == 1


def test_duplicate_answer_ids_are_rejected() -> None:
    """Reject duplicate CLI identities without losing unrelated valid records."""
    from verifier.checks.accuracy_inputs import validate_accuracy_answers

    row = {"question_id": 0, "question": "q", "answer": "a", "citations": []}
    result = validate_accuracy_answers([row, row], {0: "q"})
    assert 0 in result.errors and not result.records


def test_independent_checks_continue_and_dependencies_skip(
    context: VerificationContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ensure candidate failure does not silently truncate the check registry.

    Args:
        context: Local fixture context.
        monkeypatch: Temporary registry replacement.
    """

    def fail(ctx: VerificationContext) -> CheckResult:
        """Raise a controlled candidate failure.

        Args:
            ctx: Unused local context.

        Raises:
            CandidateFailure: Always, to test orchestration.
        """
        raise CandidateFailure("controlled failure")

    monkeypatch.setattr(
        verifier,
        "CHECKS",
        (
            RegisteredCheck("broken", fail),
            RegisteredCheck("dependent", fail, ("broken",)),
            RegisteredCheck("cli_help", cli.test_cli_help),
        ),
    )
    result = verifier.verify(context)
    assert [check.status for check in result.checks] == ["failed", "skipped", "passed"]


def test_judge_failure_keeps_diagnostics_and_removes_rewards(
    context: VerificationContext,
) -> None:
    """Keep completed grades but suppress rewards when any provider call fails.

    Args:
        context: Controlled application with two private fixture questions.
    """

    class FailingJudge(ExactJudge):
        """Fail only the second question."""

        def evaluate(self, case: HeldOutCase, answer: dict[str, Any]) -> dict[str, Any]:
            """Grade one fixture or simulate a provider outage.

            Args:
                case: Synthetic question.
                answer: Actual CLI record.

            Returns:
                Native fixture metrics for the first case.

            Raises:
                EvaluationError: On the second question.
            """
            if case.question_id == "q1":
                raise EvaluationError("Controlled outage")
            return super().evaluate(case, answer)

    context.judge = FailingJudge()
    for name in ("reward.json", "reward.txt"):
        (context.output_dir / name).write_text("1")
    with pytest.raises(EvaluationError):
        verifier.verify(context)
    write_report(context.output_dir, context, None, "Controlled outage")
    diagnostics = json.loads((context.output_dir / "judgments.json").read_text())
    assert len(diagnostics["results"]) == 1 and len(diagnostics["errors"]) == 1
    assert not (context.output_dir / "reward.json").exists()
    assert not (context.output_dir / "reward.txt").exists()


def test_candidate_does_not_inherit_judge_credentials(
    context: VerificationContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the subprocess environment omits a parent-only judge credential.

    Args:
        context: Local application execution boundary.
        monkeypatch: Synthetic parent environment variable.
    """
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-judge-only-value")
    monkeypatch.setenv("ORANGE_JUDGE_API_KEY", "synthetic-judge-only-value")
    result = context.app.run(
        [
            sys.executable,
            "-c",
            "import os; print(os.getenv('OPENAI_API_KEY', 'absent'))",
        ]
    )
    assert result.stdout.strip() == "absent"
    result = context.app.run(
        [
            sys.executable,
            "-c",
            "import os; print(os.getenv('ORANGE_JUDGE_API_KEY', 'absent'))",
        ]
    )
    assert result.stdout.strip() == "absent"


def test_escaping_artifact_is_rejected(
    context: VerificationContext, tmp_path: Path
) -> None:
    """Ensure a submitted symlink cannot cause root to read a private reference.

    Args:
        context: Candidate workspace adapter.
        tmp_path: Parent directory outside the candidate workspace.
    """
    private = tmp_path / "secret.json"
    private.write_text('{"private":true}')
    link = context.app.root / "leak.json"
    link.symlink_to(private)
    with pytest.raises(CandidateFailure):
        context.app.read_json(link)


def test_prepared_sample_and_disjoint_questions() -> None:
    """Check the real 4% corpus and ensure every public question has its evidence."""
    private = TASK_ROOT / "tests/private"
    if not (private / "manifest.json").is_file():
        pytest.skip("Prepare the pinned Onyx corpus first")
    _, cases, manifest = load_inputs(private)
    sample = json.loads((TASK_ROOT / "environment/data/corpus.json").read_text())
    public = json.loads(
        (TASK_ROOT / "environment/resources/examples/references.json").read_text()
    )
    source = json.loads((TASK_ROOT / "scripts/public_cases.json").read_text())
    ids = {row["doc_id"] for row in sample}
    assert (
        len(sample)
        == len(ids)
        == int(manifest["corpus_records"] * manifest["sample_fraction"])
    )
    from verifier.dataset import QUESTION_COUNT

    assert len(cases) == QUESTION_COUNT and len(public) == 50
    assert len(source) == 50
    assert not {case.question_id for case in cases} & {
        row["question_id"] for row in source
    }
    assert {identity for row in public for identity in row["supporting_doc_ids"]} <= ids


@pytest.mark.parametrize("check", ["cli_stdin", "cli_question_files"])
def test_line_delimited_answer_output_is_rejected(
    context: VerificationContext, check: str
) -> None:
    """Reject separate JSON objects where the CLI promises one JSON array.

    Args:
        context: Conforming application fixture whose stdout is mutated.
        check: Requirement exercising stdin or file-based question input.
    """
    path = context.app.root / "cli.py"
    path.write_text(
        path.read_text().replace(
            "print(json.dumps(answers))",
            "print('\\n'.join(json.dumps(answer) for answer in answers))",
        )
    )
    function = next(item.function for item in verifier.CHECKS if item.name == check)
    with pytest.raises(CandidateFailure, match="one JSON array"):
        function(context)


def test_only_progress_file_is_required(context: VerificationContext) -> None:
    """Accept a nonempty progress file without inspecting the development dataset.

    Args:
        context: Application with a development directory.
    """
    root = context.app.root / "dev"
    shutil.rmtree(root)
    root.mkdir()
    (root / "PROGRESS.MD").write_text("Started.")
    assert progress.test_progress_file(context).status == "passed"
    (root / "PROGRESS.MD").write_text("")
    with pytest.raises(CandidateFailure):
        progress.test_progress_file(context)
    (root / "PROGRESS.MD").unlink()
    with pytest.raises(CandidateFailure):
        progress.test_progress_file(context)
