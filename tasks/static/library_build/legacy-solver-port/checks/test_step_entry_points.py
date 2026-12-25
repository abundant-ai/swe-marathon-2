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
    assert sorted(copies) == ["docs", "examples", "params"]
    assert sorted(p.name for p in (env / "docs").iterdir()) == [
        "INTERFACE.md",
        "JOBS.md",
    ]
    banned = (".f90", ".f", ".f77", ".for", ".h", ".c", ".inc", ".cmake")
    for path in env.rglob("*"):
        assert path.suffix.lower() not in banned, path
        assert "mopac-src" not in path.parts, path
    params = env / "params"
    assert sorted(p.name for p in params.iterdir()) == [
        "LICENSE",
        "NOTICE",
        "README.md",
        "am1.json",
        "common.json",
        "pm3.json",
        "pm6.json",
        "pm7.json",
    ]
    for p in params.glob("*.json"):
        json.loads(p.read_text())


def test_brief_is_short_and_points_to_the_docs():
    """Version 52: the brief is a short task statement; the contract and the job descriptions are in
    environment/docs/ (INTERFACE.md and JOBS.md), which the agent image copies to /workspace/docs/."""
    brief = (TASK / "instruction.md").read_text()
    assert len(brief.split()) < 600
    for name in ("INTERFACE.md", "JOBS.md"):
        assert f"/workspace/docs/{name}" in brief
    jobs = (TASK / "environment" / "docs" / "JOBS.md").read_text()
    assert jobs.count("\n## ") == 14


def test_params_hold_every_constant_of_the_empirical_terms(tmp_path):
    """Local QA 2026-12-21: the constants of the STATIC correction, the N-H-C=O torsion, the C-C triple bond, the PM7
    hydrogen bond and the PM6 nsp2 terms, and the connectivity radii, are in the shipped tables, and the shipped tables
    are exactly what scripts/make_params.py writes from the reference solver."""
    import subprocess
    import sys

    subprocess.run(
        [
            sys.executable,
            "-I",
            str(TASK / "scripts" / "make_params.py"),
            "--out",
            str(tmp_path),
        ],
        check=True,
        capture_output=True,
    )
    params = TASK / "environment" / "params"
    for name in ("pm7", "pm6", "am1", "pm3", "common"):
        assert (tmp_path / f"{name}.json").read_bytes() == (
            params / f"{name}.json"
        ).read_bytes(), name
    for name in ("pm7", "pm6", "am1", "pm3"):
        t = json.loads((params / f"{name}.json").read_text())
        assert set(t["static_polarizability"]) == {"c1", "c2"}
        assert t["nhco_torsion_kcal_mol"] > 0
        assert ("c_triple_bond" in t) == (name in ("pm7", "pm6"))
        assert ("nsp2" in t) == (name == "pm6")
        assert ("hydrogen_bond" in t) == (name == "pm7")
    common = json.loads((params / "common.json").read_text())
    assert len(common["connectivity_radius"]) == 22
