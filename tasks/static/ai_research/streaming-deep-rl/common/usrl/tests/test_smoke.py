"""Smoke test: every method preset runs on one cheap task of each suite it
supports, for a few hundred steps, without errors.

Run with ``pytest -m smoke`` (about a minute per preset on a CPU).
Restrict with ``-k <preset>``.
"""

import json

import pytest

from usrl.config import REPO_ROOT, load_preset

SMOKE_ENVS = {
    "classic": "CartPole-v1",
    "mujoco": "Hopper-v4",
    "minatar": "MinAtar/Breakout-v1",
}
STEPS = 300
# The worked examples use plain SGD on raw inputs; divergence within a few hundred
# steps is possible on some tasks, so for these the smoke test only requires that the
# run completes.
MAY_DIVERGE = {"q_lambda_classic", "ac_lambda_classic"}


def _cases():
    for path in sorted((REPO_ROOT / "configs" / "methods").glob("*.yaml")):
        preset = load_preset(str(path))
        for suite in sorted(preset.get("suites", {})):
            if suite in SMOKE_ENVS:
                yield pytest.param(path.stem, suite, id=f"{path.stem}-{suite}")


@pytest.mark.smoke
@pytest.mark.parametrize("method,suite", list(_cases()))
def test_preset_runs(method, suite, tmp_path, device):
    from usrl.runner import run

    out = run(method, SMOKE_ENVS[suite], [0, 1], suite=suite, total_steps=STEPS, out_dir=str(tmp_path),
              log_interval=100, verbose=False, device=device)
    status = json.loads((out / "status.json").read_text())
    assert status["finished"] and status["step"] == STEPS
    if method not in MAY_DIVERGE:
        assert status["diverged"] == {}, f"non-finite state or actions: {status['diverged']}"
