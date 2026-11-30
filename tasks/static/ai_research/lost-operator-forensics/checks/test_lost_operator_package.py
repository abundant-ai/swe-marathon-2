"""Catch drift between the shared sources and their copies, leaks of the hidden operator, and
exhibits that stop pinning the constants down."""

import ast
import importlib.util
import math
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

TASK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK / "common"))
sys.path.insert(0, str(TASK / "scripts"))
from hidden_op import Operator as Hidden

EXHIBITS = [
    "01_whiteboard.png",
    "02_events_run_a.png",
    "03_events_run_b.png",
    "04_ci_running_stats.png",
    "05_ci_score.png",
    "06_spectrum.png",
    "07_debug_dumps.png",
    "08_bias_dump.png",
    "09_run_a_curves.png",
    "10_budget_audit.png",
]
# every value that exists only in the hidden operator or the exhibit generator: the eight
# constants (v3, and the v2 values they replaced) to four digits, their names, the v2
# operator seeds, and the 63-bit seeds of the three logged runs
SECRET = re.compile(
    r"\b(227|517|40613|52217|31489)\b"
    r"|\b(0\.9781|0\.993[34]|0\.059[78]|0\.0902[56]|0\.454[01]|2\.10[89])"
    r"|\b(0\.0286[78]|0\.0709[34]|0\.461[89]|2\.23[78])"
    r"|\b\d{15,20}\b"
    r"|MATURITY|RHO0|RHO1|CAPG|CAPP|BETA_U|BETA_F"
)
PLOTDATA = TASK / "checks" / "exhibit_plotdata.npz"


def plotdata() -> dict:
    if not PLOTDATA.exists():
        pytest.skip(
            "run scripts/make_exhibits.py with --plotdata checks/exhibit_plotdata.npz"
        )
    return dict(np.load(PLOTDATA))


def test_secret_pattern_matches_the_hidden_operator() -> None:
    for name in ("K", "MATURITY", "BETA_U", "BETA_F", "RHO0", "RHO1", "CAPG", "CAPP"):
        assert SECRET.search(repr(getattr(Hidden, name))), name
    generator = (TASK / "scripts" / "make_exhibits.py").read_text()
    seeds = re.search(r"\nSEEDS = \{(.*?)\n\}", generator, re.DOTALL).group(1)
    found = re.findall(r"\d{6,}", seeds)
    assert len(found) == 9, found
    for seed in found:
        assert SECRET.search(seed), seed


def test_copies_of_common_sources_are_current() -> None:
    proc = subprocess.run(
        [sys.executable, "-I", str(TASK / "scripts" / "sync_common.py"), "--check"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout


def test_candidate_image_never_sees_the_hidden_operator() -> None:
    for root, _, files in os.walk(TASK / "environment"):
        for name in files:
            path = Path(root) / name
            assert name != "hidden_op.py", path
            if path.suffix in {".py", ".txt", ".md", ".json", ".sh", ""}:
                text = path.read_text(errors="replace")
                assert not SECRET.search(text), f"hidden constant in {path}"


def test_instruction_discloses_no_constant_or_seed() -> None:
    text = (TASK / "instruction.md").read_text()
    match = SECRET.search(text)
    assert match is None, match.group(0)
    assert "operator seed |" not in text
    # the logged runs' initialisation and data-order seeds are withheld
    assert not re.search(r"Net\([^)]*seed\s*=\s*\d", text)
    assert not re.search(r"train\([^)]*\d+\s*,\s*op=", text)


def test_exhibits_carry_no_text_chunks() -> None:
    folder = TASK / "environment" / "resources" / "exhibits"
    for name in EXHIBITS:
        data = (folder / name).read_bytes()
        assert data.startswith(b"\x89PNG"), name
        pos = 8
        while pos < len(data):
            length, kind = struct.unpack(">I4s", data[pos : pos + 8])
            assert kind not in {b"tEXt", b"zTXt", b"iTXt"}, (name, kind)
            pos += 12 + length


def test_grader_public_directory_holds_only_public_files() -> None:
    dockerfile = (TASK / "tests" / "Dockerfile").read_text()
    public = [
        line
        for line in dockerfile.splitlines()
        if "/opt/lof" in line and line.startswith("COPY")
    ]
    assert public, "the grader must stage child.py under /opt/lof"
    for line in public:
        assert "hidden_op" not in line and "verify" not in line, line


def test_stub_does_nothing() -> None:
    spec = importlib.util.spec_from_file_location(
        "lof_stub", TASK / "environment" / "resources" / "op.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    op = module.Operator(None, None, None, seed=0)
    op.observe([])
    assert op.step() is None


def test_only_the_event_logs_show_state_before_the_first_replacement() -> None:
    d = plotdata()
    # rows are (t, layer, eligible, replaced); 02, 03 and 10 are allowed to start at t = 0
    first = min(
        int(ev[ev[:, 3] > 0, 0].min())
        for ev in (d["e02_events"], d["e03_events"], d["e10_c_events"])
    )
    assert first >= Hidden.MATURITY
    shown = {f"06 panel {k}": int(d[f"e06_{k}_meta"][0]) for k in range(5)}
    for k in range(3):
        shown[f"07 dump {k}"] = int(d[f"e07_{k}_meta"][0])
    shown["08"] = int(d["e08_meta"][0])
    first_task, steps = (int(v) for v in d["e09_meta"])
    shown["09"] = first_task * steps  # the step at which its first plotted task ends
    for name, t in shown.items():
        assert t >= first, (
            f"exhibit {name} shows step {t}, before the first replacement {first}"
        )


def test_score_exhibit_separates_the_alternatives() -> None:
    import derive_constants

    d = plotdata()
    gaps = derive_constants.separation(d, Hidden.BETA_U, Hidden.BETA_F)
    worst = min(gaps, key=gaps.get)
    assert gaps[worst] >= 0.04, (worst, gaps[worst])


def test_cap_shape_is_recoverable_from_the_spectrum_exhibit() -> None:
    """Read at +-2 px, exhibit 06 bounds (CAPG, CAPP) to a box that holds the truth, and
    every corner of it passes the capped-rank tolerance with 1.5x headroom. A missed gain
    halving (about 15 % at rank 1) must still fail it by a wide margin."""
    import derive_constants

    d = plotdata()
    tol = verifier_constant("TOL_CAPPED")
    for seed in range(6):
        G, P, rows = derive_constants.cap_box(d, np.random.default_rng(seed))
        for name, (lo, hi) in (("CAPG", G), ("CAPP", P)):
            truth = getattr(Hidden, name)
            assert not math.isnan(lo), name
            assert lo <= truth <= hi, (name, lo, hi)
        miss = derive_constants.corner_miss(rows, Hidden.CAPG, Hidden.CAPP)
        assert 1.5 * miss <= tol, (seed, miss, tol)
    assert (1 + Hidden.CAPG) / (1 + Hidden.CAPG / 2) - 1 > 10 * tol


def test_each_spectrum_panel_shows_the_gain_its_layer_had() -> None:
    d = plotdata()
    gains = [float(d[f"e06_{k}_meta"][4]) for k in range(5)]
    assert gains == [1.0, 0.5, 1.0, 0.5, 0.5]
    assert "e06_5_meta" not in d
    for k in range(5):
        ratio, capped = d[f"e06_{k}_ratio"], d[f"e06_{k}_capped"]
        cap = 1 + gains[k] * Hidden.CAPG * d[f"e06_{k}_x"] ** Hidden.CAPP
        assert capped.sum() >= 8
        assert np.allclose(ratio[capped], cap[capped], rtol=1e-9)


def verifier_constant(name: str):
    tree = ast.parse((TASK / "tests" / "verify.py").read_text())
    return next(
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == name
    )


def test_held_out_runs_avoid_the_ambiguous_maturity_ages() -> None:
    """The exhibits pin MATURITY only to a window. At every event of a held-out run, no unit
    may have an age inside it, or two readings the exhibits allow would disagree."""
    import derive_constants
    from stream import STEPS_PER_TASK

    runs = verifier_constant("RUNS")
    K = Hidden.K
    lo, hi = derive_constants.maturity_window(plotdata(), K)
    assert lo <= Hidden.MATURITY <= hi
    for _, depth, _, _, n_tasks in runs:
        steps = n_tasks * STEPS_PER_TASK
        for i in range(depth):
            for t in range(1, steps + 1):
                if t % K != (i * K) // depth:
                    continue
                # original units are t steps old, replaced ones a multiple of K
                ages = {t} | set(range(K, t, K))
                assert not any(lo <= a < hi for a in ages), (depth, i, t)


def held_out_schedules():
    import make_exhibits
    from stream import STEPS_PER_TASK

    for width, depth, _, _, n_tasks in verifier_constant("RUNS"):
        steps = n_tasks * STEPS_PER_TASK
        yield width, depth, make_exhibits.schedule_counts(width, depth, steps)


def test_run_b_pins_the_settle_threshold() -> None:
    import make_exhibits

    make_exhibits.check_threshold()


def test_held_out_runs_never_sit_just_below_the_width() -> None:
    """Run b rules out thresholds at width - 1 and below, but a relative threshold a * width
    with a in (95/96, 1] fits it too. No held-out layer may reach a running count in
    [ceil(95/96 * width), width - 1] before it settles, so those readings score the same."""
    import make_exhibits

    for width, depth, planned in held_out_schedules():
        lo = math.ceil(95 / 96 * width)
        for i in range(depth):
            for _, _, _, after, settled in make_exhibits.layer_trace(planned, i):
                if not settled:
                    assert not lo <= after <= width - 1, (width, depth, i, after)


def test_held_out_runs_spend_enough_events_settled() -> None:
    for width, depth, planned in held_out_schedules():
        share = sum(e[4] for e in planned) / len(planned)
        assert share >= 0.4, (width, depth, share)


def test_debug_dumps_pin_the_dormant_rule() -> None:
    """Rerun every exhibit 07 assertion on the recorded dump states, and parse the rendered
    text back."""
    import make_exhibits

    d = plotdata()
    recs = []
    for k in range(3):
        t, i = (int(v) for v in d[f"e07_{k}_meta"])
        r = {"t": t, "i": i}
        for key in ("u", "f", "age", "dormant", "hist", "last"):
            r[key] = d[f"e07_{k}_{key}"]
        r["sel"] = [int(j) for j in d[f"e07_{k}_sel"]]
        recs.append(r)
        assert list(d[f"e07_{k}_rows"]) == make_exhibits.dump_rows(r)
        make_exhibits.parse_back(make_exhibits.dump_text(r, "x"), r)
    bound, nxt = make_exhibits.check_dumps(recs)
    assert (bound, nxt) == tuple(float(v) for v in d["e07_tau"])


@pytest.mark.skipif(
    not os.environ.get("LOF_SLOW"), reason="trains the held-out runs; set LOF_SLOW=1"
)
def test_dormant_rule_changes_enough_held_out_selections() -> None:
    """On at least 30 % of all held-out events, putting dormant units first picks another
    set than the lowest scores would."""
    from stream import Adam, Net, train

    tally = {"events": 0, "differs": 0}

    class Count(Hidden):
        def select(self, i, n):
            sel = super().select(i, n)
            el = np.flatnonzero(self.age[i] >= self.MATURITY)
            low = np.sort(el[np.lexsort((el, self.u[i][el]))][:n])
            tally["differs"] += not np.array_equal(sel, low)
            return sel

        def _fire(self, i):
            tally["events"] += 1
            return super()._fire(i)

    for width, depth, seed, op_seed, n_tasks in verifier_constant("RUNS"):
        net = Net(width, depth, seed=seed)
        opt = Adam(net)
        op = Count(net, net.state(), opt, seed=op_seed)
        train(net, opt, range(n_tasks), seed, op=op)
    assert tally["differs"] >= 0.3 * tally["events"], tally
