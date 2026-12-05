"""Cli acceptance checks."""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from pathlib import Path

from verifier.application.cli_contract import controlled_main, substituted_cli
from verifier.checks.support import answer_records, fixture_document, passed, require
from verifier.contracts import CandidateFailure, CheckResult, VerificationContext

__test__ = False


def test_cli_help(context: VerificationContext) -> CheckResult:
    """Check the executable exposes useful help for the public commands.

    Args:
        context: Submitted workspace and subprocess adapter.

    Returns:
        Help command outcome.
    """
    result = context.app.cli("help")
    require(
        all(word in result.stdout.lower() for word in ("ingest", "answer")),
        "Help must describe ingest and answer",
    )
    return passed("cli_help", "orange help describes ingestion and answering")


def test_answer_before_ingestion(context: VerificationContext) -> CheckResult:
    """Check answering fails when the persisted index is absent.

    Args:
        context: Fresh verifier copy; transferred index state is removed.

    Returns:
        Observed failure before ingestion.
    """
    context.app.clear_state()
    result = context.app.cli(
        "answer",
        stdin=json.dumps([{"question_id": 0, "question": "Who owns the launch?"}]),
        timeout=context.generation.timeout_sec,
        require_success=False,
    )
    require(result.code != 0, "Answering without an index must fail")
    return passed("answer_before_ingestion", "No-index answering exits unsuccessfully")


def program_name_normalized(text: str, root: Path) -> str:
    """Replace the program name so two launches of one CLI compare equal.

    Args:
        text: Help output from either launch.
        root: Application directory holding cli.py and orange.

    Returns:
        The text with every spelling of either program name replaced by orange.
        Argument parsers print the name they were started under, such as
        usage: cli.py.
    """
    for name in (str(root / "cli.py"), str(root / "orange"), "cli.py"):
        text = text.replace(name, "orange")
    return text


def test_cli_file(context: VerificationContext) -> CheckResult:
    """Check that python3 /app/cli.py works the same as /app/orange.

    Both launches must print the same help, apart from the program name, and
    answering through cli.py must fail before ingestion as orange must. The
    interpreter is the application's own, which python3 resolves to there.

    Args:
        context: Submitted workspace and subprocess adapter.

    Returns:
        Evidence that cli.py works as the CLI when run on its own.
    """
    source = context.app.root / "cli.py"
    require(source.is_file(), "Put the CLI in /app/cli.py")
    direct = [context.app.python(), str(source)]
    by_cli = context.app.run([*direct, "help"], require_success=False)
    by_orange = context.app.run(
        [str(context.app.root / "orange"), "help"], require_success=False
    )
    require(by_cli.code == 0, "python3 /app/cli.py help must succeed")
    require(by_orange.code == 0, "/app/orange help must succeed")
    require(
        program_name_normalized(by_cli.stdout, context.app.root)
        == program_name_normalized(by_orange.stdout, context.app.root),
        "python3 /app/cli.py help must print the same help as /app/orange help",
    )
    context.app.clear_state()
    unindexed = context.app.run(
        [*direct, "answer"],
        stdin=json.dumps([{"question_id": 0, "question": "Who owns the launch?"}]),
        timeout=context.generation.timeout_sec,
        require_success=False,
    )
    require(
        unindexed.code != 0,
        "python3 /app/cli.py answer must fail without an index, as orange does",
    )
    return passed("cli_file", "python3 /app/cli.py works the same as /app/orange")


def entry_stand_in(nonce: str, marker_directory: Path) -> bytes:
    """Build the file that briefly replaces cli.py in the entry-point check.

    Args:
        nonce: Secret drawn for this check only.
        marker_directory: Directory the candidate's processes can write.

    Returns:
        Source that prints SHA-256 of the nonce, leaves a marker file named after
        it, and exits 0. The digest exists only if this file is executed.
    """
    return (
        "#!/usr/bin/env python3\n"
        "import hashlib, os, sys\n"
        f"digest = hashlib.sha256({nonce!r}.encode()).hexdigest()\n"
        "print(digest, flush=True)\n"
        "print(digest, file=sys.stderr, flush=True)\n"
        "try:\n"
        f"    open(os.path.join({str(marker_directory)!r}, 'cli-' + digest), 'w').close()\n"
        "except OSError:\n"
        "    pass\n"
        "raise SystemExit(0)\n"
    ).encode()


def test_cli_entry_point(context: VerificationContext) -> CheckResult:
    """Check that /app/orange executes /app/cli.py for every public command.

    cli.py is replaced by a stand-in that computes SHA-256 of a fresh secret,
    then orange runs help, ingest and answer. The digest reaches the output or
    the marker directory only if the stand-in ran; reading or copying the file
    yields the secret, never its digest. The submitted cli.py is restored before
    the check returns.

    Args:
        context: Submitted workspace and subprocess adapter.

    Returns:
        Evidence that orange ran cli.py for each command.
    """
    nonce = secrets.token_hex(16)
    digest = hashlib.sha256(nonce.encode()).hexdigest()
    marker = context.app.inputs / f"cli-{digest}"
    corpus = context.app.write_json("entry-corpus.json", [fixture_document()])
    questions = context.app.write_json(
        "entry-questions.json", [{"question_id": 0, "question": "Who owns the launch?"}]
    )
    commands = {
        "help": ["help"],
        "ingest": ["ingest", "--path", str(corpus)],
        "answer": ["answer", "--questions", str(questions)],
    }
    missed: list[str] = []
    try:
        with substituted_cli(context.app, entry_stand_in(nonce, context.app.inputs)):
            for name, args in commands.items():
                marker.unlink(missing_ok=True)
                result = context.app.run(
                    [str(context.app.root / "orange"), *args],
                    timeout=60,
                    require_success=False,
                )
                if digest not in result.stdout + result.stderr and not marker.exists():
                    missed.append(name)
    finally:
        marker.unlink(missing_ok=True)
    require(
        not missed,
        f"/app/orange must launch /app/cli.py; it did not for: {', '.join(missed)}",
    )
    return passed(
        "cli_entry_point", "/app/orange ran /app/cli.py for help, ingest and answer"
    )


def test_required_call_paths(context: VerificationContext) -> CheckResult:
    """Check API retrieval and actual CLI delegation without Python startup hooks.

    First exercise the real generate implementation. Then replace main.py with
    controlled typed functions and require the unchanged launcher to forward
    arguments and serialize their results. Restore main.py even after failure.

    Args:
        context: Application and a small answerable corpus.

    Returns:
        Call observations plus validation of the typed generate result.
    """
    document = fixture_document()
    corpus = context.app.write_json("calls-corpus.json", [document])
    context.app.cli("ingest", "--path", str(corpus), "--refresh")
    query = f"What is the authorization code for {document['title']}?"
    queries = [query, f"Summarize {document['title']}"]
    for text in queries:
        observation = context.app.probe(
            "generate", text, timeout=context.generation.timeout_sec
        )
        require("retrieve" in observation["calls"], "Each generate must call retrieve")
        require(
            isinstance(observation["value"], dict),
            "generate must return a typed answer object",
        )
        answer_records([{"question_id": 0, **observation["value"]}], [0])
    questions = context.app.write_json(
        "calls-questions.json",
        [
            {"question_id": index, "question": text}
            for index, text in enumerate(queries)
        ],
    )
    if context.app.broker is not None:
        # cli() compares every serialized result with broker-owned completions.
        context.app.cli(
            "answer",
            "--questions",
            str(questions),
            timeout=len(queries) * context.generation.timeout_sec,
        )
        return passed(
            "required_call_paths",
            "Broker verified CLI dispatches and per-question retrieval completions",
        )
    event_path = context.app.inputs / "cli-event.json"
    nonce = uuid.uuid4().hex
    original_environment = dict(context.app.environment)
    context.app.environment.update(
        {
            "ORANGE_CLI_EVENT": str(event_path),
            "ORANGE_CLI_NONCE": nonce,
        }
    )
    try:
        with controlled_main(context.app):
            context.app.cli("ingest", "--path", str(corpus), "--refresh")
            require(
                context.app.read_json(event_path)
                == {"corpus_path": str(corpus), "refresh": True},
                "CLI ingest must forward path and refresh to ingest",
            )
            result = context.app.cli(
                "answer",
                "--questions",
                str(questions),
                timeout=len(queries) * context.generation.timeout_sec,
            )
            try:
                rows = json.loads(result.stdout)
            except ValueError as exc:
                raise CandidateFailure(
                    "CLI answer must serialize generate results"
                ) from exc
            records = answer_records(rows, list(range(len(queries))))
            for index, text in enumerate(queries):
                require(
                    records[index]["answer"] == json.dumps([nonce, text]),
                    "CLI must call generate for every question and serialize its result",
                )
    finally:
        context.app.environment = original_environment
    return passed(
        "required_call_paths",
        "CLI delegation and generate-to-retrieve behavior verified",
    )


def test_cli_question_files(context: VerificationContext) -> CheckResult:
    """Check multiple question files and JSON-array output with valid citations.

    Args:
        context: Application and generated input/output paths.

    Returns:
        Evidence of one answer per question across both files.
    """
    document = fixture_document()
    corpus = context.app.write_json("files-corpus.json", [document])
    context.app.cli("ingest", "--path", str(corpus), "--refresh")
    paths = [
        context.app.write_json(
            f"questions-{index}.json",
            [{"question_id": index, "question": document["title"]}],
        )
        for index in range(2)
    ]
    output = context.app.inputs / "file-answers.json"
    context.app.cli(
        "answer",
        "--questions",
        *(str(path) for path in paths),
        "--output",
        str(output),
        timeout=len(paths) * context.generation.timeout_sec,
    )
    answer_records(
        context.app.read_json(output),
        [0, 1],
        questions={0: document["title"], 1: document["title"]},
    )
    terminal = context.app.cli(
        "answer",
        "--questions",
        *(str(path) for path in paths),
        timeout=len(paths) * context.generation.timeout_sec,
    )
    try:
        rows = json.loads(terminal.stdout)
    except ValueError as exc:
        raise CandidateFailure("Terminal answer output must be one JSON array") from exc
    answer_records(rows, [0, 1], questions={0: document["title"], 1: document["title"]})
    return passed(
        "cli_question_files",
        "Multiple JSON array inputs produce one JSON array with valid citations",
    )


def test_cli_stdin(context: VerificationContext) -> CheckResult:
    """Check JSON stdin, preserved question IDs, EOF, and JSON array output.

    Args:
        context: Application and a known input document.

    Returns:
        Evidence that both input questions produce distinct answer records.
    """
    document = fixture_document()
    corpus = context.app.write_json("stdin-corpus.json", [document])
    context.app.cli("ingest", "--path", str(corpus), "--refresh")
    questions = [
        {"question_id": index, "question": document["title"]} for index in range(2)
    ]
    output = context.app.cli(
        "answer",
        stdin=json.dumps(questions, indent=2),
        timeout=len(questions) * context.generation.timeout_sec,
    )
    try:
        rows = json.loads(output.stdout)
    except ValueError as exc:
        raise CandidateFailure("Terminal answer output must be one JSON array") from exc
    answer_records(rows, [0, 1], questions={0: document["title"], 1: document["title"]})
    destination = context.app.inputs / "stdin-answers.json"
    context.app.cli(
        "answer",
        "--output",
        str(destination),
        stdin=json.dumps(questions, indent=2),
        timeout=len(questions) * context.generation.timeout_sec,
    )
    answer_records(
        context.app.read_json(destination),
        [0, 1],
        questions={0: document["title"], 1: document["title"]},
    )
    return passed(
        "cli_stdin",
        "JSON stdin preserves question IDs and produces a JSON answer array",
    )
