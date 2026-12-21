"""The single entry point scores every area of the release manifest with the all-cases-per-area reward, and the
bundle layout is single-step."""

import json
import sys
import tomllib
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]


def test_entry_point_scores_every_released_area_with_the_area_reward():
    text = (TASK / "tests" / "verify.py").read_text()
    assert "load_release(" in text
    assert '"--reward-mode",\n                "area"' in text
    release = json.loads((TASK / "tests" / "release.json").read_text())
    counts = [(a["hidden"], a["visible"]) for a in release]
    assert counts[:10] == [
        (144, 1),
        (114, 4),
        (14, 1),
        (282, 2),
        (126, 2),
        (83, 2),
        (98, 1),
        (82, 1),
        (10, 1),
        (87, 1),
    ]
    sys.path.insert(0, str(TASK / "tests"))
    try:
        import corpus
    finally:
        sys.path.pop(0)
    assert list(corpus.BASE_COUNTS) == counts[:10]
    private = TASK / "tests" / "private"
    if private.is_dir():
        corpus.load_release(TASK / "tests" / "release.json", private)


def test_task_is_single_step():
    config = tomllib.loads((TASK / "task.toml").read_text())
    assert "steps" not in config and "multi_step_reward_strategy" not in config
    assert (TASK / "instruction.md").is_file() and not (TASK / "steps").exists()
    for f in (
        "Dockerfile",
        "test.sh",
        "verify.py",
        "verify_core.py",
        "corpus.py",
        "release.json",
        "test_accuracy.py",
    ):
        assert (TASK / "tests" / f).is_file(), f


def test_examples_do_not_collide_and_cover_every_area():
    names = {p.name for p in (TASK / "environment" / "examples").iterdir()}
    for needed in (
        "water.mop",
        "force_water.mop",
        "crambin_1cbn.mop",
        "zmat_methane.mop",
        "cosmo_water.mop",
        "cosmo_grad_water.mop",
        "d_sih4.mop",
        "ci_water_c4.mop",
        "prot_opt_crambin_1cbn_c6.mop",
        "pbc_polyethylene.mop",
        "force_ethoxy_radical.mop",
        "force_trimethylamine.mop",
        "force_ethyl_methyl_sulfide.mop",
        "zmat_linear_fluoroacetonitrile.mop",
        "cosmo_dichloroethane.mop",
        "cosmo_grad_dichloroethane.mop",
    ):
        assert needed in names, needed


def test_packager_stages_every_released_area():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "package_task", TASK / "scripts" / "package_task.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = (TASK / "scripts" / "package_task.py").read_text()
    assert (
        '"release.json"' in source
        and '"corpus.py"' in source
        and '"test_accuracy.py"' in source
    )


def test_agent_image_ships_tables_but_no_source():
    """Version 51: the agent gets the parameter tables (JSON written by scripts/make_params.py) and the examples, and no
    MOPAC source in any form."""
    env = TASK / "environment"
    dockerfile = (env / "Dockerfile").read_text()
    copies = [
        line.split()[1] for line in dockerfile.splitlines() if line.startswith("COPY ")
    ]
    assert sorted(copies) == ["examples", "params"]
    banned = (".f90", ".f", ".f77", ".for", ".h", ".c", ".inc", ".cmake")
    for path in env.rglob("*"):
        assert path.suffix.lower() not in banned, path
        assert "mopac-src" not in path.parts, path
    params = env / "params"
    assert sorted(p.name for p in params.iterdir()) == [
        "README.md",
        "am1.json",
        "common.json",
        "pm3.json",
        "pm6.json",
        "pm7.json",
    ]
    for p in params.glob("*.json"):
        json.loads(p.read_text())
