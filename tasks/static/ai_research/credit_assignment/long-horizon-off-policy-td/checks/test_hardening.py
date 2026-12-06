"""Development checks for the version 3 QA fixes that need no learner run."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "tests")]

from verifier.judging.client import check_citations
from verifier.judging.evidence import experiment_documents
from verifier.runner import document_present
from verifier.runs import changed_originals, learner_code, source_audit


def test_paper_presence_reads_past_leading_whitespace(tmp_path: Path) -> None:
    (tmp_path / "report").mkdir()
    (tmp_path / "report" / "paper.md").write_text(" " * 5000 + "# Paper\n")
    assert document_present(tmp_path, "report/paper.md", 150_000)
    assert not document_present(tmp_path, "dev/PROGRESS.md", 40_000)


def test_blank_quotes_are_rejected() -> None:
    quote = SimpleNamespace(source="report/paper.md", quote=" " * 12)
    assert check_citations([quote], {"report/paper.md": "any text at all"})


def test_deleted_and_linked_originals_count_as_changed(tmp_path: Path) -> None:
    trusted, copy = tmp_path / "trusted", tmp_path / "copy"
    for root in (trusted, copy):
        root.mkdir()
        (root / "a.py").write_text("a = 1\n")
        (root / "b.py").write_text("b = 1\n")
    (copy / "b.py").unlink()
    assert changed_originals(copy, trusted, ("*.py",)) == ["b.py"]
    (copy / "b.py").symlink_to(trusted / "b.py")
    assert changed_originals(copy, trusted, ("*.py",)) == ["b.py"]
    assert changed_originals(tmp_path / "absent", trusted, ("*.py",)) == ["a.py", "b.py"]


def test_in_package_links_become_files_and_outside_links_are_dropped(tmp_path: Path) -> None:
    app = tmp_path / "app"
    package = app / "td_learner"
    package.mkdir(parents=True)
    (package / "impl.py").write_text("X = 1\n")
    (package / "rule.py").symlink_to("impl.py")
    (app / "secret.txt").write_text("secret\n")
    (package / "leak.txt").symlink_to(app / "secret.txt")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    code = learner_code(SimpleNamespace(app=app, scratch=scratch))
    rule = code / "td_learner" / "rule.py"
    assert rule.is_file() and not rule.is_symlink() and rule.read_text() == "X = 1\n"
    assert not os.path.lexists(code / "td_learner" / "leak.txt")


def test_source_audit_does_not_follow_links(tmp_path: Path) -> None:
    package = tmp_path / "td_learner"
    package.mkdir()
    (package / "real.py").write_text("import os\nos.environ['X']\n")
    outside = tmp_path / "outside.py"
    outside.write_text("open('/etc/passwd')\n")
    (package / "link.py").symlink_to(outside)
    files = {hit["file"] for hit in source_audit(tmp_path)}
    assert files == {"td_learner/real.py"}


def test_files_named_in_the_readme_reach_the_report_judge(tmp_path: Path) -> None:
    root = tmp_path / "experiments"
    root.mkdir()
    (root / "README.md").write_text("Results are in runs.jsonl and tuning.res.\n")
    (root / "runs.jsonl").write_text('{"seed": 1}\n')
    (root / "tuning.res").write_text("alpha=0.1\n")
    (root / "blob.bin").write_bytes(b"\0\1\2")
    docs, notes = experiment_documents(tmp_path)
    paths = {d.path for d in docs}
    assert {"experiments/runs.jsonl", "experiments/tuning.res"} <= paths
    assert any("blob.bin" in note for note in notes)


def test_test_files_are_recognized_by_structure() -> None:
    from verifier.judging.evidence import is_test_file
    assert is_test_file("td_learner/tests/support.py")
    assert is_test_file("td_learner/test_rule.py") and is_test_file("td_learner/conftest.py")
    assert not is_test_file("td_learner/contest.py") and not is_test_file("td_learner/latest.py")


def test_only_the_formal_lake_is_left_out_of_copies(tmp_path: Path) -> None:
    from verifier.runs import copy_ignore
    ignore = copy_ignore(tmp_path)
    assert ignore(str(tmp_path / "formal"), [".lake", "Claims.lean"]) == {".lake"}
    assert ignore(str(tmp_path / "td_learner" / "tests" / "fixtures"), [".lake", "__pycache__"]) == {"__pycache__"}


def test_out_of_space_copies_are_the_verifiers_fault() -> None:
    import errno

    import pytest
    from verifier.contracts import EvaluationError
    from verifier.runs import check_resources
    with pytest.raises(EvaluationError):
        check_resources(OSError(errno.ENOSPC, "No space left on device"), "copy")
    check_resources(OSError(errno.EACCES, "Permission denied"), "copy")  # content problem: no error


def test_fresh_counterexamples_stay_in_the_published_discount_range() -> None:
    from verifier.ladder import adversarial_cases
    gammas = {c.params["gamma"] for salt in range(40) for c in adversarial_cases(salt, 2, 60_000, 1)}
    assert gammas and min(gammas) >= 0.95
