"""The single entry point must score all seven areas with the mean reward, and the bundle layout must be single-step."""

import tomllib
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]


def test_entry_point_scores_all_six_areas_with_the_mean_reward():
    text = (TASK / "tests" / "verify.py").read_text()
    assert '"--step",\n        "7"' in text
    assert '"--reward-mode",\n        "mean"' in text


def test_task_is_single_step():
    config = tomllib.loads((TASK / "task.toml").read_text())
    assert "steps" not in config and "multi_step_reward_strategy" not in config
    assert (TASK / "instruction.md").is_file() and not (TASK / "steps").exists()
    for f in ("Dockerfile", "test.sh", "verify.py", "verify_core.py"):
        assert (TASK / "tests" / f).is_file(), f


def test_examples_do_not_collide_and_cover_every_area():
    names = {p.name for p in (TASK / "environment" / "examples").iterdir()}
    for needed in (
        "water.mop",
        "force_water.mop",
        "crambin_1cbn.mop",
        "zmat_methane.mop",
        "pdb_ammonium.pdb",
        "cosmo_water.mop",
        "cosmo_grad_water.mop",
        "d_sih4.mop",
    ):
        assert needed in names, needed


def test_packager_stages_all_seven_areas():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "package_task", TASK / "scripts" / "package_task.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.AREAS == 7
