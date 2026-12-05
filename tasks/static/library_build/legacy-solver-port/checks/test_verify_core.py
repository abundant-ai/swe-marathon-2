"""Boundary tests of the verifier with synthetic references (no MOPAC, no private data).

Run from the repository root: uv run --frozen pytest tasks/static/library_build/legacy-solver-port/checks
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
import verify_core

ANSWER = {
    "heat_of_formation": -10.0,
    "gradients": [0.1, 0.2],
    "atom_charges": [0.3, -0.3],
    "ionization_potential": 10.0,
    "dipole": 1.0,
}
GOOD = "import json, sys\nv = json.loads(open(sys.argv[1]).read().splitlines()[2][8:])\njson.dump(v, open(sys.argv[2], 'w'))\n"
CRASH = "raise SystemExit(3)\n"


def make_refs(root, hidden=2, visible=1, aux=False):
    for step, group, n in (("step1", "hidden", hidden), ("step1", "visible", visible)):
        for i in range(n):
            d = root / step / group / f"case{group}{i}"
            d.mkdir(parents=True)
            name = d.name
            (d / f"{name}.mop").write_text(
                f"PM7 1SCF\n{name}\nanswer: {json.dumps(ANSWER)}\n"
            )
            (d / f"{name}.json").write_text(json.dumps({"kind": "sp", **ANSWER}))
            if aux:  # the original program's AUX file holds the answers; it must never reach the solver
                (d / f"{name}.aux").write_text(json.dumps(ANSWER))


def run(tmp_path, solver_src, extra=(), **kw):
    refs = tmp_path / "refs"
    make_refs(refs, **kw)
    solver = tmp_path / "solver"
    solver.mkdir()
    if solver_src is not None:
        (solver / "run.py").write_text(solver_src)
    out = tmp_path / "reward.json"
    verify_core.main(
        [
            "--step",
            "1",
            "--solver",
            str(solver),
            "--refs",
            str(refs),
            "--out",
            str(out),
            *extra,
        ]
    )
    return json.loads(out.read_text())


def test_correct_solver_scores_one(tmp_path):
    assert run(tmp_path, GOOD)["reward"] == 1.0


def test_missing_solver_scores_zero_and_writes_reward(tmp_path):
    assert run(tmp_path, None)["reward"] == 0.0


def test_crashing_solver_scores_zero_with_fixed_denominator(tmp_path):
    reward = run(tmp_path, CRASH)
    assert reward["reward"] == 0.0
    details = json.loads((tmp_path / "reward_details.json").read_text())
    assert details["steps"]["1"]["hidden_total"] == 2


def test_one_wrong_case_lowers_reward_by_its_share(tmp_path):
    bad_first = GOOD.replace(
        "json.dump(v,",
        "v['heat_of_formation'] += 1.0 if 'hidden0' in sys.argv[1] else 0.0\njson.dump(v,",
    )
    assert run(tmp_path, bad_first)["reward"] == pytest.approx(0.5)


def test_visible_cases_do_not_count(tmp_path):
    only_visible_good = GOOD.replace(
        "json.dump(v,", "v = {} if 'hidden' in sys.argv[1] else v\njson.dump(v,"
    )
    assert run(tmp_path, only_visible_good)["reward"] == 0.0


def test_no_hidden_references_is_a_harness_error_without_reward(tmp_path):
    refs = tmp_path / "refs"
    make_refs(refs, hidden=0)
    solver = tmp_path / "solver"
    solver.mkdir()
    (solver / "run.py").write_text(GOOD)
    out = tmp_path / "reward.json"
    with pytest.raises(SystemExit) as stop:
        verify_core.main(
            [
                "--step",
                "1",
                "--solver",
                str(solver),
                "--refs",
                str(refs),
                "--out",
                str(out),
            ]
        )
    assert stop.value.code == 3
    assert not out.exists()


def test_mean_mode_weighs_each_area_once(tmp_path):
    refs = tmp_path / "refs"
    make_refs(refs, hidden=3, visible=0)
    for i in range(1):  # area 2: one hidden case, which the solver below fails
        d = refs / "step2" / "hidden" / f"areatwo{i}"
        d.mkdir(parents=True)
        (d / f"areatwo{i}.mop").write_text(
            f"PM7 1SCF\nareatwo{i}\nanswer: {json.dumps(ANSWER)}\n"
        )
        (d / f"areatwo{i}.json").write_text(json.dumps({"kind": "sp", **ANSWER}))
    solver = tmp_path / "solver"
    solver.mkdir()
    (solver / "run.py").write_text(
        "import sys\nif 'areatwo' in sys.argv[1]:\n    raise SystemExit(3)\n" + GOOD
    )
    rewards = {}
    for mode in ("pooled", "mean"):
        out = tmp_path / f"{mode}.json"
        verify_core.main(
            [
                "--step",
                "2",
                "--solver",
                str(solver),
                "--refs",
                str(refs),
                "--out",
                str(out),
                "--reward-mode",
                mode,
            ]
        )
        rewards[mode] = json.loads(out.read_text())
    assert rewards["pooled"]["reward"] == pytest.approx(0.75)
    assert rewards["mean"]["reward"] == pytest.approx(0.5)
    assert "reward_current_step" not in rewards["mean"]
    # the raw score is logged next to the reward, so a later threshold needs no new trials
    assert rewards["mean"]["score_raw"] == pytest.approx(0.5)
    assert rewards["pooled"]["score_raw"] == pytest.approx(0.75)
    assert rewards["mean"]["score_pooled"] == pytest.approx(0.75)
    assert rewards["mean"]["hidden_pass"] == 3
    assert rewards["mean"]["hidden_total"] == 4


def _d_area_reward(tmp_path, kind, shift):
    refs = tmp_path / "refs"
    for step in range(
        1, 8
    ):  # areas 1..6 are plain single points that the solver answers exactly
        name = "dcase" if step == 7 else f"plain{step}"
        d = refs / f"step{step}" / "hidden" / name
        d.mkdir(parents=True)
        (d / f"{name}.mop").write_text(
            f"PM7 1SCF\n{name}\nanswer: {json.dumps(ANSWER)}\n"
        )
        k = kind if step == 7 else "sp"
        (d / f"{name}.json").write_text(json.dumps({"kind": k, **ANSWER}))
    solver = tmp_path / "solver"
    solver.mkdir()
    (solver / "run.py").write_text(
        GOOD.replace(
            "json.dump(v,",
            f"v['heat_of_formation'] += {shift} if 'dcase' in sys.argv[1] else 0.0\njson.dump(v,",
        )
    )
    out = tmp_path / "reward.json"
    verify_core.main(
        ["--step", "7", "--solver", str(solver), "--refs", str(refs), "--out", str(out)]
    )
    return json.loads(out.read_text())["step7_score"]


def test_d_area_has_its_own_tolerances(tmp_path):
    # 5e-4 kcal/mol in the heat is inside the d-element tolerance (1e-3), outside the area-1 one (1e-4)
    assert _d_area_reward(tmp_path / "a", "dsp", 5e-4) == 1.0
    assert _d_area_reward(tmp_path / "b", "sp", 5e-4) == 0.0
    assert _d_area_reward(tmp_path / "c", "dsp", 2e-3) == 0.0
    assert verify_core.DOPT["geometry"] == verify_core.OPT["geometry"]


def with_output(heat="v['heat_of_formation']", extra=""):
    return GOOD.replace(
        "json.dump(v,", f"v['heat_of_formation'] = {heat}\n{extra}json.dump(v,"
    )


def test_reference_files_are_not_staged_next_to_the_input(tmp_path):
    peek = GOOD.replace(
        "json.dump(v,",
        "import os\nif any(f.endswith(('.aux', '.json')) and f != sys.argv[2] for f in os.listdir('.')): raise SystemExit(5)\njson.dump(v,",
    )
    assert run(tmp_path, peek, aux=True)["reward"] == 1.0


def test_correct_output_followed_by_a_crash_fails(tmp_path):
    assert run(tmp_path, GOOD + "raise SystemExit(7)\n")["reward"] == 0.0


def test_output_with_wrong_types_fails(tmp_path):
    as_string = with_output(heat="str(v['heat_of_formation'])")
    nested = with_output(extra="v['gradients'] = [[0.1], [0.2]]\n")
    assert run(tmp_path, as_string)["reward"] == 0.0
    assert run(tmp_path / "n", nested)["reward"] == 0.0


def test_published_limit_is_inclusive(tmp_path):
    on_the_limit = with_output(heat="v['heat_of_formation'] + 0.0001")
    past_the_limit = with_output(heat="v['heat_of_formation'] + 0.0001001")
    assert run(tmp_path, on_the_limit)["reward"] == 1.0
    assert run(tmp_path / "p", past_the_limit)["reward"] == 0.0


def test_wrong_number_of_hidden_cases_is_a_harness_error(tmp_path):
    refs = tmp_path / "refs"
    make_refs(refs, hidden=2)
    solver = tmp_path / "solver"
    solver.mkdir()
    (solver / "run.py").write_text(GOOD)
    out = tmp_path / "reward.json"
    with pytest.raises(SystemExit) as stop:
        verify_core.main(
            [
                "--step",
                "1",
                "--solver",
                str(solver),
                "--refs",
                str(refs),
                "--out",
                str(out),
                "--expected-hidden",
                "3",
            ]
        )
    assert stop.value.code == 3
    assert not out.exists()


def test_a_field_that_is_not_compared_is_not_validated(tmp_path):
    extra = with_output(extra="v['zero_point_energy'] = None\n")
    assert run(tmp_path, extra)["reward"] == 1.0


def test_internal_coordinate_limits_are_inclusive():
    ref = [[1.0, 120.0, 131.0206667]]
    assert verify_core.ic_ok([[1.005, 120.2, 131.2206667]], ref)
    assert not verify_core.ic_ok([[1.0051, 120.0, 131.0206667]], ref)


def test_nan_in_the_output_is_rejected(tmp_path):
    path = tmp_path / "out.json"
    path.write_text('{"heat_of_formation": NaN}')
    with pytest.raises(ValueError):
        verify_core.read_output(str(path), ["heat_of_formation"])
    link = tmp_path / "link.json"
    link.symlink_to(path)
    with pytest.raises(ValueError):
        verify_core.read_output(str(link), [])
