import os
import pickle
from pathlib import Path

import pandas as pd
import pytest

from usrl import runner


@pytest.fixture
def train(device):
    def train(root, name, *, interval=32, checkpoint=48, resume=False):
        return runner.run(
            "q_lambda_classic", "JAX/CartPole-v1", [0, 1], total_steps=192,
            out_dir=str(root), run_name=name, overrides=["env.max_episode_steps=8", "agent.backup=sampled"],
            log_interval=interval, checkpoint_interval=checkpoint, resume=resume, verbose=False, device=device,
        )

    return train


def logs(directory):
    return [(directory / name).read_bytes() for name in ("episodes.csv", "diagnostics.csv")]


def test_fresh_run_discards_old_checkpoint(tmp_path, train):
    directory = train(tmp_path, "reused")
    checkpoint = directory / "checkpoint.pkl"
    assert checkpoint.is_file()
    train(tmp_path, "reused", interval=16, checkpoint=None)
    assert not checkpoint.exists()
    train(tmp_path, "reused", interval=16, resume=True)
    assert logs(directory) == logs(train(tmp_path, "reference", interval=16))


@pytest.mark.parametrize("missing", [False, True], ids=["short", "missing"])
def test_invalid_second_log_preserves_first(tmp_path, train, missing):
    directory = train(tmp_path, "damaged")
    episodes = directory / "episodes.csv"
    with episodes.open("ab") as stream:
        stream.write(b"uncommitted tail\n")
    original = episodes.read_bytes()
    diagnostics = directory / "diagnostics.csv"
    if missing:
        diagnostics.unlink()
    else:
        diagnostics.write_bytes(b"partial")
    with pytest.raises(ValueError, match=r"diagnostics\.csv is shorter"):
        train(tmp_path, "damaged", resume=True)
    assert episodes.read_bytes() == original
    if missing:
        assert not diagnostics.exists()
    else:
        assert diagnostics.read_bytes() == b"partial"


def test_resume_restores_exact_log_rows(tmp_path, train, monkeypatch):
    snapshot = tmp_path / "step48.pkl"
    replace = os.replace

    def capture_checkpoint(source, destination):
        replace(source, destination)
        path = Path(destination)
        if path.name == "checkpoint.pkl" and not snapshot.exists():
            snapshot.write_bytes(path.read_bytes())

    with monkeypatch.context() as patch:
        patch.setattr(runner.os, "replace", capture_checkpoint)
        directory = train(tmp_path, "replay")
    assert pickle.loads(snapshot.read_bytes())["t"] == 48
    reference = logs(directory)
    for name, stride in [("episodes", 8), ("diagnostics", 32)]:
        frame = pd.read_csv(directory / f"{name}.csv")
        expected = [(seed, step) for seed in (0, 1) for step in range(stride, 193, stride)]
        assert sorted(zip(frame.seed, frame.step)) == expected
    for _ in range(2):
        (directory / "checkpoint.pkl").write_bytes(snapshot.read_bytes())
        train(tmp_path, "replay", resume=True)
        assert logs(directory) == reference


def test_config_records_the_resolved_run(tmp_path, train):
    import json

    config = json.loads((train(tmp_path, "config") / "config.json").read_text())
    assert config["method"] == "q_lambda_classic" and config["agent"] == "q_lambda"
    assert config["env_id"] == "JAX/CartPole-v1" and config["suite"] == "classic"
    assert config["agent_cfg"]["backup"] == "sampled" and config["env_kwargs"] == {"max_episode_steps": 8}
    assert config["seeds"] == [0, 1] and config["total_steps"] == 192 and config["method_module"] is None
