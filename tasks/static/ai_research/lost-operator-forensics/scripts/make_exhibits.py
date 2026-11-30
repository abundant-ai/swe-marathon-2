"""Render the evidence exhibits from real runs of the hidden operator (author-only).

usage: python make_exhibits.py OUT_DIR [--plotdata PATH]

Needs numpy and matplotlib. Writes PNG exhibits with no text metadata. With --plotdata it also
writes every plotted array, the event logs and each axis's pixel geometry to an .npz file.
That file is author-only: write it to checks/exhibit_plotdata.npz, which never reaches an image.
scripts/derive_constants.py and the package checks read it to confirm that the constants can be
recovered from the rendered pixels and that no exhibit shows the state before the maturity
window closes.

The seeds of the three logged runs (network initialisation, data order and operator) live only
in SEEDS below. They are 63-bit values drawn with `secrets` and deliberately left out of the
instruction: without them the runs cannot be replayed at all, so every hypothesis has to be
checked against what the exhibits show.
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import (
    FixedLocator,
    FuncFormatter,
    MultipleLocator,
    NullFormatter,
)

TASK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK / "common"))
from hidden_op import Operator
from stream import STEPS_PER_TASK, Adam, Net, train

# private: never copy these into environment/ or instruction.md (checks/ enforces it)
# name: (network seed, data-order seed, operator seed)
SEEDS = {
    "a": (3740412461964114403, 354084885202931456, 3782081710417877898),
    "b": (8801380137533529877, 1029217233734785020, 1723413391018127942),
    "c": (173247260213127876, 2181859663334106755, 1498734033738580275),
}
RUNS = {
    # name: (label, width, depth, tasks)
    "a": ("0412-a", 128, 3, 24),
    "b": ("0412-b", 96, 4, 30),
    "c": ("0507-c", 384, 2, 80),
}
# exhibit 07: (run, step, layer) of the three debug dumps; main() asserts what they pin
DUMPS = [("a", 3026, 1), ("b", 1418, 1), ("b", 2610, 2)]
DUMP_TOP = 24  # lowest-score eligible units listed in every dump
DUMP_BATCHES = 3  # batches of activity history shown
FIXTURE_NET_SEED, FIXTURE_DATA_SEED, FIXTURE_CALLS = 70, 5, 150
FIRST_REPLACEMENT = 529  # no u, f or spectrum may be shown from before this step

DPI = 110
plt.rcParams.update({"font.size": 11, "axes.titlesize": 12, "figure.dpi": DPI})
SAVE = {"dpi": DPI, "metadata": {"Software": None}}
PLOT: dict[str, np.ndarray] = {}


def save(fig, path: Path) -> None:
    fig.savefig(path, **SAVE)
    plt.close(fig)


def axis_geometry(fig, ax, key: str) -> None:
    """Record data limits and the axis box in rendered pixels (origin bottom-left)."""
    fig.canvas.draw()
    box = ax.get_window_extent()
    x0, x1 = ax.get_xlim()
    y0, y1 = ax.get_ylim()
    PLOT[f"px_{key}"] = np.array(
        [x0, x1, y0, y1, box.x0, box.x1, box.y0, box.y1, ax.get_yscale() == "log"],
        dtype=float,
    )


# --------------------------------------------------------------------------- runs
class Spy(Operator):
    """The hidden operator plus an event log and state captures at chosen events."""

    def __init__(self, *args, capture=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.capture = set(capture)
        self.log: list[tuple[int, int, int, int]] = []
        self.settled_log: dict[tuple[int, int], bool] = {}
        self.spec: dict[tuple[int, int], dict] = {}
        self.caps: dict[tuple[int, int], dict] = {}
        self.active = [[] for _ in range(self.depth)]
        self.last_mean = [None] * self.depth

    def observe(self, acts) -> None:
        super().observe(acts)
        for i, h in enumerate(acts):
            h = np.asarray(h)
            self.active[i] = (self.active[i] + [(h > 0).sum(0)])[-DUMP_BATCHES:]
            self.last_mean[i] = h.mean(0)

    def _fire(self, i: int):
        net = self.net
        eligible = int((self.age[i] >= self.MATURITY).sum())
        capv = self.cap(i)
        settled = self.settled[i]
        pre = None
        if (self.t, i) in self.capture:
            pre = {
                "W": [w.copy() for w in net.W],
                "b": [b.copy() for b in net.b],
                "u": self.u[i].copy(),
                "f": self.f[i].copy(),
                "age": self.age[i].copy(),
                "dormant": self.dormant[i].copy(),
                "active": np.array(self.active[i]),
                "last_mean": self.last_mean[i].copy(),
            }
        sel, s = super()._fire(i)
        s = np.asarray(s)
        self.log.append((self.t, i, eligible, len(sel)))
        self.settled_log[(self.t, i)] = settled
        self.spec[(self.t, i)] = {
            "ratio": s / self.ref[i][: len(s)],
            "capped": np.isclose(s, capv[: len(s)], rtol=1e-9, atol=0.0),
            "settled": settled,
        }
        if pre is not None:
            self.caps[(self.t, i)] = {
                "pre": pre,
                "sel": sel,
                "b_post": net.b[i + 1].copy(),
            }
        return sel, s.tolist()


def evidence_run(name: str, capture=(), op=True):
    _, width, depth, n_tasks = RUNS[name]
    net_seed, data_seed, op_seed = SEEDS[name]
    net = Net(width, depth, seed=net_seed)
    init = net.state()
    opt = Adam(net)
    spy = Spy(net, init, opt, seed=op_seed, capture=capture) if op else None
    accs, deads = train(net, opt, range(n_tasks), data_seed, op=spy)
    return {"net": net, "init": init, "op": spy, "accs": accs, "deads": deads}


def schedule_counts(
    width: int, depth: int, steps: int
) -> list[tuple[int, int, int, int, bool]]:
    """Event steps, eligible counts, replacement counts and the settled flag in force at each
    event, without training anything.

    Which units are replaced depends on the data, but how many are eligible does not: a
    replaced unit is eligible again once its age reaches the threshold, and its age is known
    from the step it was replaced at. The settled flag depends only on the running count. The
    counts are therefore fixed by K, the threshold and the rates alone.
    """
    op = Operator.__new__(Operator)
    op.depth = depth
    out = []
    for i in range(depth):
        births = {0: width}
        carry, cum, settled = 0.0, 0, False
        rho = op.rho(i)
        for t in range(1, steps + 1):
            if not op.fires(i, t):
                continue
            ripe = sorted(b for b in births if t - b >= Operator.MATURITY)
            eligible = sum(births[b] for b in ripe)
            carry += (rho / 2 if settled else rho) * eligible
            n = math.floor(carry)
            carry -= n
            left = n
            for b in ripe:
                take = min(left, births[b])
                births[b] -= take
                left -= take
            births = {b: c for b, c in births.items() if c}
            if n:
                births[t] = n
            out.append((t, i, eligible, n, settled))
            cum += n
            if not settled and cum >= width:
                settled = True
    return sorted(out)


# --------------------------------------------------------------------------- exhibits
def whiteboard(path: Path) -> None:
    fig = plt.figure(figsize=(15.5, 8.6))
    fig.patch.set_facecolor("#eceee9")
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_axis_off()
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 60)
    blue, red, black = "#1f3f9a", "#a3241f", "#222222"
    kw = {"family": "DejaVu Sans", "fontstyle": "italic"}
    ax.text(
        4,
        55,
        "plasticity keeper v4  (what runs between optimizer steps)",
        color=black,
        fontsize=18,
        rotation=0.6,
        **kw,
    )
    lines = [
        (
            49.5,
            blue,
            "every step:   per hidden unit keep a running SCORE  (decay ?)",
        ),
        (
            46.0,
            blue,
            "                    score: what the unit feeds forward, centred on its running mean, normalised",
        ),
        (
            42.5,
            blue,
            "                    and a running MEAN ACTIVATION  (its own, slower decay ?)",
        ),
        (36.5, red, "every K steps, PER LAYER  (layers do NOT fire together!):"),
        (32.5, red, "     1. only units older than ? are candidates"),
        (
            29.0,
            red,
            "     2. replace the lowest-score candidates.  budget: rate ? per eligible unit,",
        ),
        (
            25.5,
            red,
            "         remainder carried;  deeper layers turn over faster",
        ),
        (
            22.0,
            red,
            "     3. keep the function: next layer absorbs their average output",
        ),
        (
            18.5,
            red,
            "     4. fresh incoming weights (init dist), bias 0, outgoing 0, optimizer state 0",
        ),
        (
            15.0,
            red,
            "     5. cap each rank against its init value  (ratio ?, not flat)",
        ),
        (
            8.5,
            black,
            "output layer: untouched     ages / scores / means of replaced units -> 0",
        ),
    ]
    for y, c, s in lines:
        ax.text(4, y, s, color=c, fontsize=15, rotation=0.35, **kw)
    rng = np.random.default_rng(7)
    for cx, cy in [(80, 33.0), (66, 29.4), (78, 15.4), (88, 49.9)]:
        for _ in range(60):
            ax.add_patch(
                plt.Circle(
                    (cx + rng.normal(0, 3.2), cy + rng.normal(0, 0.9)),
                    0.8,
                    color="#d9dbd5",
                    alpha=0.35,
                    lw=0,
                )
            )
    ax.text(70, 2.5, "(photo of the lab whiteboard, Apr)", color="#666", fontsize=10)
    save(fig, path)


def raster(path: Path, run, name: str) -> None:
    label, width, depth, n_tasks = RUNS[name]
    steps = n_tasks * STEPS_PER_TASK
    evs = sorted(run["op"].log)
    PLOT[f"e{path.name[:2]}_events"] = np.array(evs, dtype=np.int64)
    zoom = 800
    fig, axes = plt.subplots(
        2, 1, figsize=(20, 10.5), gridspec_kw={"height_ratios": [1, 1]}
    )
    for ax, lim in zip(axes, (steps, zoom)):
        for t, i, _, n in evs:
            if t > lim:
                continue
            y = depth - 1 - i
            ax.vlines(
                t, y - 0.32, y + 0.32, color="#2b5aa8" if n else "#9aa9c3", lw=1.4
            )
            ax.text(
                t + (lim / 400),
                y + 0.36,
                str(n),
                ha="left",
                va="bottom",
                fontsize=7 if lim == steps else 10,
                color="#a3241f" if n else "#6b7280",
            )
        ax.set_yticks(range(depth))
        ax.set_yticklabels([f"hidden layer {depth - 1 - k}" for k in range(depth)])
        ax.set_ylim(-0.6, depth - 0.05)
        ax.set_xlim(0, lim)
        ax.set_xlabel("optimizer step")
    ax = axes[0]
    ax.xaxis.set_major_locator(MultipleLocator(100))
    ax.xaxis.set_major_formatter(
        FuncFormatter(lambda v, _: f"{int(v)}" if int(v) % 500 == 0 else "")
    )
    ax.grid(axis="x", which="major", alpha=0.3)
    ax.set_title(
        f"run {label}: width {width}, depth {depth}, {n_tasks} tasks"
        "\nevery operator event; the number is how many units were replaced"
        " (0 = spectrum step only).  ticks every 100 steps"
    )
    ax = axes[1]
    ax.xaxis.set_major_locator(MultipleLocator(100))
    ax.xaxis.set_minor_locator(MultipleLocator(10))
    ax.grid(axis="x", which="major", alpha=0.5)
    ax.grid(axis="x", which="minor", alpha=0.18)
    ax.set_title(f"same run, first {zoom} steps (minor ticks every 10 steps)")
    fig.tight_layout()
    axis_geometry(fig, axes[1], f"{path.name[:2]}_zoom")
    save(fig, path)


def ci_impulse(path: Path) -> None:
    """Frozen CI fixture: one unit, observe() called directly with hand-made batches."""

    class Frozen:
        def __init__(self):
            self.W = [np.ones((1, 1)), np.ones((1, 1))]

    def response(burst):
        net = Frozen()
        op = Operator.__new__(Operator)
        op.net = net
        op.u, op.f, op.age = [np.zeros(1)], [np.zeros(1)], [np.zeros(1, dtype=np.int64)]
        op.dormant = [np.zeros(1, dtype=bool)]
        us, fs = [], []
        for n in range(401):
            op.observe([burst if n == 0 else np.zeros_like(burst)])
            us.append(op.u[0][0])
            fs.append(op.f[0][0])
        return np.array(us), np.array(fs)

    u_a, _ = response(np.array([[0.8], [-0.8]]))
    _, f_b = response(np.array([[0.8], [0.8]]))
    n = np.arange(401)
    ya, yb = u_a / u_a[0], f_b / f_b[0]
    PLOT["e04_n"] = n
    PLOT["e04_A"] = ya
    PLOT["e04_B"] = yb
    fig, axes = plt.subplots(1, 2, figsize=(18, 10.5))
    panels = [
        (
            axes[0],
            ya,
            (1e-4, 1.0),
            (
                "A  stored score after one zero-mean burst\n"
                "call 0: batch rows +a and -a;  every later call: zeros"
            ),
            "stored score / its value after call 0",
            "#2b5aa8",
        ),
        (
            axes[1],
            yb,
            (1e-2, 1.0),
            (
                "B  stored mean activation after one positive burst\n"
                "call 0: batch rows +a and +a;  every later call: zeros"
            ),
            "stored mean activation / its value after call 0",
            "#e08a1e",
        ),
    ]
    for k, (ax, y, lim, title, ylabel, color) in enumerate(panels):
        ax.semilogy(n, y, color=color, lw=1.6)
        ax.set_xlim(0, 400)
        ax.set_ylim(*lim)
        ax.xaxis.set_major_locator(MultipleLocator(100))
        ax.yaxis.set_major_locator(FixedLocator([10.0**e for e in range(-4, 1)]))
        ax.yaxis.set_minor_locator(FixedLocator([]))
        ax.yaxis.set_minor_formatter(NullFormatter())
        ax.grid(True, axis="y", which="major", alpha=0.4)
        ax.set_xlabel("observe() calls after the burst")
        ax.set_ylabel(ylabel)
        ax.set_title(title, fontsize=11)
        axis_geometry(fig, ax, "04" + "AB"[k])
    fig.suptitle(
        "CI artifact  tests/test_running_stats.py::test_impulse_response   PASSED\n"
        "single unit, incoming and outgoing weights 1, all state starts at 0",
        fontsize=12,
    )
    fig.tight_layout()
    for k, ax in enumerate(axes):
        axis_geometry(fig, ax, "04" + "AB"[k])
    save(fig, path)


def fixture_scores() -> np.ndarray:
    net = Net(16, 2, seed=FIXTURE_NET_SEED)
    op = Operator(net, net.state(), None, seed=0)
    rng = np.random.default_rng(FIXTURE_DATA_SEED)
    for _ in range(FIXTURE_CALLS):
        _, acts, _ = net.forward(rng.standard_normal((32, 64)))
        op.observe(acts)
    return op.u[0].copy()


def ci_utility(path: Path) -> None:
    u = fixture_scores()
    PLOT["e05_u"] = u
    fig, ax = plt.subplots(figsize=(17, 10.5))
    ax.bar(np.arange(16), u, color="#2b5aa8", width=0.7)
    ax.set_yscale("log")
    lo = 10 ** (math.floor(math.log10(u.min()) * 10) / 10)
    hi = 10 ** (math.ceil(math.log10(u.max()) * 10) / 10)
    ax.set_ylim(lo, hi)
    major = [
        m * 10.0**e
        for e in range(-4, 1)
        for m in (1, 1.25, 1.5, 2, 3, 4, 5, 6, 7, 8, 9)
    ]
    minor = [m * 10.0**e for e in range(-4, 1) for m in np.arange(1, 10, 0.25)]
    ax.yaxis.set_major_locator(FixedLocator(major))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
    ax.yaxis.set_minor_locator(FixedLocator(minor))
    ax.yaxis.set_minor_formatter(NullFormatter())
    ax.grid(True, axis="y", which="major", alpha=0.55)
    ax.grid(True, axis="y", which="minor", alpha=0.18)
    ax.set_xticks(np.arange(16))
    ax.set_xlim(-0.6, 15.6)
    ax.set_xlabel("unit of hidden layer 0")
    ax.set_ylabel("stored score after the last call (log scale)")
    ax.set_title(
        "CI artifact  tests/test_score.py::test_score_fixture   PASSED\n"
        f"net = Net(16, 2, seed={FIXTURE_NET_SEED});  rng = np.random.default_rng("
        f"{FIXTURE_DATA_SEED});  fresh operator state;  {FIXTURE_CALLS} times: "
        "X = rng.standard_normal((32, 64)), acts = net.forward(X)[1], observe(acts)\n"
        "no optimizer step and no step() call in between; minor grid lines at 0.25 "
        "steps of the leading digit",
        fontsize=11,
    )
    fig.tight_layout()
    axis_geometry(fig, ax, "05")
    save(fig, path)


# ---------------------------------------------------------------------- exhibit 06
def spectrum_coverage(op, t: int, layer: int) -> tuple:
    rec = op.spec[(t, layer)]
    x = op.ref[layer] / op.ref[layer][0]
    cov = x[rec["capped"]]
    return (round(float(cov.max() - cov.min()), 3) if len(cov) else 0.0, len(cov), t)


def pick_spectrum_event(op, layer: int, steps, settled: bool) -> int:
    cands = [
        t
        for t in steps
        if (t, layer) in op.spec and op.spec[(t, layer)]["settled"] == settled
    ]
    return max(cands, key=lambda t: spectrum_coverage(op, t, layer))


def spectrum(path: Path, panels) -> None:
    fig, axes = plt.subplots(3, 2, figsize=(19, 22))
    axes = axes.ravel()
    for ax in axes[len(panels) :]:
        ax.set_axis_off()
    for k, (ax, (run, name, layer, t)) in enumerate(zip(axes, panels)):
        op = run["op"]
        rec = op.spec[(t, layer)]
        ref = op.ref[layer]
        x = ref / ref[0]
        ratio, capped = rec["ratio"], rec["capped"]
        mult = 0.5 if rec["settled"] else 1.0
        label, width, depth = RUNS[name][:3]
        PLOT[f"e06_{k}_ratio"] = ratio
        PLOT[f"e06_{k}_capped"] = capped
        PLOT[f"e06_{k}_x"] = x
        PLOT[f"e06_{k}_meta"] = np.array([t, layer, width, depth, mult])
        ax.scatter(
            x[capped], ratio[capped], s=16, color="#2b5aa8", zorder=3, label="capped"
        )
        ax.scatter(
            x[~capped],
            ratio[~capped],
            s=16,
            facecolors="none",
            edgecolors="#2b5aa8",
            lw=0.8,
            zorder=3,
            label="below the cap",
        )
        ax.set_ylim(0.9, 1.6)
        ax.set_xlim(0.0, 1.02)
        ax.xaxis.set_major_locator(MultipleLocator(0.1))
        ax.yaxis.set_major_locator(MultipleLocator(0.1))
        ax.grid(True, which="major", alpha=0.45)
        ax.set_xlabel(
            "s0_r / s0_1  (rank r's singular value at initialisation, over rank 1's)"
        )
        ax.set_ylabel("singular value after the event / same rank at initialisation")
        ax.set_title(
            f"run {label}, hidden layer {layer}, event at step {t}", fontsize=12
        )
        ax.legend(loc="upper left", fontsize=10)
    fig.suptitle(
        "debug plots: spectrum of a hidden layer's incoming weights right after an "
        "operator event, one point per rank (y range clipped to 0.9 to 1.6)",
        fontsize=13,
    )
    fig.tight_layout(rect=(0, 0, 1, 0.985))
    for k, ax in enumerate(axes[: len(panels)]):
        axis_geometry(fig, ax, f"06_{k}")
    save(fig, path)


# ---------------------------------------------------------------------- exhibit 07
def dump_record(run, t: int, layer: int) -> dict:
    cap = run["op"].caps[(t, layer)]
    pre = cap["pre"]
    return {
        "t": t,
        "i": layer,
        "u": pre["u"],
        "f": pre["f"],
        "age": pre["age"],
        "dormant": pre["dormant"],
        "hist": pre["active"],
        "last": pre["last_mean"],
        "sel": list(cap["sel"]),
    }


def rule_pick(r, first, n: int, inner: str = "u") -> set:
    """n eligible units: the `first` group (ordered by `inner`), then the rest by score."""
    el = np.flatnonzero(r["age"] >= Operator.MATURITY)
    u, age, g = r["u"][el], r["age"][el], first[el]
    f = r["f"][el]
    inner_key = {
        "u": u,
        "index": el,
        "old": -age,
        "young": age,
        "f": f,
        "-f": -f,
    }[inner]
    order = np.lexsort((el, np.where(g, inner_key, u), ~g))
    return set(el[order[:n]].tolist())


def rival_picks(r) -> dict:
    n, h = len(r["sel"]), r["hist"]
    quiet = h[-1] == 0
    return {
        "lowest score": rule_pick(r, np.zeros(len(r["u"]), bool), n),
        "dormant last": rule_pick(r, ~quiet, n),
        "dormant by index": rule_pick(r, quiet, n, "index"),
        "dormant oldest first": rule_pick(r, quiet, n, "old"),
        "dormant youngest first": rule_pick(r, quiet, n, "young"),
        "dormant by lowest stored mean": rule_pick(r, quiet, n, "f"),
        "dormant by highest stored mean": rule_pick(r, quiet, n, "-f"),
        "dormant over 2 batches": rule_pick(r, (h[-2:] == 0).all(0), n),
        "dormant over 3 batches": rule_pick(r, (h[-3:] == 0).all(0), n),
        "dormant in any of 2 batches": rule_pick(r, (h[-2:] == 0).any(0), n),
        "dormant in any of 3 batches": rule_pick(r, (h[-3:] == 0).any(0), n),
        "at most 1 active row": rule_pick(r, h[-1] <= 1, n),
        "at most 2 active rows": rule_pick(r, h[-1] <= 2, n),
    }


def dump_rows(r) -> list[int]:
    el = np.flatnonzero(r["age"] >= Operator.MATURITY)
    low = el[np.lexsort((el, r["u"][el]))][:DUMP_TOP]
    quiet = el[(r["hist"][:, el] == 0).any(0)]
    rows = set(low.tolist()) | set(quiet.tolist())
    return sorted(rows, key=lambda j: (r["u"][j], j))


def dump_facts(r) -> set:
    sel = set(r["sel"])
    h, u, f = r["hist"], r["u"], r["f"]
    el = r["age"] >= Operator.MATURITY
    low = rival_picks(r)["lowest score"]
    out = set()
    if any(h[-1, j] == 0 and h[-2, j] > 0 and j not in low for j in sel):
        out.add("inactive on the last batch only")
    quiet_sel = [j for j in sel if h[-1, j] == 0]
    for x in np.flatnonzero(el & (h[-1] == 1)):
        if x not in sel and any(u[y] > u[x] for y in quiet_sel):
            out.add("one active row passed over")
    if any(f[j] > np.median(f[el]) for j in quiet_sel):
        out.add("dormant mean above the median")
    if int((el & (h[-1] == 0)).sum()) > len(sel):
        out.add("dormant group cut")
    return out


def check_dumps(recs) -> tuple[float, float]:
    """Every assertion exhibit 07 has to carry; returns the ReDo-style tau bound."""
    for r in recs:
        n = len(r["sel"])
        el = np.flatnonzero(r["age"] >= Operator.MATURITY)
        assert 0 < n <= 18 and r["t"] >= FIRST_REPLACEMENT and len(r["hist"]) == 3
        assert np.array_equal(r["dormant"], r["hist"][-1] == 0)
        assert rule_pick(r, r["dormant"], n) == set(r["sel"])
        assert len(set(r["sel"]) ^ rival_picks(r)["lowest score"]) >= 2
        rows = dump_rows(r)
        assert set(r["sel"]) <= set(rows) and len(rows) <= 36
        order = el[np.lexsort((el, r["u"][el], ~r["dormant"][el]))]
        a, b = order[n - 1], order[n]
        if r["dormant"][a] == r["dormant"][b]:
            assert (r["u"][b] - r["u"][a]) / r["u"][a] >= 0.05, "selection gap < 5 %"
    need = {
        "inactive on the last batch only",
        "one active row passed over",
        "dormant mean above the median",
        "dormant group cut",
    }
    got = set().union(*(dump_facts(r) for r in recs))
    assert need <= got, f"missing {need - got}"
    for name in rival_picks(recs[0]):
        assert not all(rival_picks(r)[name] == set(r["sel"]) for r in recs), name
    for key in ("f", "u"):
        cuts = sorted({float(c) for r in recs for c in np.unique(r[key])} | {1e9})
        for c in cuts:
            assert not all(
                rule_pick(r, r[key] < c, len(r["sel"])) == set(r["sel"]) for r in recs
            ), f"{key} < {c} fits"

    def act(r):
        return r["last"] / max(float(r["last"].mean()), 1e-12)

    cuts = sorted(
        {
            float(c)
            for r in recs
            for c in np.unique(act(r)[r["age"] >= Operator.MATURITY])
        }
        | {0.0}
    )
    bound, nxt = 0.0, math.inf
    for c in cuts:
        if all(rule_pick(r, act(r) <= c, len(r["sel"])) == set(r["sel"]) for r in recs):
            bound = c
        else:
            nxt = c
            break
    return bound, nxt


def dump_text(r, label: str) -> str:
    sel = set(r["sel"])
    el = r["age"] >= Operator.MATURITY
    lines = [
        f">>> dump(run='{label}', event_step={r['t']}, layer={r['i']})",
        f"eligible units: {int(el.sum())}    replaced at this event: {len(sel)}",
        "",
        "unit   age   stored score   stored mean   active rows of 32   replaced",
        "                                           t-2   t-1     t",
    ]
    for j in dump_rows(r):
        a0, a1, a2 = (int(v) for v in r["hist"][:, j])
        lines.append(
            f"{j:4d}  {int(r['age'][j]):4d}   {r['u'][j]:.5e}   {r['f'][j]:.5e}"
            f"    {a0:4d}  {a1:4d}  {a2:4d}   {'yes' if j in sel else ''}"
        )
    return "\n".join(lines)


def parse_back(text: str, r) -> None:
    for line in text.splitlines()[5:]:
        parts = line.split()
        j = int(parts[0])
        assert int(parts[1]) == r["age"][j]
        for s, v in ((parts[2], r["u"][j]), (parts[3], r["f"][j])):
            assert abs(float(s) - v) <= 5.1e-6 * abs(v), (s, v)
        assert [int(p) for p in parts[4:7]] == [int(v) for v in r["hist"][:, j]]
        assert (len(parts) == 8) == (j in r["sel"])


def debug_dumps(path: Path, recs, labels) -> None:
    texts = [dump_text(r, lab) for r, lab in zip(recs, labels)]
    for text, r in zip(texts, recs):
        parse_back(text, r)
    for k, r in enumerate(recs):
        PLOT[f"e07_{k}_meta"] = np.array([r["t"], r["i"]])
        PLOT[f"e07_{k}_rows"] = np.array(dump_rows(r))
        # the full records, so the checks can rerun check_dumps without training
        for key in ("u", "f", "age", "dormant", "hist", "last", "sel"):
            PLOT[f"e07_{k}_{key}"] = np.asarray(r[key])
    fig = plt.figure(figsize=(25, 7.4))
    fig.patch.set_facecolor("#fbfaf4")
    for k, text in enumerate(texts):
        fig.text(
            0.01 + k * 0.333,
            0.975,
            text,
            family="DejaVu Sans Mono",
            fontsize=10.5,
            color="#111",
            va="top",
        )
    fig.text(
        0.01,
        0.012,
        "debug dumps at three operator events, read just before the event ran.  "
        "rows: the 24 eligible units with the lowest stored score, plus other "
        "eligible units the dump tool flagged, sorted by stored score.  "
        "t = the batch of the event's own step",
        fontsize=11,
        color="#444",
    )
    save(fig, path)


# ---------------------------------------------------------------------- 08, 09, 10
def bias_table(path: Path, run, t: int, layer: int) -> None:
    cap = run["op"].caps[(t, layer)]
    sel = cap["sel"]
    f = cap["pre"]["f"]
    w_next = cap["pre"]["W"][layer + 1]
    b_pre = cap["pre"]["b"][layer + 1]
    b_post = cap["b_post"]
    ks = [3, 17, 42, 88, 101]
    PLOT["e08_meta"] = np.array([t, layer])
    lines = [
        f">>> dump(run='{RUNS['a'][0]}', event_step={t}, layer={layer})",
        f"replaced units: {sel}",
        "",
        "unit   stored mean activation",
    ]
    for j in sel:
        lines.append(f"{j:4d}   {f[j]:22.6f}")
    lines += [
        "",
        "next-layer weights from the replaced units, read BEFORE the event:",
        "  k   " + "".join(f"{('W[k,' + str(j) + ']'):>12s}" for j in sel),
    ]
    for k in ks:
        lines.append(f"{k:3d}   " + "".join(f"{w_next[k, j]:12.6f}" for j in sel))
    lines += ["", "next-layer bias:", "  k        before         after"]
    for k in ks:
        lines.append(f"{k:3d}   {b_pre[k]:11.6f}   {b_post[k]:11.6f}")
    fig = plt.figure(figsize=(max(9.0, 1.6 + 1.25 * len(sel)), 5.6))
    fig.patch.set_facecolor("#fbfaf4")
    fig.text(
        0.03,
        0.97,
        "\n".join(lines),
        family="DejaVu Sans Mono",
        fontsize=12,
        color="#111",
        va="top",
    )
    save(fig, path)


def curves(path: Path, run, base) -> None:
    first = 4  # tasks 1 to 3 end before the first replacement
    PLOT["e09_meta"] = np.array([first, STEPS_PER_TASK])
    fig, axes = plt.subplots(1, 2, figsize=(16, 6))
    x = np.arange(1, len(run["accs"]) + 1)[first - 1 :]
    pairs = [(base[0], run["accs"]), (base[1], run["deads"])]
    for ax, (b, r), ylabel in zip(
        axes, pairs, ["end-of-task accuracy", "fraction of dead hidden units"]
    ):
        ax.plot(x, b[first - 1 :], "o-", color="#6b7280", label="plain Adam")
        ax.plot(x, r[first - 1 :], "o-", color="#2b5aa8", label="with the operator")
        ax.set_xlabel("task")
        ax.set_ylabel(ylabel)
        ax.grid(alpha=0.3)
        ax.legend()
    fig.suptitle(
        f"run {RUNS['a'][0]}: width 128, depth 3, label-permuted stream (stream.py), "
        f"150 steps per task; tasks {first} to {len(run['accs'])}"
    )
    fig.tight_layout()
    save(fig, path)


def budget_audit(path: Path, runs: dict) -> None:
    chunks = []
    for name, run in runs.items():
        label, _, depth, _ = RUNS[name]
        logged = sorted(run["op"].log)
        PLOT[f"e10_{name}_events"] = np.array(logged, dtype=np.int64)
        for i in range(depth):
            ev = [n for t, li, _, n in logged if li == i]
            if len(ev) > 30:
                half = math.ceil(len(ev) / 2)
                chunks += [(label, i, 1, ev[:half]), (label, i, 1 + half, ev[half:])]
            else:
                chunks.append((label, i, 1, ev))
    span = max(len(ev) for *_, ev in chunks)
    fig, axes = plt.subplots(len(chunks), 1, figsize=(20, 2.0 * len(chunks) + 1.2))
    for ax, (label, i, first, ns) in zip(axes, chunks):
        xs = np.arange(len(ns))
        ax.bar(xs, ns, color="#2b5aa8", width=0.7)
        for x, n in zip(xs, ns):
            ax.text(x, n + 0.4, str(n), ha="center", va="bottom", fontsize=8)
        ax.set_xticks(xs)
        ax.set_xticklabels([str(first + k) for k in xs], fontsize=8)
        ax.set_ylim(0, max(ns) + 5)
        ax.yaxis.set_major_locator(MultipleLocator(10))
        ax.yaxis.set_minor_locator(MultipleLocator(1))
        ax.grid(True, axis="y", which="major", alpha=0.45)
        ax.grid(True, axis="y", which="minor", alpha=0.12)
        ax.set_xlim(-0.6, span - 0.4)
        ax.set_ylabel(f"run {label}\nlayer {i}", fontsize=9)
    axes[-1].set_xlabel("event number within the layer")
    desc = ";  ".join(
        f"{RUNS[k][0]}: width {RUNS[k][1]}, depth {RUNS[k][2]}, {RUNS[k][3]} tasks"
        for k in runs
    )
    fig.suptitle(
        f"budget audit.  {desc}\nUnits replaced at every event of each hidden layer, in "
        "order (x labels count that layer's events from 1)",
        fontsize=12,
    )
    fig.tight_layout()
    save(fig, path)


# ---------------------------------------------------------------------- checks
def layer_trace(planned, layer: int):
    """(step, n, cum before, cum after, settled) for one layer's events."""
    cum, out = 0, []
    for t, i, _, n, settled in planned:
        if i == layer:
            out.append((t, n, cum, cum + n, settled))
            cum += n
    return out


def check_schedules(runs: dict) -> None:
    for name, run in runs.items():
        _, width, depth, n_tasks = RUNS[name]
        planned = schedule_counts(width, depth, n_tasks * STEPS_PER_TASK)
        logged = sorted(
            (t, i, e, n, run["op"].settled_log[(t, i)]) for t, i, e, n in run["op"].log
        )
        assert planned == logged, f"schedule simulation disagrees with run {name}"
    check_threshold()


def check_threshold() -> None:
    """Run b pins the threshold: layer 1 settles on reaching exactly its width, layer 2 sits
    one short of it without settling."""
    width = RUNS["b"][1]
    planned = schedule_counts(width, RUNS["b"][2], RUNS["b"][3] * STEPS_PER_TASK)
    l1 = layer_trace(planned, 1)
    cross = [k for k, e in enumerate(l1) if e[3] >= width and not e[4]]
    assert cross and l1[cross[0]][3] == width and cross[0] < len(l1) - 1
    l2 = layer_trace(planned, 2)
    assert any(e[3] == width - 1 and not e[4] for e in l2)
    assert any(e[4] for e in l2)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--plotdata", type=Path)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)

    # the counts are seed-free, so 08's event comes from the schedule alone
    plan_a = schedule_counts(*RUNS["a"][1:3], RUNS["a"][3] * STEPS_PER_TASK)
    t08 = next(t for t, i, _, n, _ in plan_a if t > 1500 and i == 0 and n >= 3)
    capture = {k: {(t, i) for r, t, i in DUMPS if r == k} for k in RUNS}
    run_a = evidence_run("a", capture=capture["a"] | {(t08, 0)})
    run_b = evidence_run("b", capture=capture["b"])
    run_c = evidence_run("c", capture=capture["c"])
    runs = {"a": run_a, "b": run_b, "c": run_c}
    check_schedules(runs)
    base_net = Net(RUNS["a"][1], RUNS["a"][2], seed=SEEDS["a"][0])
    base = train(base_net, Adam(base_net), range(RUNS["a"][3]), SEEDS["a"][1])

    # 06: run c layer 1 at the event that crosses its width and three events later,
    # run c layer 0 after layer 1 settled and before layer 0 did, run b layer 1 settled,
    # and run c layer 1 once it has replaced more than twice its width (the gain stays
    # halved: it does not keep falling with the running count)
    op_c, op_b = run_c["op"], run_b["op"]
    plan_c = schedule_counts(*RUNS["c"][1:3], RUNS["c"][3] * STEPS_PER_TASK)
    c1 = layer_trace(plan_c, 1)
    k = next(k for k, e in enumerate(c1) if e[3] >= RUNS["c"][1])
    t_cross, t_later = c1[k][0], c1[k + 3][0]
    assert not op_c.spec[(t_cross, 1)]["settled"] and op_c.spec[(t_later, 1)]["settled"]
    c0 = [e for e in layer_trace(plan_c, 0) if e[0] > t_cross and e[3] < RUNS["c"][1]]
    t_c0 = pick_spectrum_event(op_c, 0, [e[0] for e in c0], settled=False)
    t_b1 = pick_spectrum_event(
        op_b, 1, [t for t, i, *_ in op_b.log if i == 1], settled=True
    )
    late = [e[0] for e in c1 if e[2] >= 2 * RUNS["c"][1]]
    t_c1_late = pick_spectrum_event(op_c, 1, late, settled=True)
    panels = [
        (run_c, "c", 1, t_cross),
        (run_c, "c", 1, t_later),
        (run_c, "c", 0, t_c0),
        (run_b, "b", 1, t_b1),
        (run_c, "c", 1, t_c1_late),
    ]
    for run, name, layer, t in panels:
        n_cap = int(run["op"].spec[(t, layer)]["capped"].sum())
        print(f"06 panel run {name} L{layer} t={t}: {n_cap} capped ranks")
        assert n_cap >= 8

    recs = [dump_record(runs[r], t, i) for r, t, i in DUMPS]
    tau = check_dumps(recs)
    PLOT["e07_tau"] = np.array(tau)
    print(f"07 tau bound {tau[0]:.6g}, next cut {tau[1]:.6g}")

    whiteboard(a.out / "01_whiteboard.png")
    raster(a.out / "02_events_run_a.png", run_a, "a")
    raster(a.out / "03_events_run_b.png", run_b, "b")
    ci_impulse(a.out / "04_ci_running_stats.png")
    ci_utility(a.out / "05_ci_score.png")
    spectrum(a.out / "06_spectrum.png", panels)
    debug_dumps(a.out / "07_debug_dumps.png", recs, [RUNS[r][0] for r, _, _ in DUMPS])
    bias_table(a.out / "08_bias_dump.png", run_a, t08, 0)
    curves(a.out / "09_run_a_curves.png", run_a, base)
    budget_audit(a.out / "10_budget_audit.png", runs)
    if a.plotdata:
        a.plotdata.parent.mkdir(parents=True, exist_ok=True)
        PLOT["fixture"] = np.array([FIXTURE_NET_SEED, FIXTURE_DATA_SEED, FIXTURE_CALLS])
        np.savez_compressed(a.plotdata, **PLOT)


if __name__ == "__main__":
    main()
