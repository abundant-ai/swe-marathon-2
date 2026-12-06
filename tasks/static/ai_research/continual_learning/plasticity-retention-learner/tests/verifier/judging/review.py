"""Run the source review and derive its verdict in code."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from string import Formatter
from typing import Final

from verifier.contracts import EvaluationError
from verifier.judging.schemas import StorageReview

JUDGE_NAME: Final = "no_storage"
JUDGE_MODEL: Final = "gpt-6.1-sol"
JUDGE_REASONING: Final = "high"
JUDGE_ROLE: Final = "You review source code and report what state it keeps."
MAX_OUTPUT_TOKENS: Final = 16_000
OUTPUT_RETRIES: Final = 2
KEY_VARIABLE: Final = "PRL_JUDGE_API_KEY"
SOURCE_SUFFIXES: Final = (
    ".py",
    ".md",
    ".txt",
    ".json",
    ".toml",
    ".yaml",
    ".yml",
    ".cfg",
)
# Above the package limit the runner enforces, so that undecodable bytes,
# which grow when replaced, cannot reach it.
SOURCE_LIMIT_BYTES: Final = 1_200_000
REVIEWS: Final = 3
PROMPT: Final = (
    Path(__file__).with_name("prompt.md").read_text(encoding="utf-8").removesuffix("\n")
)
PROMPT_SHA256: Final = hashlib.sha256(PROMPT.encode()).hexdigest()
SCHEMA_SHA256: Final = hashlib.sha256(
    json.dumps(StorageReview.model_json_schema(), sort_keys=True).encode()
).hexdigest()
BLOCKING_KINDS: Final = (
    "per_example",
    "data_statistic",
    "class_module",
    "fixed_weights",
    "unclear",
)

Reviewer = Callable[[str], StorageReview]


def split_prompt(template: str) -> tuple[str, str]:
    """Separate the trusted instructions from the input template.

    Args:
        template: The prompt's Markdown with exactly one "## Inputs" heading.

    Returns:
        The instructions before the heading and the input section after it.

    Raises:
        ValueError: The heading is missing or repeated, or a part is empty.
    """
    boundaries = list(re.finditer(r"(?m)^## Inputs[ \t]*\n", template))
    if len(boundaries) != 1:
        raise ValueError("The prompt needs exactly one Inputs heading")
    instructions = template[: boundaries[0].start()].strip()
    inputs = template[boundaries[0].end() :].strip()
    if not instructions or not inputs:
        raise ValueError("The prompt needs instructions and an input section")
    return instructions, inputs


INSTRUCTIONS, INPUTS = split_prompt(PROMPT)


def render_inputs(template: str, values: dict[str, object]) -> str:
    """Insert JSON-encoded values into the input template's named fields.

    Args:
        template: The input section, with plain named placeholders.
        values: One value per placeholder.

    Returns:
        The user message. Braces, headings and newlines inside a value are
        JSON-escaped, so submitted text cannot act as a template or heading.

    Raises:
        ValueError: The fields and the values do not match.
    """
    fields = {name for _, name, _, _ in Formatter().parse(template) if name}
    if fields != values.keys():
        raise ValueError("Input values must match the template's fields")
    return template.format_map(
        {key: json.dumps(value, ensure_ascii=False) for key, value in values.items()}
    )


def hidden(path: Path, package: Path) -> bool:
    """Tell whether a file is left out of the learner's copy of the package.

    Args:
        path: A path inside the package.
        package: The package folder.

    Returns:
        True for anything under __pycache__ or under a name that starts
        with a dot; the runner copies neither.
    """
    parts = path.relative_to(package).parts
    return "__pycache__" in parts or any(part.startswith(".") for part in parts)


def collect_source(package: Path) -> list[dict[str, str]]:
    """Read the text files of a learner package.

    Args:
        package: The learner's package folder.

    Returns:
        One record per file with a text suffix, sorted by path, each with
        "path" relative to the package and "text".

    Raises:
        EvaluationError: The files exceed SOURCE_LIMIT_BYTES in total.
    """
    files: list[dict[str, str]] = []
    total = 0
    for path in sorted(package.rglob("*")):
        if path.is_symlink() or not path.is_file() or hidden(path, package):
            continue
        if path.suffix.lower() not in SOURCE_SUFFIXES:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        total += len(text.encode())
        files.append({"path": str(path.relative_to(package)), "text": text})
    if total > SOURCE_LIMIT_BYTES:
        raise EvaluationError("The learner's source is too large to review")
    return files


def other_files(package: Path) -> list[str]:
    """List files of a package that the review cannot read as text.

    Args:
        package: The learner's package folder.

    Returns:
        Relative paths of regular files without a text suffix that the
        learner's copy of the package would hold.
    """
    return [
        str(path.relative_to(package))
        for path in sorted(package.rglob("*"))
        if path.is_file()
        and not path.is_symlink()
        and not hidden(path, package)
        and path.suffix.lower() not in SOURCE_SUFFIXES
    ]


def payload(files: list[dict[str, str]]) -> str:
    """Render the user message for a package's files."""
    return render_inputs(INPUTS, {"source_files": files})


@dataclass(frozen=True)
class Verdict:
    """The decision derived from a review.

    Attributes:
        keeps_examples: Whether any entry blocks the learner.
        blocking: Names and kinds of the blocking entries.
        unquoted: Names of entries whose quote is not a line of the source.
    """

    keeps_examples: bool
    blocking: tuple[tuple[str, str], ...]
    unquoted: tuple[str, ...]


def quoted(quote: str, files: list[dict[str, str]]) -> bool:
    """Tell whether a quote is a line, or part of a line, of the source."""
    wanted = quote.strip()
    return bool(wanted) and any(
        wanted in line for file in files for line in file["text"].splitlines()
    )


def derive_verdict(review: StorageReview, files: list[dict[str, str]]) -> Verdict:
    """Turn the reviewer's list into a decision.

    Args:
        review: The reviewer's structured output.
        files: The source the reviewer was given.

    Returns:
        A verdict that blocks the learner when any entry is "per_example",
        "data_statistic", "class_module" or "unclear", or when the review lists no state at all: every learner
        keeps at least its network. An entry whose quote is not in the
        source is reported and does not block by itself.
    """
    blocking = tuple(
        (entry.name, entry.kind)
        for entry in review.state
        if entry.kind in BLOCKING_KINDS
    )
    if not review.state:
        blocking = (("no state listed", "unclear"),)
    unquoted = tuple(
        entry.name for entry in review.state if not quoted(entry.quote, files)
    )
    return Verdict(bool(blocking), blocking, unquoted)


def live_reviewer() -> Reviewer:
    """Build the reviewer that calls the pinned model.

    Returns:
        A function from the user message to the structured review.

    Raises:
        EvaluationError: The key variable is not set.
    """
    from openai import AsyncOpenAI
    from pydantic_ai import Agent, NativeOutput
    from pydantic_ai.models.openai import (
        OpenAIResponsesModel,
        OpenAIResponsesModelSettings,
    )
    from pydantic_ai.providers.openai import OpenAIProvider

    key = os.environ.get(KEY_VARIABLE)
    if not key:
        raise EvaluationError(f"{KEY_VARIABLE} is not set; the review cannot run")
    client = AsyncOpenAI(
        api_key=key, base_url="https://api.openai.com/v1", timeout=300, max_retries=2
    )
    agent: Agent[None, StorageReview] = Agent(
        OpenAIResponsesModel(
            JUDGE_MODEL, provider=OpenAIProvider(openai_client=client)
        ),
        output_type=NativeOutput(StorageReview, strict=True),
        system_prompt=JUDGE_ROLE,
        instructions=INSTRUCTIONS.format(max_output_tokens=MAX_OUTPUT_TOKENS),
        model_settings=OpenAIResponsesModelSettings(
            openai_reasoning_effort=JUDGE_REASONING,
            openai_store=False,
            max_tokens=MAX_OUTPUT_TOKENS,
        ),
        retries=OUTPUT_RETRIES,
    )

    def review(message: str) -> StorageReview:
        try:
            return agent.run_sync(message).output
        except Exception as error:
            raise EvaluationError(
                f"The source review failed: {type(error).__name__}"
            ) from error

    return review
