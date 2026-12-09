"""The single entry point must score all ten areas with the all-cases-per-area reward, and the bundle layout must be single-step."""

import tomllib
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]


def test_entry_point_scores_all_ten_areas_with_the_area_reward():
    text = (TASK / "tests" / "verify.py").read_text()
    assert '"--step",\n        "10"' in text
    assert '"47,33,7,85,47,47,53,43,10,50"' in text
    assert '"8,6,1,5,4,4,6,7,1,5"' in text
    assert '"--reward-mode",\n        "area"' in text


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
        "ci_water_c4.mop",
        "ci_methylenimine_exci.mop",
        "prot_opt_crambin_1cbn_c6.mop",
        "pbc_polyethylene.mop",
        "pbc_n2_crystal.mop",
    ):
        assert needed in names, needed


def test_packager_stages_all_ten_areas():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "package_task", TASK / "scripts" / "package_task.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.AREAS == 10
