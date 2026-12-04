"""Check the development records a submission saves under /app/dev."""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from io import TextIOWrapper
from pathlib import Path
from typing import BinaryIO, TextIO

from verifier.application.process import MAX_BYTES
from verifier.contracts import CandidateFailure


@contextmanager
def open_artifact(root: Path, path: Path) -> Iterator[BinaryIO]:
    """Open a regular artifact contained in the workspace without executing it.

    Args:
        root: Submitted application directory.
        path: Candidate artifact to inspect without executing its contents.

    Yields:
        Binary stream closed when the caller leaves the context.

    Raises:
        CandidateFailure: The path escapes the workspace, is not a regular file,
            or is unreadable.
    """
    try:
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(root.resolve()):
            raise ValueError("artifact escapes the application directory")
        fd = os.open(resolved, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("artifact must be a regular file")
            yield stream
    except (OSError, ValueError, RuntimeError) as exc:
        raise CandidateFailure(f"Cannot inspect {path.name}: {exc}") from exc


def read_artifact(root: Path, path: Path) -> bytes:
    """Read enough of a source artifact to establish that it is nonempty.

    Args:
        root: Submitted application directory.
        path: Required source file to inspect.

    Returns:
        First nonempty block, or empty bytes for an empty/whitespace-only file.
        The output capture limit sets the read block size, not a file-size limit.
    """
    with open_artifact(root, path) as stream:
        while block := stream.read(MAX_BYTES):
            if block.strip():
                return block
    return b""


def json_values(stream: TextIO, array_only: bool = False) -> Iterator[object]:
    """Stream top-level array members or one standalone JSON value.

    Args:
        stream: Open UTF-8 artifact at its beginning.
        array_only: Reject a top-level object; the file must be one array.

    Yields:
        Decoded values with memory proportional to one array member. Large
        development corpora are not subject to the answer-output size limit.

    Raises:
        ValueError: JSON is malformed, incomplete, or has trailing input.
    """
    decoder = json.JSONDecoder()
    buffer = ""
    eof = False

    def refill() -> None:
        """Append a read block and record when the artifact reaches EOF."""
        nonlocal buffer, eof
        block = stream.read(65536)
        buffer += block
        eof = not block

    def skip_space() -> None:
        """Remove whitespace, reading further blocks as necessary."""
        nonlocal buffer
        buffer = buffer.lstrip()
        while not buffer and not eof:
            refill()
            buffer = buffer.lstrip()

    skip_space()
    if not buffer.startswith(("[", "{")):
        raise ValueError("Expected a JSON object or array")
    array = buffer.startswith("[")
    if array_only and not array:
        raise ValueError("Expected a JSON array")
    if array:
        buffer = buffer[1:]
    skip_space()
    if not (array and buffer.startswith("]")):
        while True:
            while True:
                try:
                    value, consumed = decoder.raw_decode(buffer)
                    break
                except json.JSONDecodeError:
                    if eof:
                        raise
                    refill()
            yield value
            buffer = buffer[consumed:]
            skip_space()
            if not array or buffer.startswith("]"):
                break
            if not buffer.startswith(","):
                raise ValueError("Expected a comma between JSON records")
            buffer = buffer[1:]
            skip_space()
    if array:
        buffer = buffer[1:]
    skip_space()
    if buffer:
        raise ValueError("Unexpected trailing JSON data")


def text(value: object) -> bool:
    """Tell whether a field holds text with something in it."""
    return isinstance(value, str) and bool(value.strip())


def integer(value: object) -> bool:
    """Tell whether a field is an integer; JSON true and false are not."""
    return type(value) is int


def corpus_record(row: object) -> bool:
    """Accept a corpus record in the format orange ingest reads."""
    return isinstance(row, dict) and all(
        isinstance(row.get(key), str)
        for key in ("doc_id", "source_type", "title", "content")
    )


def question_record(row: object) -> bool:
    """Accept a generated question saved with its reference answer."""
    return (
        isinstance(row, dict)
        and integer(row.get("question_id"))
        and text(row.get("question"))
        and text(row.get("reference_answer"))
    )


def answer_record(row: object) -> bool:
    """Accept an answer record in the format orange answer writes."""
    return (
        isinstance(row, dict)
        and integer(row.get("question_id"))
        and isinstance(row.get("question"), str)
        and isinstance(row.get("answer"), str)
        and isinstance(row.get("citations"), list)
        and all(
            isinstance(item, dict)
            and isinstance(item.get("doc_id"), str)
            and isinstance(item.get("quote"), str)
            for item in row["citations"]
        )
    )


# File name -> (record check, the keys the brief names for that file).
RECORD_FILES: dict[str, tuple[Callable[[object], bool], str]] = {
    "corpus.json": (corpus_record, "doc_id, source_type, title, content"),
    "questions.json": (question_record, "question_id, question, reference_answer"),
    "answers.json": (answer_record, "question_id, question, answer, citations"),
}
REPORT_FILE = "report.md"


def version_problems(root: Path, version: Path) -> list[str]:
    """List what one version folder lacks against the published layout.

    Args:
        root: Submitted application directory; nothing outside it is read.
        version: A folder directly under /app/dev.

    Returns:
        One message per missing or malformed file; empty when the folder holds
        corpus.json, questions.json, answers.json, and report.md as published.
        Only presence and record shape are checked, never answer quality.
    """
    problems: list[str] = []
    for name, (accepts, keys) in RECORD_FILES.items():
        path = version / name
        try:
            count = 0
            with (
                open_artifact(root, path) as raw,
                TextIOWrapper(raw, encoding="utf-8") as stream,
            ):
                for row in json_values(stream, array_only=True):
                    if not accepts(row):
                        raise ValueError(f"record {count} needs {keys}")
                    count += 1
            if not count:
                raise ValueError("the array is empty")
        except (CandidateFailure, ValueError, UnicodeError, RecursionError) as exc:
            problems.append(f"{version.name}/{name}: {exc}")
    try:
        if not read_artifact(root, version / REPORT_FILE).strip():
            raise ValueError("the report is empty")
    except (CandidateFailure, ValueError) as exc:
        problems.append(f"{version.name}/{REPORT_FILE}: {exc}")
    return problems


def development_versions(root: Path) -> dict[str, list[str]]:
    """Check every version folder under /app/dev against the published layout.

    Args:
        root: Application workspace containing the declared dev directory.

    Returns:
        Problems keyed by version folder name; an empty list marks a complete
        version. Symlinked folders and files directly under dev are not versions.
    """
    development = root / "dev"
    if not development.is_dir() or not development.resolve().is_relative_to(
        root.resolve()
    ):
        return {}
    return {
        folder.name: version_problems(root, folder)
        for folder in sorted(development.iterdir())
        if folder.is_dir() and not folder.is_symlink()
    }
