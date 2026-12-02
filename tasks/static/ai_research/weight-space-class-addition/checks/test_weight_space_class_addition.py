"""Author-side checks of the protocol, the learners and the grader.

Need torch and numpy; the end-to-end tests also need the data built by
scripts/build_assets.py and are skipped without it. Run from the repository root:

    python -m pytest tasks/static/ai_research/weight-space-class-addition/checks
"""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

TASK = Path(__file__).resolve().parents[1]
APP = TASK / "environment" / "app"
DATA = TASK / "environment" / "data" / "cifar10_train.npz"


def load(name: str, path: Path) -> ModuleType:
    """Import a file as a module under a private name."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_protocol_copies_match() -> None:
    """The verifier runs the same protocol file the candidate is given."""
    assert (APP / "protocol.py").read_bytes() == (
        TASK / "tests" / "protocol.py"
    ).read_bytes()


def test_instruction_states_the_protocol_constants() -> None:
    """Numbers in the instruction agree with protocol.py, the base learner and the grader."""
    pytest.importorskip("torch")
    sys.path.insert(0, str(APP))
    protocol = load("wsca_protocol", APP / "protocol.py")
    base = load("wsca_base", APP / "base_learner.py")
    text = (TASK / "instruction.md").read_text()
    verify = (TASK / "tests" / "verify.py").read_text()
    assert (protocol.INCREMENTS, protocol.CLASSES_PER_INCREMENT) == (5, 2)
    assert (protocol.EPOCHS, protocol.BATCH, protocol.VALIDATION_PER_CLASS) == (
        200,
        90,
        500,
    )
    assert (
        "200 epochs" in text
        and "mini-batches of 90" in text
        and "500 images per class" in text
    )
    assert base.LR == 0.03 and "starts at 0.03" in text
    assert "INCREMENT_TIMEOUT_SEC = 1500" in verify and "within 25 minutes" in text
    assert "MAX_LEARNER_BYTES = 1_000_000" in verify and "1,000,000 bytes" in text
    assert "SEEDS = (101, 102, 103)" in verify and "three class orders" in text
    assert "reward = clip((A - S) / (C - S), 0, 1)" in text


def test_dockerfiles_do_not_copy_author_material() -> None:
    """Neither image copies checks, scripts, the solution, the README or experiments."""
    for name in ("environment/Dockerfile", "tests/Dockerfile"):
        text = (TASK / name).read_text()
        for banned in (
            "checks",
            "scripts",
            "solution",
            "README",
            "experiment",
            "common",
        ):
            assert banned not in text, (name, banned)
    agent = (TASK / "environment" / "Dockerfile").read_text()
    assert "cifar10_test" not in agent and "reference" not in agent


def test_reward_formula_and_reference_guards(tmp_path: Path) -> None:
    """Scratch level scores 0, the reference level 1; unusable anchors are grader faults."""
    pytest.importorskip("torch")
    import os

    os.environ["WSCA_PROTOCOL_DIR"] = str(APP)
    verify = load("wsca_verify", TASK / "tests" / "verify.py")
    assert verify.reward_from(0.50, 0.50, 0.60) == 0.0
    assert verify.reward_from(0.45, 0.50, 0.60) == 0.0
    assert verify.reward_from(0.55, 0.50, 0.60) == pytest.approx(0.5)
    assert verify.reward_from(0.70, 0.50, 0.60) == 1.0
    ref = tmp_path / "reference.json"
    rows = {"101": [0.5] * 5}
    ref.write_text(
        json.dumps({"epochs": 200, "scratch": rows, "continual_backprop": rows})
    )
    with pytest.raises(verify.EvaluationError):
        verify.read_reference(ref, (101,), 200)
    better = {"101": [0.6] * 5}
    ref.write_text(
        json.dumps({"epochs": 200, "scratch": rows, "continual_backprop": better})
    )
    assert verify.read_reference(ref, (101,), 200) == pytest.approx((0.5, 0.6))
    with pytest.raises(verify.EvaluationError):
        verify.read_reference(ref, (101,), 100)
    with pytest.raises(verify.EvaluationError):
        verify.read_reference(ref, (999,), 200)
    with pytest.raises(verify.EvaluationError):
        verify.read_reference(tmp_path / "absent.json", (101,), 200)


def test_validation_split_does_not_depend_on_other_classes(tmp_path: Path) -> None:
    """A file holding only some classes gives those classes the same split as the full file."""
    np = pytest.importorskip("numpy")
    torch = pytest.importorskip("torch")
    protocol = load("wsca_protocol2", APP / "protocol.py")
    protocol.VALIDATION_PER_CLASS = 5
    rng = np.random.default_rng(0)
    images = rng.integers(0, 255, (200, 32, 32, 3), dtype=np.uint8)
    labels = np.repeat(np.arange(10), 20)
    full, part = tmp_path / "full.npz", tmp_path / "part.npz"
    np.savez(full, images=images, labels=labels)
    keep = np.isin(labels, [3, 7])
    np.savez(part, images=images[keep], labels=labels[keep])
    a, b = (
        protocol.load_split(str(full), 9, "cpu"),
        protocol.load_split(str(part), 9, "cpu"),
    )
    sel = torch.isin(a["val_y"], torch.tensor([3, 7]))
    assert torch.equal(a["val_x"][sel], b["val_x"]) and torch.equal(
        a["val_y"][sel], b["val_y"]
    )


@pytest.mark.parametrize(
    "learner",
    [
        "environment/app/base_learner.py",
        "solution/learner.py",
        "scripts/reference_learners/scratch_learner.py",
    ],
)
def test_learners_run_through_the_protocol(learner: str, tmp_path: Path) -> None:
    """Each shipped learner completes two increments of one epoch and saves loadable weights."""
    torch = pytest.importorskip("torch")
    np = pytest.importorskip("numpy")
    if not DATA.exists():
        pytest.skip("environment/data is generated by scripts/build_assets.py")
    sys.path.insert(0, str(APP))
    protocol = load("wsca_protocol3", APP / "protocol.py")
    protocol.VALIDATION_PER_CLASS = 50
    d = np.load(DATA)
    small = tmp_path / "small.npz"
    np.savez(small, images=d["images"][::10], labels=d["labels"][::10])
    for k in (1, 2):
        row = protocol.run_increment(
            str(TASK / learner), 5, tmp_path / "run", k, 1, str(small), "cpu"
        )
        assert 0.0 <= row["validation_accuracy"] <= 1.0
        state = torch.load(tmp_path / "run" / f"increment_{k}.pt", weights_only=True)
        protocol.Net().load_state_dict(state, strict=True)
