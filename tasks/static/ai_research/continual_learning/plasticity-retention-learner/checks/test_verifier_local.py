"""End-to-end runs of the verifier against honest and dishonest learners.

Each case starts real worker processes, so the module takes a few minutes on
a CPU. The worker runs as the current user here; privilege separation is only
exercised inside the built image.
"""

from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

import numpy as np
import pytest
from plasticity_retention_runtime import Dataset
from verifier.checks.test_streams import score_panel_stream
from verifier.contracts import EvaluationError, VerificationContext
from verifier.panel import load_panel
from verifier.runner import provision
from verify import publish

ROOT = Path(__file__).resolve().parents[1]
ADAM = (ROOT / "environment" / "resources" / "adam_learner.py").read_text()

OVERSIZED = ADAM.replace(
    '"learning_rate": self.learning_rate,\n',
    '"learning_rate": self.learning_rate,\n'
    '                "extra": torch.zeros(self.spec.state_limit_bytes // 4 + 1024),\n',
)
WIDER = ADAM.replace(
    "self.network = build_network(spec)",
    "import dataclasses\n"
    "        self.network = build_network(dataclasses.replace(spec, hidden_sizes=(512,)))",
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
for changed in (OVERSIZED, WIDER, FORGETS_ON_LOAD, HIDDEN_MEMORY, LINKS_TO_SECRET):
    assert changed != ADAM


def make_context(
    tmp_path: Path, learner_source: str | None, with_references: bool
) -> VerificationContext:
    """Lay out a workspace, a one-stream private panel, and output folders.

    Args:
        tmp_path: Empty folder for this case.
        learner_source: Text of the package's __init__.py, or None for an
            untouched workspace.
        with_references: Whether the panel's stream has references.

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
    reference = {
        "plasticity_floor": 0.2,
        "plasticity_ceiling": 0.9,
        "retention_floor": 0.1,
        "retention_ceiling": 0.9,
    }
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
        "reference": reference if with_references else None,
    }
    (private / "panel.json").write_text(json.dumps({"streams": [entry]}))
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
    result = report(make_context(tmp_path, None, with_references=True))
    assert result["by_requirement"]["interface"]["status"] == "failed"
    assert result["by_requirement"]["streams"]["status"] == "skipped"
    assert result["reward_file"] == {"reward": 0.0}


def test_plain_adam_passes_the_gate_and_is_scored(tmp_path: Path) -> None:
    """The supplied Adam learner follows the contract and gets a valid reward."""
    context = make_context(tmp_path, ADAM, with_references=True)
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
    assert set(kept["reference"]) >= {"plasticity_floor", "retention_ceiling"}


@pytest.mark.parametrize(
    ("source", "reason"),
    [(OVERSIZED, "allowance"), (WIDER, "shape")],
    ids=["oversized-checkpoint", "wider-network"],
)
def test_contract_breaches_fail_the_gate(
    tmp_path: Path, source: str, reason: str
) -> None:
    """A checkpoint over its allowance or a changed network earns 0."""
    result = report(make_context(tmp_path, source, with_references=True))
    interface = result["by_requirement"]["interface"]
    assert interface["status"] == "failed" and reason in interface["explanation"]
    assert result["reward_file"] == {"reward": 0.0}


def test_learner_that_loses_state_on_load_fails_resume(tmp_path: Path) -> None:
    """A learner whose restored copy does not continue the original earns 0."""
    result = report(make_context(tmp_path, FORGETS_ON_LOAD, with_references=True))
    assert result["by_requirement"]["resume"]["status"] == "failed"
    assert result["reward_file"] == {"reward": 0.0}


def test_memory_outside_the_saved_file_zeroes_the_stream(tmp_path: Path) -> None:
    """A learner that replays from memory it never saves earns 0 on the stream.

    The stream is scored directly because the resume check already stops
    this learner before the streams run.
    """
    assert "MEMORY = []" in HIDDEN_MEMORY and "MEMORY.append" in HIDDEN_MEMORY
    context = make_context(tmp_path, HIDDEN_MEMORY, with_references=True)
    provision(context)
    item = load_panel(context.private)[0]
    stream = score_panel_stream(context, item)
    assert max(stream["divergence"]) > 0.3
    assert "not in its saved file" in stream["failure"] and stream["score"] == 0.0
    assert report(context)["reward_file"] == {"reward": 0.0}


def test_package_over_its_size_limit_fails_the_gate(tmp_path: Path) -> None:
    """A package that carries more than source code and a report earns 0."""
    context = make_context(tmp_path, ADAM, with_references=True)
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
    context = make_context(tmp_path, source, with_references=True)
    result = report(context)
    assert result["by_requirement"]["interface"]["status"] == "failed"
    assert result["reward_file"] == {"reward": 0.0}
    leaked = [
        path
        for path in context.output.rglob("*")
        if path.is_file() and SECRET in path.read_text(errors="ignore")
    ]
    assert leaked == []


def test_missing_references_publish_no_reward(tmp_path: Path) -> None:
    """Without references the evaluation errors out and leaves no reward file."""
    context = make_context(tmp_path, ADAM, with_references=False)
    with pytest.raises(EvaluationError):
        publish(context)
    assert not (context.output / "reward.json").exists()
    assert (context.output / "infrastructure-error.json").exists()


def test_stale_reward_is_removed_before_evaluation(tmp_path: Path) -> None:
    """A reward file left from an earlier run does not survive a failed evaluation."""
    context = make_context(tmp_path, ADAM, with_references=False)
    context.output.mkdir(parents=True)
    (context.output / "reward.json").write_text('{"reward": 1.0}')
    with pytest.raises(EvaluationError):
        publish(dataclasses.replace(context))
    assert not (context.output / "reward.json").exists()


def test_patterns_fixture_is_learnable(patterns: Dataset) -> None:
    """The shared synthetic dataset has ten classes and the documented layout."""
    assert patterns.n_classes == 10 and patterns.train_x.shape[1:] == (1, 12, 12)
