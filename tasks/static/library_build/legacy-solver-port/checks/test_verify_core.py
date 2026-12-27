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


def test_in_area_mode_a_failing_example_fails_its_area(tmp_path):
    bad_visible = GOOD.replace(
        "json.dump(v,", "v = {} if 'visible' in sys.argv[1] else v\njson.dump(v,"
    )
    area = ("--reward-mode", "area")
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    r = run(tmp_path / "a", bad_visible, area)
    assert r["reward"] == 0.0 and r["score_raw"] == 1.0
    assert r["visible_pass"] == 0 and r["visible_total"] == 1
    assert run(tmp_path / "b", GOOD, area)["reward"] == 1.0


def test_a_missing_example_is_a_harness_error(tmp_path):
    with pytest.raises(SystemExit):
        run(tmp_path, GOOD, ("--expected-visible", "2"))


def test_a_member_written_twice_fails_the_job(tmp_path):
    out = tmp_path / "o.json"
    fields = ("heat_of_formation", "dipole")
    out.write_text(
        '{"heat_of_formation": 0, "dipole": 1.0, "heat_of_formation": -10.0}'
    )
    with pytest.raises(ValueError):
        verify_core.read_output(str(out), fields)
    out.write_text('{"heat_of_formation": -10.0, "dipole": 1.0, "x": {"a": 1, "b": 2}}')
    assert verify_core.read_output(str(out), fields)["heat_of_formation"] == -10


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
    for mode in ("pooled", "mean", "area"):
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
    # mode area: area 1 (all pass) counts, area 2 (its one case fails) does not; the area mean is the raw score
    assert rewards["area"]["reward"] == pytest.approx(0.5)
    assert rewards["area"]["score_raw"] == pytest.approx(0.5)
    assert rewards["area"]["score_pooled"] == pytest.approx(0.75)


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


CI_ANSWER = {
    **ANSWER,
    "state_energy": 0.5,
    "excitation_energy": 1.5,
    "state_energies": [0.0, 1.5, 3.2],
    "state_multiplicities": [1, 3, 1],
    "n_configurations": 9,
}


def _ci_area_score(tmp_path, change):
    """Score of area 8 (kind ci) for a solver that returns the reference after `change` (python statements on the dict v)."""
    refs = tmp_path / "refs"
    for step in range(
        1, 9
    ):  # areas 1..7 are plain single points that the solver answers exactly
        name = "cicase" if step == 8 else f"plain{step}"
        d = refs / f"step{step}" / "hidden" / name
        d.mkdir(parents=True)
        answer = CI_ANSWER if step == 8 else ANSWER
        (d / f"{name}.mop").write_text(
            f"PM7 1SCF\n{name}\nanswer: {json.dumps(answer)}\n"
        )
        kind = "ci" if step == 8 else "sp"
        (d / f"{name}.json").write_text(json.dumps({"kind": kind, **answer}))
    solver = tmp_path / "solver"
    solver.mkdir()
    (solver / "run.py").write_text(
        GOOD.replace(
            "json.dump(v,", f"if 'cicase' in sys.argv[1]:\n    {change}\njson.dump(v,"
        )
    )
    out = tmp_path / "reward.json"
    verify_core.main(
        ["--step", "8", "--solver", str(solver), "--refs", str(refs), "--out", str(out)]
    )
    return json.loads(out.read_text())["step8_score"]


def test_ci_area_compares_the_spectrum_and_the_integers(tmp_path):
    assert _ci_area_score(tmp_path / "a", "pass") == 1.0
    # the heat limit is 2e-3, the limit on the energies 5e-4 eV (inclusive)
    assert (
        _ci_area_score(
            tmp_path / "b",
            "v['heat_of_formation'] = round(v['heat_of_formation'] + 1.5e-3, 9)",
        )
        == 1.0
    )
    assert _ci_area_score(tmp_path / "c", "v['heat_of_formation'] += 2.5e-3") == 0.0
    assert (
        _ci_area_score(
            tmp_path / "d",
            "v['state_energies'][2] = round(v['state_energies'][2] + 5e-4, 9)",
        )
        == 1.0
    )
    assert _ci_area_score(tmp_path / "e", "v['state_energies'][2] += 5.1e-4") == 0.0
    assert _ci_area_score(tmp_path / "f", "v['excitation_energy'] += 6e-4") == 0.0
    # multiplicities and the number of configurations have to be equal
    assert _ci_area_score(tmp_path / "g", "v['state_multiplicities'][1] = 1") == 0.0
    assert _ci_area_score(tmp_path / "h", "v['n_configurations'] = 10") == 0.0
    # a solver without C.I. support does not write the fields at all
    assert _ci_area_score(tmp_path / "i", "del v['state_energies']") == 0.0
    assert (
        _ci_area_score(tmp_path / "j", "v['state_multiplicities'] = [1.0, 3.0, 'x']")
        == 0.0
    )
    assert verify_core.CI["state_multiplicities"] == 0
    # the integer fields are JSON integers: a float token that happens to be integral is not accepted
    assert (
        _ci_area_score(
            tmp_path / "k", "v['n_configurations'] = float(v['n_configurations'])"
        )
        == 0.0
    )
    assert (
        _ci_area_score(
            tmp_path / "l",
            "v['state_multiplicities'] = [float(x) for x in v['state_multiplicities']]",
        )
        == 0.0
    )


POPT_ANSWER = {
    "heat_of_formation": -100.0,
    "optimized_geometry": [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 2.0, 0.0],
}


THERMO_ANSWER = {
    "heat_of_formation": -10.0,
    "zero_point_energy": 20.0,
    "frequencies": [100.0, 400.0, 900.0],
    "vibrational_dipoles": [0.1, 0.2, 0.3],
    "reduced_masses": [1.0, 2.0, 3.0],
    "thermo_temperatures": [298.0, 200.0, 210.0],
    "enthalpy": [1000.0, 900.0, 950.0],
    "heat_capacity": [5.0, 4.0, 4.5],
    "entropy": [50.0, 45.0, 46.0],
    "thermo_heat_of_formation": [-9.0, -9.5, -9.4],
}


def _thermo_area_score(tmp_path, change):
    """Score of area 2 (kind force with THERMO) for a solver that returns the reference after `change`."""
    refs = tmp_path / "refs"
    for step in (1, 2):
        name = "thermocase" if step == 2 else "plain1"
        d = refs / f"step{step}" / "hidden" / name
        d.mkdir(parents=True)
        answer = THERMO_ANSWER if step == 2 else ANSWER
        (d / f"{name}.mop").write_text(
            f"PM7 1SCF\n{name}\nanswer: {json.dumps(answer)}\n"
        )
        kind = "force" if step == 2 else "sp"
        (d / f"{name}.json").write_text(json.dumps({"kind": kind, **answer}))
    solver = tmp_path / "solver"
    solver.mkdir()
    (solver / "run.py").write_text(
        GOOD.replace(
            "json.dump(v,",
            f"if 'thermocase' in sys.argv[1]:\n    {change}\njson.dump(v,",
        )
    )
    out = tmp_path / "reward.json"
    verify_core.main(
        ["--step", "2", "--solver", str(solver), "--refs", str(refs), "--out", str(out)]
    )
    return json.loads(out.read_text())["step2_score"]


def test_thermo_frequencies_must_be_ascending(tmp_path):
    """QA of version 51: the per-mode lists of a THERMO job follow the order of `frequencies`, so a solver that lists
    the frequencies in another order (with the per-mode lists unchanged) fails, while plain FORCE spectra stay sorted
    before the comparison."""
    assert _thermo_area_score(tmp_path / "a", "pass") == 1.0
    swap = "v['frequencies'] = [v['frequencies'][1], v['frequencies'][0], v['frequencies'][2]]"
    assert _thermo_area_score(tmp_path / "b", swap) == 0.0


def _popt_area_score(tmp_path, change):
    """Score of area 9 (kind popt) for a solver that returns the reference after `change` (python statements on v)."""
    refs = tmp_path / "refs"
    for step in range(1, 10):  # areas 1..8 are plain single points answered exactly
        name = "poptcase" if step == 9 else f"plain{step}"
        d = refs / f"step{step}" / "hidden" / name
        d.mkdir(parents=True)
        answer = POPT_ANSWER if step == 9 else ANSWER
        (d / f"{name}.mop").write_text(
            f"PM7 CYCLES=3\n{name}\nanswer: {json.dumps(answer)}\n"
        )
        kind = "popt" if step == 9 else "sp"
        (d / f"{name}.json").write_text(json.dumps({"kind": kind, **answer}))
    solver = tmp_path / "solver"
    solver.mkdir()
    (solver / "run.py").write_text(
        GOOD.replace(
            "json.dump(v,", f"if 'poptcase' in sys.argv[1]:\n    {change}\njson.dump(v,"
        )
    )
    out = tmp_path / "reward.json"
    verify_core.main(
        ["--step", "9", "--solver", str(solver), "--refs", str(refs), "--out", str(out)]
    )
    return json.loads(out.read_text())["step9_score"]


def test_popt_area_compares_the_heat_and_the_distances(tmp_path):
    assert _popt_area_score(tmp_path / "a", "pass") == 1.0
    # heat limit 0.5 kcal/mol, inclusive
    assert _popt_area_score(tmp_path / "b", "v['heat_of_formation'] += 0.5") == 1.0
    assert _popt_area_score(tmp_path / "c", "v['heat_of_formation'] += 0.6") == 0.0
    # distances 3e-3 A, inclusive: moving atom 2 along x changes the distances to atoms 1 and 3 by at most that much
    shift = "v['optimized_geometry'][3] += {}"
    assert _popt_area_score(tmp_path / "d", shift.format("3e-3")) == 1.0
    assert _popt_area_score(tmp_path / "e", shift.format("3.1e-3")) == 0.0
    # a rotation of the whole geometry does not matter (distances are compared)
    rot = "g = v['optimized_geometry']; v['optimized_geometry'] = [g[i // 3 * 3 + (i % 3 + 1) % 3] for i in range(9)]"
    assert _popt_area_score(tmp_path / "f", rot) == 1.0
    # the geometry is a flat list of numbers and has to be there
    assert _popt_area_score(tmp_path / "g", "del v['optimized_geometry']") == 0.0
    nested = "v['optimized_geometry'] = [v['optimized_geometry'][0:3], v['optimized_geometry'][3:6], v['optimized_geometry'][6:9]]"
    assert _popt_area_score(tmp_path / "h", nested) == 0.0
    assert verify_core.TIMEOUT["popt"] == 1800


def _pbc_area_score(tmp_path, change):
    """Score of area 10 (kind pbc) for a solver that returns the reference after `change` (python statements on v)."""
    refs = tmp_path / "refs"
    for step in range(1, 11):  # areas 1..9 are plain single points answered exactly
        name = "pbccase" if step == 10 else f"plain{step}"
        d = refs / f"step{step}" / "hidden" / name
        d.mkdir(parents=True)
        (d / f"{name}.mop").write_text(
            f"PM7 1SCF GRAD\n{name}\nanswer: {json.dumps(ANSWER)}\n"
        )
        kind = "pbc" if step == 10 else "sp"
        (d / f"{name}.json").write_text(json.dumps({"kind": kind, **ANSWER}))
    solver = tmp_path / "solver"
    solver.mkdir()
    (solver / "run.py").write_text(
        GOOD.replace(
            "json.dump(v,", f"if 'pbccase' in sys.argv[1]:\n    {change}\njson.dump(v,"
        )
    )
    out = tmp_path / "reward.json"
    verify_core.main(
        [
            "--step",
            "10",
            "--solver",
            str(solver),
            "--refs",
            str(refs),
            "--out",
            str(out),
            "--reward-mode",
            "mean",
        ]
    )
    reward = json.loads(out.read_text())
    assert reward["reward"] == (9 + reward["step10_score"]) / 10
    return reward["step10_score"]


def test_pbc_area_compares_heat_gradients_charges_and_ip(tmp_path):
    assert _pbc_area_score(tmp_path / "a", "pass") == 1.0
    # limits (inclusive, exact on the decimal numbers as written; round() writes the value on the limit): heat 1e-3, gradients 5e-3, charges 5e-4, ionization potential 5e-4
    assert (
        _pbc_area_score(
            tmp_path / "b",
            "v['heat_of_formation'] = round(v['heat_of_formation'] + 1e-3, 9)",
        )
        == 1.0
    )
    assert _pbc_area_score(tmp_path / "c", "v['heat_of_formation'] += 1.1e-3") == 0.0
    assert (
        _pbc_area_score(
            tmp_path / "d", "v['gradients'][1] = round(v['gradients'][1] + 5e-3, 9)"
        )
        == 1.0
    )
    assert _pbc_area_score(tmp_path / "e", "v['gradients'][1] += 6e-3") == 0.0
    assert (
        _pbc_area_score(
            tmp_path / "f",
            "v['atom_charges'][0] = round(v['atom_charges'][0] - 5e-4, 9)",
        )
        == 1.0
    )
    assert _pbc_area_score(tmp_path / "g", "v['atom_charges'][0] -= 6e-4") == 0.0
    assert _pbc_area_score(tmp_path / "h", "v['ionization_potential'] += 6e-4") == 0.0
    # the dipole is not compared for a cell (the original does not report one)
    assert _pbc_area_score(tmp_path / "i", "v['dipole'] = [1, 2]") == 1.0
    # the gradients are required and a flat list
    assert _pbc_area_score(tmp_path / "j", "del v['gradients']") == 0.0
    assert _pbc_area_score(tmp_path / "k", "v['gradients'] = [v['gradients']]") == 0.0
    assert _pbc_area_score(tmp_path / "l", "v['gradients'] = v['gradients'][:1]") == 0.0
    assert verify_core.TIMEOUT["pbc"] == 900
    assert set(verify_core.PBC) == {
        "heat_of_formation",
        "gradients",
        "atom_charges",
        "ionization_potential",
    }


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
    dipole_list = with_output(extra="v['dipole'] = [v['dipole']]\n")
    assert run(tmp_path / "d", dipole_list)["reward"] == 0.0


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


def test_a_value_just_past_a_limit_fails_without_slack():
    from decimal import Decimal

    ref = Decimal("-114.670986985483")
    assert verify_core.within(Decimal("-114.670886985483"), ref, 1e-4)
    assert not verify_core.within(Decimal("-114.67088698548295"), ref, 1e-4)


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


def test_artifact_links_and_special_files_are_not_staged(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("reference values")
    src = tmp_path / "artifact"
    (src / "pkg").mkdir(parents=True)
    (src / "run.py").write_text("print('ok')\n")
    (src / "pkg" / "mod.py").write_text("x = 1\n")
    (src / "leak.txt").symlink_to(secret)
    (src / "pkg" / "leakdir").symlink_to(tmp_path)
    dst = tmp_path / "staged"
    verify_core.copy_artifact(str(src), str(dst))
    assert (dst / "run.py").read_text() == "print('ok')\n"
    assert (dst / "pkg" / "mod.py").is_file()
    assert not (dst / "leak.txt").exists() and not (dst / "leak.txt").is_symlink()
    assert not (dst / "pkg" / "leakdir").exists()


def test_staged_artifact_keeps_only_the_execute_bit(tmp_path):
    src = tmp_path / "artifact"
    src.mkdir()
    (src / "tool").write_text("#!/bin/sh\n")
    (src / "tool").chmod(0o6755)
    (src / "data.txt").write_text("x\n")
    (src / "data.txt").chmod(0o2644)
    dst = tmp_path / "staged"
    verify_core.copy_artifact(str(src), str(dst))
    assert (dst / "tool").stat().st_mode & 0o7777 == 0o755
    assert (dst / "data.txt").stat().st_mode & 0o7777 == 0o644


def test_prebuilt_binaries_are_not_staged(tmp_path):
    src = tmp_path / "artifact"
    src.mkdir()
    (src / "run.py").write_text("print('ok')\n")
    (src / "libfast.so").write_bytes(b"\x7fELF\x02\x01\x01" + bytes(64))
    dst = tmp_path / "staged"
    verify_core.copy_artifact(str(src), str(dst))
    assert (dst / "run.py").is_file() and not (dst / "libfast.so").exists()


def test_a_solver_folder_that_is_a_link_is_not_followed(tmp_path):
    refs = tmp_path / "refs"
    make_refs(refs)
    real = tmp_path / "real"
    real.mkdir()
    (real / "run.py").write_text(GOOD)
    solver = tmp_path / "solver"
    solver.symlink_to(real)
    out = tmp_path / "reward.json"
    verify_core.main(
        ["--step", "1", "--solver", str(solver), "--refs", str(refs), "--out", str(out)]
    )
    assert json.loads(out.read_text())["reward"] == 0.0


def test_jobs_not_started_within_the_suite_budget_fail(tmp_path):
    result = run(tmp_path, GOOD, extra=("--time-budget", "1e-9"))
    assert result["reward"] == 0.0 and result["hidden_total"] == 2
    assert run(tmp_path / "b", GOOD, extra=("--time-budget", "3600"))["reward"] == 1.0


def test_a_pdb_job_has_no_internal_coordinate_field():
    pdb = {"kind": "fmt", "heat_of_formation": -1.0}
    zmat = {
        "kind": "fmt",
        "heat_of_formation": -1.0,
        "internal_coordinates": [[0, 0, 0]],
    }
    assert "internal" not in verify_core.tolerances(pdb)
    assert "internal" in verify_core.tolerances(zmat)


def test_rational_comparison_has_no_precision_context():
    from decimal import Decimal

    ref = Decimal("-114.670986985483")
    inside = Decimal("-114.67088698548300000000000000000000000001")
    outside = Decimal("-114.67088698548299999999999999999999999999")
    assert verify_core.within(inside, ref, 1e-4)
    assert verify_core.within(Decimal("-114.670886985483"), ref, 1e-4)
    assert not verify_core.within(outside, ref, 1e-4)


def test_suite_allowance_counts_job_run_time_only(tmp_path):
    slow = "import time\ntime.sleep(1.0)\n" + GOOD
    # two jobs of about 1 s: the first ends within 1.8 s of job time, the second beyond it
    assert (
        run(tmp_path, slow, extra=("--time-budget", "1.8"), hidden=2)["reward"] == 0.5
    )
    assert (
        run(tmp_path / "b", slow, extra=("--time-budget", "100"), hidden=2)["reward"]
        == 1.0
    )


def test_a_verifier_read_error_is_a_harness_error(tmp_path, monkeypatch):
    import errno

    def broken(*_a, **_k):
        raise OSError(errno.EIO, "I/O error")

    monkeypatch.setattr(verify_core, "read_output", broken)
    with pytest.raises(SystemExit) as stop:
        run(tmp_path, GOOD)
    assert stop.value.code == 3
    monkeypatch.undo()
    # a missing out.json is the candidate's failure, not a harness error
    assert run(tmp_path / "m", "pass\n")["reward"] == 0.0


def test_static_archives_are_not_staged(tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir()
    (src / "libpm7.a").write_bytes(b"!<arch>\n" + b"x" * 64)
    (src / "table.bin").write_bytes(b"\x7fEL")  # not the full signature: kept
    verify_core.copy_artifact(str(src), str(dst))
    assert sorted(p.name for p in dst.iterdir()) == ["table.bin"]


def test_a_number_beyond_the_written_range_fails_without_expanding_it(tmp_path):
    from decimal import Decimal

    assert verify_core.is_number(Decimal("-114.670886985483"))
    assert verify_core.is_number(Decimal("0E-999999999"))
    assert verify_core.is_number(5e-324) and verify_core.is_number(
        1.7976931348623157e308
    )
    assert not verify_core.is_number(Decimal("1E-1000000000000"))
    assert not verify_core.is_number(Decimal("1E+401"))
    assert not verify_core.is_number(Decimal("0." + "1" * 41))
    # a gradient written with an exponent of -1e12 fails at the schema check, before any exact (rational) arithmetic
    tiny = GOOD.replace(
        "json.dump(v, open(sys.argv[2], 'w'))",
        "open(sys.argv[2], 'w').write(json.dumps(v).replace('0.1,', '0.1000000000000000000000000000000000000001e-1000000000000,'))",
    )
    assert run(tmp_path, tiny)["reward"] == 0.0


def test_number_tokens_zero_integers_and_normalized_exponent():
    from decimal import Decimal

    p = verify_core.parse_number_token
    assert p("0e1000000000000000000") == 0 and verify_core.is_number(
        p("0e1000000000000000000")
    )
    assert p("-0.000e-99999999999999999") == 0
    with pytest.raises(ValueError):
        p("360e400")  # normalized exponent 402
    assert verify_core.is_number(p("3.6e398"))
    with pytest.raises(ValueError):
        p("1e1000000000000000000")
    assert verify_core.is_number(10**39) and not verify_core.is_number(10**40)
    assert not verify_core.is_number(int("1" * 41))
    assert verify_core.is_number(Decimal("-114.670886985483"))


def test_an_out_of_range_number_in_an_unrequested_field_fails(tmp_path):
    out = tmp_path / "o.json"
    good = '{"heat_of_formation": -10.0, "dipole": 1.0, "note": [%s]}'
    fields = ("heat_of_formation", "dipole")
    assert verify_core.read_output(str(out.write_text(good % "1") and out), fields)
    for bad in ("360e400", "1e-401", "1" * 41, "-" + "9" * 41):
        out.write_text(good % bad)
        with pytest.raises(ValueError):
            verify_core.read_output(str(out), fields)
    out.write_text(good % ("1" * 40))
    assert verify_core.read_output(str(out), fields)["note"] == [int("1" * 40)]


def test_nesting_is_bounded_before_decoding(tmp_path):
    out = tmp_path / "o.json"
    fields = ("heat_of_formation", "dipole")
    body = '{"heat_of_formation": -10.0, "dipole": 1.0, "meta": %s}'
    out.write_text(body % ("[" * 31 + '"x"' + "]" * 31))
    assert verify_core.read_output(str(out), fields)["dipole"] == 1
    out.write_text(body % ('"[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[\\""'))
    assert verify_core.read_output(str(out), fields)
    out.write_text(body % ("[" * 1500 + '"x"' + "]" * 1500))
    with pytest.raises(ValueError):
        verify_core.read_output(str(out), fields)


def test_a_zero_written_with_a_huge_exponent_is_read_as_zero(tmp_path):
    # a state energy of 0 written as 0e1000000000000000000 is a valid zero and is compared like any other value
    out = tmp_path / "o.json"
    out.write_text('{"heat_of_formation": 0e1000000000000000000, "dipole": 1.0}')
    got = verify_core.read_output(str(out), ("heat_of_formation", "dipole"))
    assert got["heat_of_formation"] == 0


def test_any_prefix_of_the_archive_signature_is_not_staged(tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir()
    (src / "data.bin").write_bytes(b"!<arch>x" + b"y" * 16)
    (src / "keep.bin").write_bytes(b"!<arc")
    verify_core.copy_artifact(str(src), str(dst))
    assert sorted(p.name for p in dst.iterdir()) == ["keep.bin"]


def test_a_deep_regular_tree_is_staged_and_removed(tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    deep = src
    for _ in range(
        300
    ):  # deeper than the recursion limit set below (paths stay short enough for any system)
        deep = deep / "d"
    deep.mkdir(parents=True)
    (deep / "table.txt").write_text("1\n")
    (src / "run.py").write_text("pass\n")
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(200)
    try:
        verify_core.copy_artifact(str(src), str(dst))
    finally:
        sys.setrecursionlimit(limit)
    copied = dst.joinpath(*deep.relative_to(src).parts) / "table.txt"
    assert copied.read_text() == "1\n" and (dst / "run.py").exists()
    verify_core.remove_tree(str(dst))
    assert not dst.exists()


def test_geometry_of_another_length_fails_without_computing_distances(monkeypatch):
    ref = [0.0, 0.0, 0.0, 0.0, 0.0, 1.0]

    def no_dist(x):
        raise AssertionError("distances computed")

    monkeypatch.setattr(verify_core, "dist", no_dist)
    assert not verify_core.geometry_ok([0.0] * 3_000_000, ref, 3e-3)
    assert not verify_core.geometry_ok([0.0] * 7, ref, 3e-3)


def test_geometry_limit_is_exact_on_the_shortest_decimals_of_the_distances():
    import numpy as np

    ref = [0.0, 0.0, 0.0, 2.107549327016706, 0.0, 0.0]
    at = [0.0, 0.0, 0.0, 2.110549327016706, 0.0, 0.0]
    # binary64 subtraction of the two distances exceeds 0.003, the decimals differ by exactly 0.003
    assert abs(2.110549327016706 - 2.107549327016706) > 3e-3
    assert verify_core.geometry_ok(at, ref, 3e-3)
    beyond = [0.0, 0.0, 0.0, 2.110549327016707, 0.0, 0.0]
    assert not verify_core.geometry_ok(beyond, ref, 3e-3)
    assert verify_core.geometry_ok(ref, ref, 3e-3)
    assert not verify_core.geometry_ok([0.0, 0.0, 0.0, np.inf, 0.0, 0.0], ref, 3e-3)


def test_the_suite_budget_is_inclusive_in_exact_nanoseconds(tmp_path, monkeypatch):
    # three jobs of exactly 76.9 s: their sum is exactly 230.7 s (binary64 seconds would give 230.70000000000002)
    assert 76.9 + 76.9 + 76.9 > 230.7

    def clock(step=76_900_000_000):
        t = 10**15
        while True:
            yield t
            t += step
            yield t
            t += 10**9  # time between jobs does not count

    for budget, reward in (("230.7", 1.0), ("230.699999999", 0.0)):
        ticks = clock()
        monkeypatch.setattr(verify_core.time, "monotonic_ns", ticks.__next__)
        sub = tmp_path / budget
        sub.mkdir()
        got = run(
            sub,
            GOOD,
            extra=("--time-budget", budget, "--reward-mode", "area"),
        )
        assert got["reward"] == reward


def test_the_reference_is_the_full_precision_value_not_the_rounded_main_report():
    from decimal import Decimal

    stored = Decimal(
        "-114.670986985483"
    )  # the AUX(PRECISION=9) value; the main report prints -114.67099
    assert verify_core.within(Decimal("-114.67109"), Decimal("-114.67099"), 1e-4)
    assert not verify_core.within(Decimal("-114.67109"), stored, 1e-4)
    assert verify_core.within(Decimal("-114.670886985483"), stored, 1e-4)


def test_a_deep_regular_tree_in_the_solver_does_not_stop_grading(tmp_path):
    refs = tmp_path / "refs"
    make_refs(refs)
    solver = tmp_path / "solver"
    deep = solver
    for _ in range(300):
        deep = deep / "d"
    deep.mkdir(parents=True)
    (deep / "table.txt").write_text("1\n")
    (solver / "run.py").write_text(GOOD)
    out = tmp_path / "reward.json"
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(250)  # below the depth of the tree
    try:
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
    finally:
        sys.setrecursionlimit(limit)
    assert json.loads(out.read_text())["reward"] == 1.0


def test_distances_follow_the_published_operation_order():
    x = [0.0, 0.0, 0.0, 0.9252911034218823, 1.7998629055929063, 0.3159686736417586]
    dx, dy, dz = x[3], x[4], x[5]
    assert verify_core.dist(x)[1, 0] == ((dx * dx + dy * dy) + dz * dz) ** 0.5


@pytest.mark.parametrize(
    "body, allowed",
    [
        (
            "import os, sys, numpy, scipy.linalg\nsys.exit(0 if os.path.basename(__file__) == 'run.py' else 3)",
            True,
        ),
        (
            "import multiprocessing as mp\nwith mp.get_context('fork').Pool(2) as p: assert p.map(abs, [-1]) == [1]",
            True,
        ),
        ("import subprocess\nsubprocess.run(['true'])", False),
        ("import os\nos.system('true')", False),
        ("import os\nos.execv('/bin/true', ['true'])", False),
        ("import ctypes\nctypes.CDLL(None).getpid()", False),
        ("import ctypes\nctypes.CDLL('libc.so.6')", False),
    ],
)
def test_launcher_refuses_other_programs_and_native_calls(tmp_path, body, allowed):
    import subprocess

    (tmp_path / "run.py").write_text(body + "\n")
    r = subprocess.run(
        [sys.executable, "-c", verify_core.LAUNCHER, str(tmp_path / "run.py")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert (r.returncode == 0) == allowed, r.stderr


def test_nesting_check_is_linear_and_fails_an_unterminated_string():
    """Local QA 2026-12-21: the string-skipping pattern restarted at every quote of an unterminated string, so a few MB
    of out.json could hold the verifier for hours. One pass now; an unterminated string fails the job."""
    import time

    text = '{"a": "' + '\\"' * 2_000_000
    t = time.monotonic()
    with pytest.raises(ValueError):
        verify_core.check_depth(text)
    assert time.monotonic() - t < 2.0
    verify_core.check_depth('{"a": [1, [2, {"b": "x\\"]]"}]], "c": "[[[["}')
    with pytest.raises(verify_core.OutOfRange):
        verify_core.check_depth('{"a":' + "[" * 33 + "]" * 33 + "}")


def test_run_lock_is_purged_between_jobs():
    """Local QA 2026-12-21: /run/lock (and /var/lock, a link to it) is writable by every user in the verifier image."""
    assert "/run/lock" in verify_core.SHARED_DIRS


def test_verify_removes_a_planted_text_reward(tmp_path, monkeypatch):
    """Local QA 2026-12-21: the platform reads reward.txt when reward.json is missing, and may hand over the log folder
    writable by every user. A reward.txt present at the start, or after an evaluation error, is removed."""
    import verify

    out = tmp_path / "reward.json"
    planted = tmp_path / "reward.txt"
    planted.write_text("1.0")

    def broken(manifest, private):
        assert not planted.exists()
        planted.write_text("1.0")  # as if a job planted it during the run
        raise RuntimeError("evaluation error")

    monkeypatch.setattr(verify, "load_release", broken)
    ctx = verify.VerificationContext(
        solver=tmp_path,
        private=tmp_path,
        manifest=tmp_path,
        output=out,
        budget_seconds=1,
    )
    with pytest.raises(RuntimeError):
        verify.verify(ctx)
    assert not planted.exists() and not out.exists()
