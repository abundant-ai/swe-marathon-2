"""Files the solver can read describe the work, never how it is assessed."""

import re
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parents[1]
READABLE = [
    TASK_ROOT / "instruction.md",
    *sorted((TASK_ROOT / "environment").rglob("*")),
]
FORBIDDEN = re.compile(
    r"\b(verifier|verif(y|ied|ication)|judge|grad(e|ed|er|ing)|reward|scor(e|ed|es|ing)|"
    r"submission|candidate|hidden (tests?|cases?|seeds?|suite)|private|rubric|oracle|benchmark|harbor|oddish)\b",
    re.IGNORECASE,
)


def test_readable_files_have_no_assessment_vocabulary() -> None:
    """The instruction and every environment file avoid assessment terms.

    "hidden" alone is allowed because hidden units and hidden features are
    network vocabulary; it is rejected only next to tests, cases, seeds or suite.
    """
    findings: list[str] = []
    for path in READABLE:
        if not path.is_file() or path.suffix in {".pyc"}:
            continue
        for number, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            match = FORBIDDEN.search(line)
            if match:
                findings.append(
                    f"{path.relative_to(TASK_ROOT)}:{number}: {match.group(0)}"
                )
    assert not findings, "\n".join(findings)


def test_environment_does_not_reference_author_folders() -> None:
    """No environment file mentions the author-only checks, scripts or experiment folders."""
    pattern = re.compile(r"\b(checks|scripts|experiment)/")
    for path in (TASK_ROOT / "environment").rglob("*.py"):
        assert not pattern.search(path.read_text(encoding="utf-8")), path
