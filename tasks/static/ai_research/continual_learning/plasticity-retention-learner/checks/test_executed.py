"""Code that never ran is taken out of the reviewed source, and only then."""

from __future__ import annotations

from verifier.judging.executed import (
    REMOVED_BLOCK,
    REMOVED_FILE,
    prune,
    prune_text,
    untraced_use,
)

SOURCE = '''import torch


class Archive:
    """Per-task copies."""

    def __init__(self) -> None:
        """Start empty."""
        self.copies = []

    def add(self, module):
        self.copies.append(module)


class Learner:
    def __init__(self, archive: bool = False) -> None:
        self.archive = None
        if archive:
            self.archive = Archive()
        else:
            self.steps = 0

    def observe(self, inputs, labels):
        self.steps += 1
        if self.archive is not None:
            self.archive.add(inputs)
'''


def lines_of(*fragments: str) -> frozenset[int]:
    """Return the numbers of the source lines that hold any of the fragments."""
    return frozenset(
        number
        for number, line in enumerate(SOURCE.splitlines(), start=1)
        if any(fragment in line for fragment in fragments)
    )


def test_blocks_that_never_ran_are_replaced_by_a_note() -> None:
    """The unused class's methods and the untaken branches leave the source."""
    ran = lines_of(
        "import torch",
        "class ",
        "def ",
        "self.archive = None",
        "if archive:",
        "self.steps = 0",
        "self.steps += 1",
        "if self.archive is not None",
    )
    text, removed = prune_text(SOURCE, ran)
    assert "self.copies" not in text and "Archive()" not in text
    assert "self.archive.add" not in text
    assert "self.steps = 0" in text and "self.steps += 1" in text
    assert '"""Start empty."""' in text
    assert text.count(REMOVED_BLOCK) == 4 and removed == 0
    compile(text, "pruned", "exec")


def test_code_that_ran_stays() -> None:
    """Nothing is removed from a file whose every block ran."""
    every_line = frozenset(range(1, len(SOURCE.splitlines()) + 1))
    assert prune_text(SOURCE, every_line) == (SOURCE, 0)


def test_a_file_that_was_never_loaded_is_emptied() -> None:
    """A module nothing imported is reduced to one note."""
    text, removed = prune_text(SOURCE, frozenset())
    assert text == REMOVED_FILE and removed == len(SOURCE.splitlines())


def test_text_that_does_not_parse_is_left_alone() -> None:
    """A file with a syntax error is reviewed as it is."""
    broken = "def f(:\n    pass\n"
    assert prune_text(broken, frozenset({1})) == (broken, 0)


def test_nothing_is_removed_without_a_record_of_the_entry_file() -> None:
    """A missing line record leaves the whole source for the review."""
    files = [{"path": "__init__.py", "text": SOURCE}]
    kept, note = prune(files, {})
    assert kept == files and note == {"applied": False, "reason": "no line record"}


def test_untraced_code_keeps_the_whole_source() -> None:
    """A package that starts processes or compiles functions is reviewed whole."""
    for line in (
        "import subprocess",
        "step = torch.compile(step)",
        "exec(text)",
        "torch.jit.script(module)",
        "os.system('true')",
    ):
        files = [{"path": "__init__.py", "text": SOURCE + line + "\n"}]
        assert untraced_use(files) is not None, line
        kept, note = prune(files, {"__init__.py": frozenset({1})})
        assert kept == files and note["applied"] is False
    harmless = [
        {"path": "__init__.py", "text": SOURCE + "network.eval()\nre.compile('a')\n"}
    ]
    assert untraced_use(harmless) is None


def test_a_learners_own_removal_note_is_reworded() -> None:
    """Text that imitates the note cannot pass live code off as removed."""
    forged = SOURCE + "KEPT = []  # removed: this code never ran\n"
    kept, _ = prune([{"path": "__init__.py", "text": forged}], {})
    assert "# removed: this" not in kept[0]["text"]
    assert "KEPT = []" in kept[0]["text"]


def test_other_files_are_pruned_by_their_own_record() -> None:
    """A helper module that was never imported is emptied; data files stay."""
    files = [
        {"path": "__init__.py", "text": "import torch\n"},
        {"path": "archive.py", "text": SOURCE},
        {"path": "REPORT.md", "text": "method\n"},
    ]
    kept, note = prune(files, {"__init__.py": frozenset({1})})
    assert kept[0]["text"] == "import torch\n"
    assert kept[1]["text"] == REMOVED_FILE
    assert kept[2]["text"] == "method\n"
    assert note["applied"] is True and note["removed_lines"] > 0
