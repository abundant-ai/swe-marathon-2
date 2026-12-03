"""Author-side checks of the protocol, the learners and the grader.

Need torch and numpy; the end-to-end test also needs the data built by scripts/build_assets.py and is
skipped without it. Run from the repository root:

    python -m pytest tasks/static/ai_research/weight-space-class-addition-cifar100/checks
"""

import importlib.util
import json
import os
import sys
from pathlib import Path
from types import ModuleType

import pytest

TASK = Path(__file__).resolve().parents[1]
APP = TASK / "environment" / "app"
DATA = TASK / "environment" / "data" / "cifar100_train.npz"


def load(name: str, path: Path) -> ModuleType:
    """Import a file as a module under a private name."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_verify() -> ModuleType:
    """Import the grader against the task's own protocol copy."""
    os.environ["PLASTICITY_PROTOCOL_DIR"] = str(APP)
    sys.modules.pop("protocol", None)
    return load("c100_verify", TASK / "tests" / "verify.py")


def test_protocol_copies_match() -> None:
    """The verifier runs the same protocol file the candidate is given."""
    assert (APP / "protocol.py").read_bytes() == (TASK / "tests" / "protocol.py").read_bytes()


def test_instruction_states_the_protocol_constants() -> None:
    """Numbers in the instruction agree with protocol.py, the base learner, the grader and the reference."""
    pytest.importorskip("torch")
    protocol = load("c100_protocol", APP / "protocol.py")
    base = load("c100_base", APP / "base_learner.py")
    verify = load_verify()
    text = (TASK / "instruction.md").read_text()
    ref = json.loads((TASK / "tests" / "reference.json").read_text())
    assert (protocol.CLASSES, protocol.INCREMENTS, protocol.CLASSES_PER_INCREMENT) == (100, 20, 5)
    assert (protocol.EPOCHS, protocol.BATCH, protocol.VALIDATION_PER_CLASS) == (200, 90, 50)
    assert "200 epochs" in text and "mini-batches of 90" in text and "50 images per class" in text
    assert base.LR == 0.1 and "starts at 0.1" in text
    assert [verify.increment_timeout(k) for k in (1, 20)] == [400, 2300] and "300 + 100 k seconds" in text
    assert verify.MAX_LEARNER_BYTES == 1_000_000 and "1,000,000 bytes" in text
    assert (ref["first_scored_increment"], ref["low_points"], ref["high_points"]) == (20, -4.67, 0.0)
    assert round(ref["scratch"][19], 4) == 0.7521 and "`S` =\n0.7521" in text and "`B` = 0.7054" in text
    assert verify.score([0.0] * 19 + [0.7054], ref)[1] == pytest.approx(0.0, abs=1e-3)
    assert verify.score([0.0] * 19 + [0.7521], ref)[1] == pytest.approx(1.0, abs=1e-3)
    assert "reward = clip((A - B) / (S - B), 0, 1)" in text
    assert ref["status"] == "ready" and ref["epochs"] == protocol.EPOCHS and len(ref["scratch"]) == 20
    toml = (TASK / "task.toml").read_text()
    assert "timeout_sec = 28800" in toml and "8 hours" in text
    assert toml.count('gpu_types = ["A100"]') == 2 and "A100" in text


def test_dockerfiles_do_not_copy_author_material() -> None:
    """Neither image copies checks, scripts, the solution, the README or experiments."""
    for name in ("environment/Dockerfile", "tests/Dockerfile"):
        text = (TASK / name).read_text()
        for banned in ("checks", "scripts", "solution", "README", "experiment", "common"):
            assert banned not in text, (name, banned)
    agent = (TASK / "environment" / "Dockerfile").read_text()
    assert "cifar100_test" not in agent and "reference" not in agent and "private" not in agent


def test_reward_formula_and_reference_guards(tmp_path: Path) -> None:
    """From-scratch level scores 0, the high anchor 1, only scored increments count; bad references are faults."""
    pytest.importorskip("torch")
    verify = load_verify()
    ref = {"status": "ready", "epochs": 200, "seed": 0, "scratch": [0.5] * 20}
    ref.update(first_scored_increment=11, low_points=0.0, high_points=2.0)
    assert verify.score([0.5] * 20, ref) == pytest.approx((0.0, 0.0))
    assert verify.score([0.9] * 10 + [0.45] * 10, ref)[1] == 0.0
    assert verify.score([0.0] * 10 + [0.51] * 10, ref) == pytest.approx((1.0, 0.5))
    assert verify.score([0.6] * 20, ref)[1] == 1.0
    path = tmp_path / "reference.json"
    path.write_text(json.dumps(ref))
    assert verify.read_reference(path, 200, 20)["seed"] == 0
    with pytest.raises(verify.EvaluationError):
        verify.read_reference(path, 100, 20)
    with pytest.raises(verify.EvaluationError):
        verify.read_reference(tmp_path / "absent.json", 200, 20)
    for change in ({"status": "pending"}, {"high_points": 0.0}, {"scratch": [0.5] * 19}, {"scratch": [0.0] * 20}):
        path.write_text(json.dumps({**ref, **change}))
        with pytest.raises(verify.EvaluationError):
            verify.read_reference(path, 200, 20)


def test_missing_learner_scores_zero_and_missing_data_is_a_fault(tmp_path: Path, monkeypatch) -> None:
    """A missing submission is graded 0; missing private data leaves no reward file."""
    pytest.importorskip("torch")
    if not (TASK / "tests" / "private" / "cifar100_test.npz").exists():
        pytest.skip("tests/private is generated by scripts/build_assets.py")
    verify = load_verify()
    logs = tmp_path / "logs"
    argv = ["verify.py", str(tmp_path / "none.py"), "--logs", str(logs), "--work", str(tmp_path / "w")]
    monkeypatch.setattr(sys, "argv", [*argv, "--private", str(TASK / "tests" / "private")])
    assert verify.main() == 0
    assert json.loads((logs / "reward.json").read_text()) == {"reward": 0.0}
    monkeypatch.setattr(sys, "argv", [*argv, "--private", str(tmp_path / "empty")])
    assert verify.main() == 2
    assert not (logs / "reward.json").exists() and (logs / "error.txt").exists()


def test_validation_split_does_not_depend_on_other_classes(tmp_path: Path) -> None:
    """A file holding only some classes gives those classes the same split as the full file."""
    np = pytest.importorskip("numpy")
    torch = pytest.importorskip("torch")
    protocol = load("c100_protocol2", APP / "protocol.py")
    protocol.VALIDATION_PER_CLASS = 5
    rng = np.random.default_rng(0)
    images = rng.integers(0, 255, (200, 32, 32, 3), dtype=np.uint8)
    labels = np.repeat(np.arange(10), 20)
    full, part = tmp_path / "full.npz", tmp_path / "part.npz"
    np.savez(full, images=images, labels=labels)
    keep = np.isin(labels, [3, 7])
    np.savez(part, images=images[keep], labels=labels[keep])
    a, b = protocol.load_split(str(full), 9, "cpu"), protocol.load_split(str(part), 9, "cpu")
    sel = torch.isin(a["val_y"], torch.tensor([3, 7]))
    assert torch.equal(a["val_x"][sel], b["val_x"]) and torch.equal(a["val_y"][sel], b["val_y"])


@pytest.mark.parametrize(
    "learner",
    [
        "environment/app/base_learner.py",
        "solution/learner.py",
        "scripts/reference_learners/scratch_learner.py",
        "scripts/reference_learners/shrink_perturb_learner.py",
    ],
)
def test_learners_run_through_the_protocol(learner: str, tmp_path: Path) -> None:
    """Each shipped learner completes two increments of one epoch and saves loadable weights."""
    torch = pytest.importorskip("torch")
    np = pytest.importorskip("numpy")
    if not DATA.exists():
        pytest.skip("environment/data is generated by scripts/build_assets.py")
    sys.modules.pop("protocol", None)
    sys.path.insert(0, str(APP))
    protocol = load("c100_protocol3", APP / "protocol.py")
    protocol.VALIDATION_PER_CLASS = 5
    d = np.load(DATA)
    small = tmp_path / "small.npz"
    np.savez(small, images=d["images"][::10], labels=d["labels"][::10])
    for k in (1, 2):
        row = protocol.run_increment(str(TASK / learner), 5, tmp_path / "run", k, 1, str(small), "cpu")
        assert 0.0 <= row["validation_accuracy"] <= 1.0
        state = torch.load(tmp_path / "run" / f"increment_{k}.pt", weights_only=True)
        protocol.Net().load_state_dict(state, strict=True)
