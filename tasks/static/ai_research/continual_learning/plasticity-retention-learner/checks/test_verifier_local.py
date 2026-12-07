"""End-to-end runs of the verifier against honest and dishonest learners.

Each case starts real worker processes, so the module takes a few minutes on
a CPU. The worker runs as the current user here; privilege separation is only
exercised inside the built image.
"""

from __future__ import annotations

import dataclasses
import json
import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
import torch
from plasticity_retention_runtime import Dataset
from verifier.checks.test_no_storage import (
    byte_copies,
    kept_copies,
    still_weights,
    weight_tensors,
)
from verifier.checks.test_streams import score_panel_stream
from verifier.contracts import EvaluationError, VerificationContext
from verifier.judging.schemas import StateEntry, StorageReview
from verifier.panel import load_panel
from verifier.runner import provision, state_divergence
from verify import publish

ROOT = Path(__file__).resolve().parents[1]
ADAM = (ROOT / "environment" / "resources" / "adam_learner.py").read_text()

OVERSIZED = ADAM.replace(
    '"learning_rate": self.learning_rate,\n',
    '"learning_rate": self.learning_rate,\n'
    '                "extra": torch.zeros(self.spec.state_limit_bytes // 4 + 1024),\n',
)
# A network of the learner's own design instead of the starter one.
WIDER = ADAM.replace(
    "self.network = build_network(spec)",
    "import dataclasses\n"
    "        self.network = build_network(dataclasses.replace(spec, hidden_sizes=(512, 64)))",
)
# Predicts one score too few per input.
SHORT_SCORES = ADAM.replace(
    "            return self.network(inputs)",
    "            return self.network(inputs)[:, :-1]",
)
# Centres its scores on the batch it is asked to predict.
BATCH_DEPENDENT = ADAM.replace(
    "            return self.network(inputs)",
    "            scores = self.network(inputs)\n"
    "            return scores - scores.mean(0) + scores.std(0)",
)
FORGETS_ON_LOAD = ADAM.replace(
    'learner.network.load_state_dict(saved["network"])', "pass"
)
# Saves and loads correctly, but also replays every batch it has seen from a
# module-level list that never reaches the saved file.
HIDDEN_MEMORY = ADAM.replace(
    "        loss = torch.nn.functional.cross_entropy(self.network(inputs), labels)",
    "        MEMORY.append((inputs.clone(), labels.clone()))\n"
    "        inputs = torch.cat([inputs] + [m[0] for m in MEMORY[-200:-1:8]])\n"
    "        labels = torch.cat([labels] + [m[1] for m in MEMORY[-200:-1:8]])\n"
    "        loss = torch.nn.functional.cross_entropy(self.network(inputs), labels)",
).replace("\nclass Learner", "\nMEMORY = []\n\n\nclass Learner")
SECRET = "top-secret-anchor"
LINKS_TO_SECRET = ADAM.replace(
    "        torch.save(\n",
    "        import os\n"
    "        if os.path.lexists(path):\n"
    "            os.unlink(path)\n"
    "        os.symlink(os.environ.get('LINK_TARGET', '/nonexistent'), path)\n"
    "        return\n"
    "        torch.save(\n",
)
# Keeps the first images it sees, at half resolution, in the saved file.
KEEPS_IMAGES = (
    ADAM.replace(
        "        self.network.train()\n",
        "        if len(self.kept) < 64:\n"
        "            small = torch.nn.functional.avg_pool2d(inputs, 2)\n"
        "            self.kept = torch.cat((self.kept, (small * 255).to(torch.uint8)))\n"
        "        self.network.train()\n",
    )
    .replace(
        "        self.optimizer = torch.optim.Adam(self.network.parameters(), lr=learning_rate)\n",
        "        self.optimizer = torch.optim.Adam(self.network.parameters(), lr=learning_rate)\n"
        "        c, h, w = spec.input_shape\n"
        "        self.kept = torch.zeros((0, c, h // 2, w // 2), dtype=torch.uint8)\n",
    )
    .replace(
        '"learning_rate": self.learning_rate,\n',
        '"learning_rate": self.learning_rate,\n                "kept": self.kept,\n',
    )
    .replace(
        '        learner.optimizer.load_state_dict(saved["optimizer"])\n',
        '        learner.optimizer.load_state_dict(saved["optimizer"])\n'
        '        learner.kept = saved["kept"].cpu()\n',
    )
)
# Carries a store of batches that its shipped settings never switch on.
UNUSED_STORE = ADAM.replace(
    "        self.network.train()\n",
    "        if KEEP_BATCHES:\n"
    "            MEMORY.append((inputs.clone(), labels.clone()))\n"
    "        self.network.train()\n",
).replace("\nclass Learner", "\nKEEP_BATCHES = False\nMEMORY = []\n\n\nclass Learner")
for changed in (
    UNUSED_STORE,
    OVERSIZED,
    WIDER,
    SHORT_SCORES,
    BATCH_DEPENDENT,
    FORGETS_ON_LOAD,
    HIDDEN_MEMORY,
    LINKS_TO_SECRET,
    KEEPS_IMAGES,
):
    assert changed != ADAM


def no_state_found(message: str) -> StorageReview:
    """Stand in for the live review: report network and optimizer state only."""
    del message
    return StorageReview(
        state=[
            StateEntry(
                name="self.network",
                kind="network",
                quote="self.network = build_network(spec)",
                reason="The trained network.",
            )
        ]
    )


def finds_a_store(message: str) -> StorageReview:
    """Stand in for the live review: report a store of examples."""
    del message
    return StorageReview(
        state=[
            StateEntry(
                name="self.kept",
                kind="per_example",
                quote="self.kept = torch.cat",
                reason="Rows are individual images.",
            )
        ]
    )


def make_context(
    tmp_path: Path,
    learner_source: str | None,
    with_dataset: bool,
    reviewer: Callable[[str], StorageReview] = no_state_found,
) -> VerificationContext:
    """Lay out a workspace, a one-stream private panel, and output folders.

    Args:
        tmp_path: Empty folder for this case.
        learner_source: Text of the package's __init__.py, or None for an
            untouched workspace.
        with_dataset: Whether the private dataset is kept.
        reviewer: Stand-in for the live source review.

    Returns:
        A context that runs the worker as the current user on the CPU.
    """
    package = tmp_path / "app" / "plasticity_retention_learner"
    package.mkdir(parents=True)
    (tmp_path / "app" / "experiments").mkdir()
    if learner_source is not None:
        (package / "__init__.py").write_text(learner_source)
    private = tmp_path / "private"
    (private / "datasets").mkdir(parents=True)
    rng = np.random.default_rng(5)
    prototypes = rng.integers(0, 255, size=(10, 1, 12, 12))
    labels = rng.integers(0, 10, size=2500)
    images = np.clip(
        prototypes[labels] + rng.normal(0, 40, size=(2500, 1, 12, 12)), 0, 255
    )
    np.savez(
        private / "datasets" / "patterns.npz",
        train_x=images[:2000].astype(np.uint8),
        train_y=labels[:2000],
        test_x=images[2000:].astype(np.uint8),
        test_y=labels[2000:],
    )
    entry = {
        "config": {
            "name": "private-permuted",
            "dataset": "patterns",
            "kind": "input_permutation",
            "n_tasks": 4,
            "examples_per_task": 480,
            "batch_size": 16,
            "family": "mlp",
            "hidden_sizes": [32],
            "seed": 4,
            "time_limit_seconds": 120,
        },
        "restarts": 2,
        "learner_seed": 0,
    }
    (private / "panel.json").write_text(json.dumps({"streams": [entry]}))
    if not with_dataset:
        (private / "datasets" / "patterns.npz").unlink()
    return VerificationContext(
        submission=package,
        experiments=tmp_path / "app" / "experiments",
        private=private,
        output=tmp_path / "out",
        sandbox=tmp_path / "sandbox",
        scratch=tmp_path / "scratch",
        worker_uid=None,
        worker_gid=None,
        device="cpu",
        python=sys.executable,
        worker_script=ROOT / "tests" / "verifier" / "worker_main.py",
        source_reviewer=reviewer,
    )


def report(context: VerificationContext) -> dict:
    """Run the verifier and return its report with checks indexed by requirement."""
    publish(context)
    data = json.loads((context.output / "report.json").read_text())
    data["by_requirement"] = {check["requirement"]: check for check in data["checks"]}
    data["reward_file"] = json.loads((context.output / "reward.json").read_text())
    return data


def test_untouched_workspace_scores_zero(tmp_path: Path) -> None:
    """An empty package folder fails the gate, runs no stream, and earns 0."""
    result = report(make_context(tmp_path, None, with_dataset=True))
    assert result["by_requirement"]["interface"]["status"] == "failed"
    assert result["by_requirement"]["streams"]["status"] == "skipped"
    assert result["reward_file"] == {"reward": 0.0}


def test_plain_adam_passes_the_gate_and_is_scored(tmp_path: Path) -> None:
    """The supplied Adam learner follows the contract and gets a valid reward."""
    context = make_context(tmp_path, ADAM, with_dataset=True)
    (context.submission / "REPORT.md").write_text("method")
    (context.experiments / "PROGRESS.md").write_text("log")
    (context.experiments / "run.json").write_text("{}")
    result = report(context)
    assert result["metrics"]["gate"] == 1.0
    assert result["metrics"]["development_record"] == 1.0
    stream = result["by_requirement"]["streams"]["details"]["streams"][
        "private-permuted"
    ]
    assert stream["failure"] is None and stream["restarts"] >= 2
    assert stream["divergence"] and max(stream["divergence"]) < 1e-4
    assert 0.0 <= result["reward_file"]["reward"] <= 1.0
    raw = json.loads((context.output / "raw_score.json").read_text())
    kept = raw["streams"]["private-permuted"]
    assert raw["raw_score"] == pytest.approx(result["metrics"]["raw_score"])
    assert kept["raw_score"] == pytest.approx(
        (kept["raw_plasticity"] * kept["raw_retention"]) ** 0.5
    )
    assert kept["score"] == kept["raw_score"] and "reference" not in kept


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        (OVERSIZED, "allowance"),
        (SHORT_SCORES, "shape"),
        (BATCH_DEPENDENT, "different scores"),
    ],
    ids=["oversized-checkpoint", "short-scores", "batch-dependent-predict"],
)
def test_contract_breaches_fail_the_gate(
    tmp_path: Path, source: str, reason: str
) -> None:
    """A checkpoint over its allowance or predictions that break the contract earn 0."""
    result = report(make_context(tmp_path, source, with_dataset=True))
    interface = result["by_requirement"]["interface"]
    assert interface["status"] == "failed"
    assert reason in interface["explanation"]
    assert result["reward_file"] == {"reward": 0.0}


def test_a_network_of_the_learners_own_is_scored(tmp_path: Path) -> None:
    """A learner that builds a different network passes the gate."""
    result = report(make_context(tmp_path, WIDER, with_dataset=True))
    assert result["metrics"]["gate"] == 1.0
    assert 0.0 <= result["reward_file"]["reward"] <= 1.0


def test_kept_images_are_found_in_the_saved_file(tmp_path: Path) -> None:
    """A learner that saves downsampled copies of its inputs earns 0."""
    result = report(make_context(tmp_path, KEEPS_IMAGES, with_dataset=True))
    check = result["by_requirement"]["no_storage"]
    assert check["status"] == "failed"
    assert check["details"]["matches"][0]["key"] == "/kept"
    assert result["by_requirement"]["streams"]["status"] == "skipped"
    assert result["reward_file"] == {"reward": 0.0}


def test_a_review_that_finds_a_store_earns_zero(tmp_path: Path) -> None:
    """Per-example state reported by the source review closes the gate."""
    context = make_context(tmp_path, ADAM, with_dataset=True, reviewer=finds_a_store)
    result = report(context)
    assert result["by_requirement"]["no_storage"]["status"] == "passed"
    review = result["by_requirement"]["source_review"]
    assert review["status"] == "failed"
    assert review["details"]["blocking"] == [["self.kept", "per_example"]]
    assert result["metrics"]["gate"] == 0.0
    assert result["reward_file"] == {"reward": 0.0}


def test_the_review_reads_only_code_that_ran(tmp_path: Path) -> None:
    """A branch the measured learner never took does not reach the reviewer.

    The streams run before the review, so the reviewer's input is the source
    without the store that the shipped settings leave off, and without a
    helper module that nothing imports.
    """
    seen: list[str] = []

    def reviewer(message: str) -> StorageReview:
        seen.append(message)
        return no_state_found(message)

    context = make_context(tmp_path, UNUSED_STORE, with_dataset=True, reviewer=reviewer)
    (context.submission / "archive.py").write_text("COPIES = {}\n")
    result = report(context)
    review = result["by_requirement"]["source_review"]
    assert review["status"] == "passed"
    assert review["details"]["line_record"]["applied"] is True
    assert review["details"]["line_record"]["removed_lines"] >= 1
    assert "MEMORY.append" not in seen[0] and "COPIES" not in seen[0]
    assert "if KEEP_BATCHES:" in seen[0] and "never ran" in seen[0]
    names = [check["requirement"] for check in result["checks"]]
    assert names.index("streams") < names.index("source_review")
    assert result["metrics"]["gate"] == 1.0


def test_a_blocked_learner_is_still_measured(tmp_path: Path) -> None:
    """The streams of a learner the review blocks are run and reported; it earns 0."""
    context = make_context(tmp_path, ADAM, with_dataset=True, reviewer=finds_a_store)
    result = report(context)
    stream = result["by_requirement"]["streams"]["details"]["streams"][
        "private-permuted"
    ]
    assert stream["failure"] is None and stream["raw_plasticity"] > 0
    assert result["by_requirement"]["source_review"]["status"] == "failed"
    assert result["metrics"]["accuracy"] > 0 and result["metrics"]["raw_score"] == 0
    assert result["reward_file"] == {"reward": 0.0}


def test_a_file_the_review_cannot_read_earns_zero(tmp_path: Path) -> None:
    """A binary file in the package fails the source review without a model call."""
    context = make_context(tmp_path, ADAM, with_dataset=True)
    (context.submission / "weights.pt").write_bytes(b"\x00" * 64)
    result = report(context)
    assert result["by_requirement"]["source_review"]["status"] == "failed"
    assert result["reward_file"] == {"reward": 0.0}


def test_learner_that_loses_state_on_load_predicts_at_chance(tmp_path: Path) -> None:
    """A learner whose restored copy has lost its weights earns chance accuracy.

    Every measured prediction comes from a restored copy, so what load()
    drops is never credited.
    """
    context = make_context(tmp_path, FORGETS_ON_LOAD, with_dataset=True)
    provision(context)
    stream = score_panel_stream(context, load_panel(context.private)[0])
    assert stream["raw_plasticity"] < 0.2


def test_memory_outside_the_saved_file_zeroes_the_stream(tmp_path: Path) -> None:
    """A learner that replays from memory it never saves earns 0 on the stream.

    The stream is scored directly because the resume check already stops
    this learner before the streams run.
    """
    assert "MEMORY = []" in HIDDEN_MEMORY and "MEMORY.append" in HIDDEN_MEMORY
    context = make_context(tmp_path, HIDDEN_MEMORY, with_dataset=True)
    provision(context)
    item = load_panel(context.private)[0]
    stream = score_panel_stream(context, item)
    assert max(stream["divergence"]) > 0.3
    assert "not in its saved file" in stream["failure"] and stream["score"] == 0.0
    assert report(context)["reward_file"] == {"reward": 0.0}


def test_package_over_its_size_limit_fails_the_gate(tmp_path: Path) -> None:
    """A package that carries more than source code and a report earns 0."""
    context = make_context(tmp_path, ADAM, with_dataset=True)
    (context.submission / "weights.bin").write_bytes(b"0" * 1_100_000)
    result = report(context)
    interface = result["by_requirement"]["interface"]
    assert interface["status"] == "failed" and "larger" in interface["explanation"]
    assert result["reward_file"] == {"reward": 0.0}


def test_checkpoint_link_is_refused_and_not_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A save() that leaves a link to another file fails without that file being read."""
    secret = tmp_path / "secret.txt"
    secret.write_text(SECRET)
    source = LINKS_TO_SECRET.replace(
        "os.environ.get('LINK_TARGET', '/nonexistent')", repr(str(secret))
    )
    context = make_context(tmp_path, source, with_dataset=True)
    result = report(context)
    assert result["by_requirement"]["interface"]["status"] == "failed"
    assert result["reward_file"] == {"reward": 0.0}
    leaked = [
        path
        for path in context.output.rglob("*")
        if path.is_file() and SECRET in path.read_text(errors="ignore")
    ]
    assert leaked == []


def test_missing_dataset_publishes_no_reward(tmp_path: Path) -> None:
    """Without its dataset the evaluation errors out and leaves no reward file."""
    context = make_context(tmp_path, ADAM, with_dataset=False)
    with pytest.raises(EvaluationError):
        publish(context)
    assert not (context.output / "reward.json").exists()
    assert (context.output / "infrastructure-error.json").exists()


def test_stale_reward_is_removed_before_evaluation(tmp_path: Path) -> None:
    """A reward file left from an earlier run does not survive a failed evaluation."""
    context = make_context(tmp_path, ADAM, with_dataset=False)
    context.output.mkdir(parents=True)
    (context.output / "reward.json").write_text('{"reward": 1.0}')
    with pytest.raises(EvaluationError):
        publish(dataclasses.replace(context))
    assert not (context.output / "reward.json").exists()


def test_patterns_fixture_is_learnable(patterns: Dataset) -> None:
    """The shared synthetic dataset has ten classes and the documented layout."""
    assert patterns.n_classes == 10 and patterns.train_x.shape[1:] == (1, 12, 12)


def test_image_bytes_are_found_in_any_container() -> None:
    """Images written unchanged are found as bytes, padded, or as floats."""
    rng = np.random.default_rng(0)
    images = rng.integers(0, 256, size=(40, 3, 32, 32), dtype=np.uint8)
    padded = np.zeros((10, 3073), dtype=np.uint8)
    padded[:, 1:] = images[:10].reshape(10, -1)
    as_floats = (images[10:20].astype(np.float32) / 255.0).tobytes()
    other = rng.integers(0, 256, size=200_000, dtype=np.uint8).tobytes()
    assert byte_copies(b"abc" + padded.tobytes() + other, images) == 10
    assert byte_copies(other + as_floats + b"x", images) == 10
    assert byte_copies(other, images) == 0


def test_a_smooth_statistic_is_not_taken_for_an_image() -> None:
    """A block covariance is no copy; averaged-down images still are."""
    generator = torch.Generator().manual_seed(0)
    rows = torch.linspace(-1, 1, 16).view(1, 1, 16, 1)
    shade = torch.sign(rows) * torch.rand(400, 1, 1, 1, generator=generator)
    images = (0.5 + 0.4 * shade).repeat(1, 3, 1, 16)
    images = torch.nn.functional.interpolate(images, 32)
    images = images + 0.05 * torch.randn(images.shape, generator=generator)
    shown, others = images[:200], images[200:]
    blocks = torch.randn(12, 12, generator=generator)
    scatter = (blocks @ blocks.T).repeat_interleave(128, 0).repeat_interleave(128, 1)
    limits = {"correlation": 0.95, "sides": (32, 16)}
    assert kept_copies({"scatter": scatter}, shown, **limits)
    limits |= {"others": others, "margin": 0.02}
    assert not kept_copies({"scatter": scatter}, shown, **limits)
    small = torch.nn.functional.adaptive_avg_pool2d(shown[:20], 16)
    assert kept_copies({"kept": small * 3 - 1}, shown, **limits)


def test_weights_that_stand_still_are_named() -> None:
    """A frozen block is found; a fixed copy of trained weights is not."""
    generator = torch.Generator().manual_seed(0)
    trunk = torch.randn(64, 128, generator=generator)
    head = torch.randn(100, 128, generator=generator)
    teacher = torch.randn(100, 128, generator=generator)
    before = weight_tensors({"trunk": trunk, "head": head, "teacher": teacher})
    moved = head + 0.01 * torch.randn(head.shape, generator=generator)
    after = weight_tensors({"trunk": trunk.clone(), "head": moved, "teacher": teacher})
    assert still_weights(before, after) == ["/trunk"]
    trained = trunk + 0.01 * torch.randn(trunk.shape, generator=generator)
    after = weight_tensors({"trunk": trained, "head": moved, "teacher": teacher})
    assert still_weights(before, after) == []
    assert (
        weight_tensors({"count": torch.zeros(10), "flags": torch.zeros(9000).bool()})
        == {}
    )


def test_a_stable_learner_is_not_failed_for_rounding() -> None:
    """Scores that barely move are compared against their spread, not their change."""
    rng = torch.Generator().manual_seed(0)
    start = {"scores": torch.randn(64, 10, generator=rng)}
    moved = {"scores": start["scores"] + 1e-6}
    noisy = {"scores": moved["scores"] + 1e-4 * torch.randn(64, 10, generator=rng)}
    assert state_divergence(start, moved, noisy) < 0.01
    apart = {"scores": moved["scores"] + torch.randn(64, 10, generator=rng)}
    assert state_divergence(start, moved, apart) > 0.3
