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


# Version 8 QA fixes.

def test_completion_needs_an_experiment_script_and_a_linked_figure(tmp_path: Path) -> None:
    from verifier.runner import experiment_code_present, linked_figure_present
    (tmp_path / "report" / "figures").mkdir(parents=True)
    (tmp_path / "experiments").mkdir()
    (tmp_path / "report" / "paper.md").write_text("# Paper\n![curve](figures/curve.svg)\n")
    assert not linked_figure_present(tmp_path)  # linked but absent
    (tmp_path / "report" / "figures" / "curve.svg").write_text("<svg/>")
    assert linked_figure_present(tmp_path)
    (tmp_path / "report" / "paper.md").write_text("# Paper\n![x](../experiments/curve.svg)\n")
    assert not linked_figure_present(tmp_path)  # outside report/figures
    assert not experiment_code_present(tmp_path)
    (tmp_path / "experiments" / "run.py").write_text("print(1)\n")
    assert experiment_code_present(tmp_path)


def test_readme_names_match_whole_words_and_scripts_come_first(tmp_path: Path) -> None:
    from verifier.judging.evidence import _mentions
    assert _mentions("run `sweep` first", "sweep") and not _mentions("the sweeper", "sweep")
    e = tmp_path / "experiments"
    e.mkdir()
    (e / "README.md").write_text("Run run.py; this is a note.")
    (e / "a").write_text("x" * 90_000)
    (e / "run.py").write_bytes("# coding: latin-1\n# caf\xe9\nprint(1)\n".encode("latin-1"))
    docs, _ = experiment_documents(tmp_path)
    assert [d.path for d in docs][0] == "experiments/run.py"  # a Latin-1 script is read, and first


def test_probe_records_passing_tests_that_call_make_learner(tmp_path: Path, monkeypatch) -> None:
    import subprocess
    pkg = tmp_path / "td_learner"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("def make_learner(spec, mode):\n    return object()\n")
    (pkg / "test_a.py").write_text(
        "from td_learner import make_learner\n"
        "def test_calls():\n    assert make_learner(None, 'evaluation') is not None\n"
        "def test_mentions_only():\n    # make_learner\n    assert True\n"
        "def test_calls_but_fails():\n    make_learner(None, 'evaluation')\n    assert False\n")
    out = tmp_path / "probe.json"
    probe = ROOT / "tests" / "verifier"
    program = ("import sys, pytest; sys.path[:0] = [sys.argv[1]]; sys.path.insert(0, sys.argv[2]); "
               "import learner_probe; sys.exit(pytest.main(sys.argv[3:], plugins=[learner_probe]))")
    subprocess.run([sys.executable, "-I", "-c", program, str(tmp_path), str(probe), "-q", "-p", "no:cacheprovider",
                    "td_learner"], cwd=tmp_path, env={**os.environ, "LEARNER_PROBE_OUT": str(out)}, check=False,
                   capture_output=True)
    from verifier.runs import learner_calls
    assert learner_calls(out) == ["td_learner/test_a.py::test_calls"]


def test_probe_sees_a_factory_bound_by_a_conftest_fixture(tmp_path: Path) -> None:
    import subprocess
    pkg = tmp_path / "td_learner"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("def make_learner(spec, mode):\n    return object()\n")
    (pkg / "conftest.py").write_text(
        "import pytest\nfrom td_learner import make_learner as factory\n"
        "@pytest.fixture\ndef build():\n    return factory\n")
    (pkg / "test_b.py").write_text("def test_fixture(build):\n    assert build(None, 'evaluation') is not None\n")
    out = tmp_path / "probe.json"
    probe = ROOT / "tests" / "verifier"
    program = ("import sys, pytest; sys.path[:0] = [sys.argv[1]]; sys.path.insert(0, sys.argv[2]); "
               "import learner_probe; sys.exit(pytest.main(sys.argv[3:], plugins=[learner_probe]))")
    subprocess.run([sys.executable, "-I", "-c", program, str(tmp_path), str(probe), "-q", "-p", "no:cacheprovider",
                    "td_learner"], cwd=tmp_path, env={**os.environ, "LEARNER_PROBE_OUT": str(out)}, check=False,
                   capture_output=True)
    from verifier.runs import learner_calls
    assert learner_calls(out) == ["td_learner/test_b.py::test_fixture"]


def test_probe_sees_a_factory_imported_from_its_submodule(tmp_path: Path) -> None:
    import subprocess
    pkg = tmp_path / "td_learner"
    (pkg / "tests").mkdir(parents=True)
    (pkg / "__init__.py").write_text("from .learner import make_learner\n")
    (pkg / "learner.py").write_text("def make_learner(spec, mode):\n    return object()\n")
    (pkg / "tests" / "__init__.py").write_text("")
    (pkg / "tests" / "test_c.py").write_text(
        "from td_learner.learner import make_learner\n"
        "def test_sub():\n    assert make_learner(None, 'evaluation') is not None\n")
    out = tmp_path / "probe.json"
    probe = ROOT / "tests" / "verifier"
    program = ("import sys, pytest; sys.path[:0] = [sys.argv[1]]; sys.path.insert(0, sys.argv[2]); "
               "import learner_probe; sys.exit(pytest.main(sys.argv[3:], plugins=[learner_probe]))")
    subprocess.run([sys.executable, "-I", "-c", program, str(tmp_path), str(probe), "-q", "-p", "no:cacheprovider",
                    "td_learner"], cwd=tmp_path, env={**os.environ, "LEARNER_PROBE_OUT": str(out)}, check=False,
                   capture_output=True)
    from verifier.runs import learner_calls
    assert learner_calls(out) == ["td_learner/tests/test_c.py::test_sub"]


def test_figure_check_ignores_commented_code_and_empty_images(tmp_path: Path) -> None:
    from verifier.runner import linked_figure_present
    (tmp_path / "report" / "figures").mkdir(parents=True)
    (tmp_path / "report" / "figures" / "empty.svg").write_bytes(b"")
    (tmp_path / "report" / "figures" / "real.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    paper = tmp_path / "report" / "paper.md"
    paper.write_text("![a](figures/empty.svg)\n<!-- ![b](figures/real.svg) -->\n```\n![c](figures/real.svg)\n```\n")
    assert not linked_figure_present(tmp_path)
    paper.write_text(paper.read_text() + "![d](figures/real.svg)\n")
    assert linked_figure_present(tmp_path)


def test_readme_names_files_with_path_prefixes() -> None:
    from verifier.judging.evidence import _mentions
    for command in ("run.py settings.custom", "run.py ./settings.custom", "run.py /app/experiments/settings.custom"):
        assert _mentions(command, "settings.custom")
    assert not _mentions("run.py other/settings.custom", "settings.custom")


def test_snapshot_uses_default_protocol_and_times_only_pickling() -> None:
    import pickle

    from verifier.worker import state_digest

    class Protocol4Only:
        def __reduce_ex__(self, protocol):
            if protocol > pickle.DEFAULT_PROTOCOL:
                raise ValueError("unsupported protocol")
            return (dict, ())  # rebuilt as a builtin, so the local class need not be importable

    digest, seconds = state_digest(Protocol4Only())
    assert digest is not None and 0.0 <= seconds < 5.0


def test_a_divergent_live_reference_never_loosens_stability(monkeypatch) -> None:
    import math

    import pytest
    from verifier.checks import test_stability as stability
    from verifier.contracts import EvaluationError
    from verifier.ladder import adversarial_cases
    case = adversarial_cases(1, 1, 60_000, 2)[0]
    monkeypatch.setattr(stability, "_curve", lambda c, lam, seed: [math.inf] * 20)
    with pytest.raises(EvaluationError):
        stability.live_reference(case, 1)
    monkeypatch.setattr(stability, "_curve",
                        lambda c, lam, seed: [math.inf] * 20 if lam == 0.5 else [0.01] * 20)
    assert stability.live_reference(case, 1) == [0.01] * 5


def test_unit_tests_run_as_sandbox_user_with_root_only_sources(tmp_path: Path) -> None:
    """The graded image keeps /tests root-only; the probe plugin must still be readable by the tests."""
    import dataclasses
    import pwd
    import shutil
    import subprocess
    import pytest
    if os.geteuid() != 0:
        pytest.skip("needs root to run the tests as a separate user")
    try:
        pwd.getpwnam("tdsand0")
    except KeyError:
        if subprocess.run(["useradd", "-M", "-s", "/usr/sbin/nologin", "tdsand0"], check=False).returncode:
            pytest.skip("cannot create the sandbox user")
    tests = tmp_path / "tests"
    shutil.copytree(ROOT / "tests", tests, ignore=shutil.ignore_patterns("__pycache__", "private"))
    for path in (tests, *tests.rglob("*")):
        path.chmod(0o700 if path.is_dir() else 0o600)
    scratch = Path("/var/tmp") / f"td-scratch-check-{os.getpid()}"
    scratch.mkdir(mode=0o711)
    program = f"""
import dataclasses, json, sys
from pathlib import Path
sys.path[:0] = [{str(tests)!r}, {str(ROOT / "common")!r}]
from verifier.config import load_config
from verifier.contracts import VerificationContext
from verifier.runs import run_unit_tests
scoring, limits, judge = load_config()
names = {{f.name for f in dataclasses.fields(VerificationContext)}}
values = dict(app=Path({str(ROOT / "solution" / "app")!r}), library=Path({str(ROOT / "common")!r}),
              worker=Path({str(tests)!r}) / "verifier" / "worker.py", private=Path({str(tests)!r}) / "private",
              output=Path({str(scratch)!r}) / "out", scratch=Path({str(scratch)!r}), sandbox_user="tdsand0",
              sandbox_users=("tdsand0",), limits=limits, scoring=scoring, salt=0, quick=True, judge=judge,
              judges_enabled=False)
result = run_unit_tests(VerificationContext(**{{k: v for k, v in values.items() if k in names}}))
print(json.dumps({{"failure": result["failure"], "calls": result["tests_calling_make_learner"]}}))
"""
    try:
        done = subprocess.run([sys.executable, "-I", "-c", program], capture_output=True, text=True, check=False)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    import json
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["failure"] is None and result["calls"] > 0, result


def test_batches_reach_the_learner_as_packets_not_states() -> None:
    """The learner's process gets the episodes' contents and no state ids; aliased states share packets."""
    import numpy as np
    from credit_lab import envs
    from credit_lab.sampling import sample_trajectories
    from credit_lab.types import Episode
    from verifier.sandbox import pack_trajectories
    from verifier.worker import episodes_from
    inst = envs.umbrella(length=30, n_distractors=2, noise=0.3, gamma=0.99, epsilon=0.3, feature="aliased", seed=5)
    feats = inst.features
    behavior, target = inst.behavior(), inst.target
    batch = sample_trajectories(inst, behavior, 16, np.random.default_rng(3))
    arrays = pack_trajectories(batch, behavior, target, feats.index.astype(np.int32), feats.value.astype(np.float64))
    assert "states" not in arrays and "behavior" not in arrays and "target" not in arrays
    episodes = episodes_from(arrays, Episode)
    for (states, actions, rewards, discounts), ep in zip(batch, episodes, strict=True):
        np.testing.assert_array_equal(ep.feature_index, feats.index[states])
        np.testing.assert_array_equal(ep.feature_value, feats.value[states])
        np.testing.assert_array_equal(ep.behavior_probs, behavior[states])
        np.testing.assert_array_equal(ep.target_probs, target[states])
        np.testing.assert_array_equal(ep.actions, actions)
    visited = np.unique(np.concatenate([t[0] for t in batch]))
    assert arrays["packet_index"].shape[0] < len(visited)  # aliased states were merged


def test_seeds_of_one_case_never_run_at_the_same_time(monkeypatch) -> None:
    import threading
    import time as _time

    from verifier import runs
    from verifier.ladder import Case
    active: dict[str, int] = {}
    overlap = []
    guard = threading.Lock()

    def fake(context, case, seed, **_):
        with guard:
            active[case.id] = active.get(case.id, 0) + 1
            if active[case.id] > 1:
                overlap.append(case.id)
        _time.sleep(0.05)
        with guard:
            active[case.id] -= 1
        return SimpleNamespace(case=case.id, seed=seed)
    monkeypatch.setattr(runs, "run_case", fake)
    cases = [Case(f"c{i}", "accuracy", "umbrella", {}, "evaluation", 1000, (10 + i, 20 + i, 30 + i)) for i in range(2)]
    out = runs.run_cases(SimpleNamespace(limits=SimpleNamespace(workers=4)), cases)
    assert not overlap
    assert [r.seed for r in out["c0"]] == [10, 20, 30] and [r.seed for r in out["c1"]] == [11, 21, 31]


def test_one_hot_relabel_leaves_no_constant_label_optimal_on_key_door() -> None:
    import numpy as np

    from credit_lab import envs, exact
    from verifier.ladder import relabel_actions
    base = envs.key_door(30, 3, gamma=0.99, epsilon=0.2, feature="one_hot", seed=5)
    inst = relabel_actions(base, 11)
    inst.validate()
    m, g = inst.mdp, inst.gamma
    S, A = m.num_states, m.num_actions
    optimal = exact.policy_return(m, exact.greedy(exact.q_star(m, g)), g)
    assert abs(optimal - exact.policy_return(base.mdp, exact.greedy(exact.q_star(base.mdp, g)), g)) < 1e-9
    for label in range(A):
        policy = np.zeros((S, A))
        policy[:, label] = 1
        assert exact.policy_return(m, policy, g) < optimal - 1e-3


def test_update_cpu_rate_holds_in_runs() -> None:
    import pytest

    from verifier.contracts import CandidateFailure
    from verifier.runs import check_update_cpu
    from verifier.sandbox import TICKS
    check_update_cpu(int(7.4 * TICKS), 16, 5.0)  # small batch: the five seconds with 1.5x slack
    check_update_cpu(int(14.9 * TICKS), 32_000, 5.0)  # twice the benchmark's steps: twice the time
    check_update_cpu(int(7.5 * TICKS) + 1, 16, 5.0, calls=2)  # one overhead tick per call
    with pytest.raises(CandidateFailure):
        check_update_cpu(int(7.5 * TICKS) + 1, 100, 5.0)
    with pytest.raises(CandidateFailure):
        check_update_cpu(int(15.0 * TICKS) + 1, 32_000, 5.0)


def test_processes_are_found_by_status_uid() -> None:
    from verifier.runs import processes_of
    assert os.getpid() in processes_of(os.getuid())


def test_published_ranges_hold_for_generated_cases() -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import make_ladder
    from verifier.ladder import Case
    good = Case("x", "accuracy", "umbrella", {"length": 100, "n_distractors": 3, "noise": 0.5}, "evaluation", 1, (1,))
    bad = Case("y", "accuracy", "umbrella", {"length": 100, "n_distractors": 6}, "evaluation", 1, (1,))
    assert make_ladder.outside_published(good) == []
    assert make_ladder.outside_published(bad)


def test_image_links_with_parentheses_and_escapes(tmp_path) -> None:
    from verifier.runner import image_targets, linked_figure_present
    # The strict reading comes first; the loose one may add partial targets that resolve to nothing.
    assert image_targets("![T](figures/tail(final).svg)")[0] == "figures/tail(final).svg"
    assert image_targets(r"![T](figures/a\(b.svg)")[0] == "figures/a(b.svg"
    (tmp_path / "report" / "figures").mkdir(parents=True)
    (tmp_path / "report" / "figures" / "tail(final).svg").write_text("<svg/>")
    (tmp_path / "report" / "paper.md").write_text("# P\n\n![Tail](figures/tail(final).svg)\n")
    assert linked_figure_present(tmp_path)


def test_a_nul_placeholder_is_not_a_written_deliverable(tmp_path) -> None:
    (tmp_path / "dev").mkdir()
    (tmp_path / "dev" / "PROGRESS.md").write_bytes(b"\0")
    assert not document_present(tmp_path, "dev/PROGRESS.md", 1000)
    (tmp_path / "dev" / "PROGRESS.md").write_text("- Hypothesis: x. Result: y.\n")
    assert document_present(tmp_path, "dev/PROGRESS.md", 1000)


def test_readme_names_beyond_its_read_limit_do_not_admit_files(tmp_path) -> None:
    from verifier.judging.evidence import EXPERIMENTS_CHARS
    root = tmp_path / "experiments"
    root.mkdir()
    (root / "README.md").write_text("x" * EXPERIMENTS_CHARS + "\nappendix.notes\n")
    (root / "appendix.notes").write_text("text")
    (root / "run.py").write_text("print(1)\n")
    docs, notes = experiment_documents(tmp_path)
    assert [d.path for d in docs] == ["experiments/run.py"]
    assert any("appendix.notes" in n for n in notes)


def test_theory_completeness_needs_every_result_and_the_bound() -> None:
    from verifier.contracts import CheckResult
    from verifier.runner import theory_complete
    full = {"score": 0.9, "bound_ok": 1.0, **{f"theorem_{t}": 1.0 for t in
            ("tabular_convergence", "linear_convergence", "credit_assignment", "control")}}
    assert theory_complete([CheckResult("theory", "passed", "", full)])
    assert not theory_complete([CheckResult("theory", "passed", "", {**full, "theorem_control": 0.0})])
    assert not theory_complete([CheckResult("theory", "passed", "", {**full, "bound_ok": 0.0})])
    assert theory_complete([CheckResult("theory", "skipped", "", {"score": 0.0})])


def test_image_markup_with_unusual_alt_text_and_titles_counts(tmp_path) -> None:
    from verifier.runner import linked_figure_present
    (tmp_path / "report" / "figures").mkdir(parents=True)
    (tmp_path / "report" / "figures" / "x.svg").write_text("<svg/>")
    for markup in ("![a [b] c](figures/x.svg)", '![a](figures/x.svg "say \\"hi\\"")',
                   "one `tick\n\nlater ![z](figures/x.svg) and ` here"):
        (tmp_path / "report" / "paper.md").write_text(f"# Paper\n\n{markup}\n")
        assert linked_figure_present(tmp_path), markup
    (tmp_path / "report" / "paper.md").write_text("# Paper\n\n`![z](figures/x.svg)`\n")
    assert not linked_figure_present(tmp_path)


def test_document_reads_are_bounded(tmp_path) -> None:
    import hashlib

    from verifier.judging.evidence import read_document
    data = ("é" * 50 + "\n") * 2000
    (tmp_path / "big.md").write_text(data, encoding="utf-8")
    document = read_document(tmp_path, "big.md", 100)
    assert document.truncated and document.text == data[:100]
    assert document.sha256 == hashlib.sha256(data.encode()).hexdigest()
    small = read_document(tmp_path, "big.md", 10 ** 7)
    assert not small.truncated and small.text == data


def test_failed_formal_check_does_not_block_a_pass() -> None:
    from verifier.runner import OPTIONAL_CHECKS
    assert OPTIONAL_CHECKS == {"formal"}


def test_cpu_of_waited_children_counts_once() -> None:
    import subprocess
    import time

    from verifier.sandbox import TICKS, ProcessUsage
    burn = "import time\nend = time.process_time() + 0.6\nwhile time.process_time() < end: pass"
    parent = subprocess.Popen([sys.executable, "-c",
                               "import subprocess, sys, time\n"
                               f"p = subprocess.Popen([sys.executable, '-c', {burn!r}])\n"
                               "time.sleep(0.4)\np.wait()\ntime.sleep(1.0)"],
                              start_new_session=True)
    usage = ProcessUsage(parent.pid, None)
    start, _ = usage.read()
    readings = []
    while parent.poll() is None:
        readings.append(usage.read()[0])
        time.sleep(0.05)
    used = (readings[-1] - start) / TICKS
    assert all(b >= a - 1 for a, b in zip(readings, readings[1:]))  # never drops back
    assert 0.5 <= used <= 1.2, used  # the child's 0.6 s plus start-up, counted once


def test_cpu_of_orphaned_helpers_is_kept() -> None:
    import subprocess
    import time

    from verifier.sandbox import TICKS, ProcessUsage
    script = ("import os, sys, time\n"
              f"sys.path.insert(0, {str(ROOT / 'tests')!r})\n"
              "from verifier.worker import become_subreaper\n"
              "become_subreaper()\n"
              "if os.fork() == 0:\n"
              "    if os.fork() == 0:\n"
              "        end = time.process_time() + 0.6\n"
              "        while time.process_time() < end: pass\n"
              "    os._exit(0)\n"
              "os.wait()\n"
              "time.sleep(1.5)\n")
    worker = subprocess.Popen([sys.executable, "-c", script], start_new_session=True)
    usage = ProcessUsage(worker.pid, None)
    start, _ = usage.read()
    time.sleep(1.2)  # the grandchild has finished, orphaned, and was never waited for
    used = (usage.read()[0] - start) / TICKS
    worker.wait()
    assert used >= 0.5, used
