"""Files the solver can read describe the work, never how it is assessed.

This module needs only the standard library and pytest, so it runs in the
repository's root environment where PyTorch is absent.
"""

import re
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parents[1]
ENVIRONMENT = TASK_ROOT / "environment"
BINARY_SUFFIXES = frozenset(
    {".pyc", ".pyo", ".npz", ".npy", ".pkl", ".pickle", ".bin", ".pt", ".pth"}
    | {".gz", ".xz", ".zip", ".tar", ".png", ".jpg", ".so"}
)
# Tool caches that ``environment/.dockerignore`` keeps out of the image.
CACHE_DIRECTORIES = frozenset({"__pycache__", ".ruff_cache", ".pytest_cache"})

# Assessment vocabulary. Each alternative is a word no readable file needs.
# Words that are also network or training vocabulary are narrowed instead of
# listed bare:
#   "hidden"      is allowed (hidden units, hidden features) unless followed
#                 by tests, cases, seeds or suite;
#   "evaluation"  is allowed only in "evaluation mode", the network mode;
#   "held out"    is allowed for the validation images held out of the
#                 training images, and rejected next to seeds, tests or runs;
#   "penalty"     is allowed (L2 penalty); "penalise" is not.
FORBIDDEN = re.compile(
    r"\b("
    r"verifier|verif(y|ied|ies|ication)|judg(e|ed|es|ing)|grad(e|ed|er|ers|es|ing)|"
    r"reward(s|ed)?|scor(e|ed|es|ing|er)|submission(s)?|submit(s|ted|ting)?|"
    r"candidate(s)?|rubric(s)?|oracle|benchmark(s|ed|ing)?|leaderboard|"
    r"harbor|oddish|marathon|swem2|"
    r"private|secret(s)?|hidden[- ](tests?|cases?|seeds?|suite|sets?|data|images?|split)|"
    r"held[- ]out[- ](seeds?|tests?|runs?|sets?|split|half|classes)|"
    r"evaluat(e|ed|es|ing|or|ors)|evaluation(s)?(?![- ]mode\b)|"
    r"assess(ed|es|ing|ment|ments|or)?|penali[sz](e|ed|es|ing)|"
    r"cheat(s|ed|ing)?|tamper(s|ed|ing)?|exploit(s|ed|ing)?|hackab\w*|"
    r"adversar(y|ies|ial)|red[- ]team\w*|anti[- ]cheat\w*|sandbox(ed|es|ing)?|"
    r"solver(s)?|pass(ing)?[- ](mark|bar|threshold)|"
    r"l_best|late_start|reference_system|pass_system|pass_margin"
    r")\b",
    re.IGNORECASE,
)
AUTHOR_PATHS = re.compile(
    r"(?<![\w.-])(checks|scripts|experiment|solution|tests/private|tests/verifier)/"
)


def read_text_or_none(path: Path) -> str | None:
    """Read a file as UTF-8 text, or report that it is binary.

    Used by both scans below. A file is binary when its suffix is a known
    binary format, when its first 8,192 bytes hold a NUL byte, or when it
    does not decode as UTF-8. Data files and bytecode are skipped this way
    and never raise.

    Args:
        path: A regular file.

    Returns:
        The file's text, or ``None`` for a binary file.
    """
    if path.suffix.lower() in BINARY_SUFFIXES:
        return None
    with path.open("rb") as handle:
        if b"\0" in handle.read(8192):
            return None
        handle.seek(0)
        content = handle.read()
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return None


def readable_text() -> dict[Path, str]:
    """Collect the text of every file a solver can read.

    Returns:
        Text by path for ``instruction.md`` and every text file under
        ``environment/``, skipping binary files and cache directories.
    """
    candidates = [TASK_ROOT / "instruction.md", *sorted(ENVIRONMENT.rglob("*"))]
    texts: dict[Path, str] = {}
    for path in candidates:
        if not path.is_file() or CACHE_DIRECTORIES.intersection(path.parts):
            continue
        text = read_text_or_none(path)
        if text is not None:
            texts[path] = text
    return texts


def findings(pattern: re.Pattern[str], texts: dict[Path, str]) -> list[str]:
    """List every line of the given texts that matches a pattern.

    Args:
        pattern: The vocabulary to look for.
        texts: Text by path, from :func:`readable_text`.

    Returns:
        One ``path:line: match`` string per matching line.
    """
    found: list[str] = []
    for path, text in texts.items():
        for number, line in enumerate(text.splitlines(), start=1):
            match = pattern.search(line)
            if match:
                found.append(
                    f"{path.relative_to(TASK_ROOT)}:{number}: {match.group(0)}"
                )
    return found


def test_scan_covers_the_readable_tree_and_skips_binary_files(tmp_path: Path) -> None:
    """The scan reads the instruction, the guide and the harness source; binary files yield no text."""
    texts = readable_text()
    names = {str(path.relative_to(TASK_ROOT)) for path in texts}
    assert "instruction.md" in names
    assert "environment/resources/README.md" in names
    assert "environment/Dockerfile" in names
    harness = {
        n for n in names if n.startswith("environment/resources/incremental_cifar/")
    }
    assert len(harness) >= 12 and all(name.endswith(".py") for name in harness)
    samples = {
        "archive.npz": b"plain text in a binary container",
        "pickle": b"\x80\x04\x95\x00\x00\x00\x00verifier",
        "latin.txt": "r\xe9compense".encode("latin-1"),
    }
    for name, content in samples.items():
        (tmp_path / name).write_bytes(content)
        assert read_text_or_none(tmp_path / name) is None
    (tmp_path / "note.md").write_text("accuracy in evaluation mode\n", encoding="utf-8")
    assert read_text_or_none(tmp_path / "note.md") == "accuracy in evaluation mode\n"
    # A cache directory is skipped only because the image build excludes it too.
    ignored = (ENVIRONMENT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert all(f"**/{name}" in ignored for name in CACHE_DIRECTORIES)


def test_vocabulary_pattern_separates_assessment_from_network_terms() -> None:
    """The pattern rejects assessment words and accepts the network terms that resemble them."""
    rejected = [
        "the verifier reads it",
        "your Score is",
        "hidden seeds",
        "held-out seeds",
        "evaluation seeds",
        "the evaluation runs elsewhere",
        "evaluated on other seeds",
        "a private half",
        "tests/private",
        "penalised for",
        "the reward",
        "Submissions are",
        "pass_margin",
        "the pass_system runs",
    ]
    accepted = [
        "17 hidden features",
        "in evaluation mode",
        "evaluation-mode batch norm",
        "images held out of the training images",
        "L2 penalty coefficient",
        "the maturity threshold",
        "the validation accuracy",
        "test accuracy over the classes seen so far",
        "gradient step",
        "test_per_class",
    ]
    assert all(FORBIDDEN.search(text) for text in rejected)
    assert not [text for text in accepted if FORBIDDEN.search(text)]


def test_readable_files_have_no_assessment_vocabulary() -> None:
    """The instruction and every text file under ``environment/`` avoid assessment terms."""
    found = findings(FORBIDDEN, readable_text())
    assert not found, "\n".join(found)


def test_environment_does_not_reference_author_folders() -> None:
    """No readable file names the author-only checks, scripts, experiment or assessment folders."""
    found = findings(AUTHOR_PATHS, readable_text())
    assert not found, "\n".join(found)
