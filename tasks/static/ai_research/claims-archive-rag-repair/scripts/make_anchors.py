"""Write the scale's end points for one GPU type from runs of the unchanged service and of the reference service.

Usage: python3 -I scripts/make_anchors.py --gpu H100 --low n1.json n2.json --top r1.json r2.json \
           --holdout h1.json [h2.json] --out anchors_H100.json [--reach g1.json ...] [--top-floor 0.90]

Each input is a detail.json written by tests/grade.py in a measurement build (no end points installed); the raw
metrics and timing of its "final" copy are used. --low and --top are runs on next quarter's draw; --holdout are
reference runs on a second draw from another seed, held out from the reference's development; --reach
are runs of a generic service (page geometry and Tesseract, no layout-specific code) on next quarter's draw.

For every metric of each half (per family of question: the share right and the priced share; then the page, box
and table scores):

- low   = the mean over the unchanged-service runs;
- top   = the mean over the reference-service runs, which must be at least --top-floor on every metric with items,
          so the scale is tied to the expected answers;
- the reference's mean on the held-out draw must be within --holdout-gap of top on every metric with items in both,
  so the reference reads next quarter's archive as well as any other draw of it;
- delta = max(0.03, 3 x the larger of the two sample standard deviations).

The tool refuses to write end points, and lists why, when the floor or the held-out gap fails, when a reference run
takes longer or keeps a larger index than the limits the brief states, or when the runs are not all on one draw.

A metric whose span on the scale (top - low - 2 delta; for a priced term top - max(0, low) - delta) is below the
scorer's minimum is dropped from its half, and its weight is
spread over the rest; the dropped metrics are printed. The time and index-size limits are the brief's (13 minutes,
96 KiB per page). With --reach, the generic service's reward on the new scale is printed (not written).

The output goes in the private source's anchors/ folder and is staged into tests/private/anchors/.
"""

import argparse
import json
import os
import statistics
import sys

sys.path.insert(
    0,
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests"),
)
import score

DELTA_FLOOR = 0.03
STATED_CAPS = {"t_sec": 13 * 60, "s_bytes_per_page": 96 * 1024}


def runs(paths):
    out = []
    for p in paths:
        with open(p) as fh:
            d = json.load(fh)
        if not d.get("anchor_measurement"):
            raise SystemExit(f"{p} was not counted in a measurement build")
        final = d.get("final") or {}
        if "next" not in final:
            raise SystemExit(f"{p} has no counted final copy ({final.get('zero')!r})")
        out.append(
            {
                "path": p,
                "raw": final["next"]["raw"],
                "timing": final["next"]["timing"],
                "digest": (d.get("draw") or {}).get("served_digest"),
            }
        )
    return out


def n_items(raw_half, k):
    """How many items a metric of one half is computed over (0 means the metric carries no signal)."""
    if k.startswith("A:"):
        return raw_half["slices"][k.split(":")[1]]["n"]
    counts = raw_half.get("counts") or {}
    return counts.get("checks", 0) if k == "T" else counts.get("queries", 0)


def means(rs, h):
    vals = [score.metric_values(r[h]) for r in rs]
    return {k: statistics.mean(v[k] for v in vals) for k in vals[0]}


def build(lows, tops, gpu, caps, floor):
    """lows and tops are lists of raw metrics (one dict per run, keyed by half)."""
    anchors = {
        "gpu": gpu,
        "caps": dict(caps),
        "halves": {},
        "runs": {"low": len(lows), "top": len(tops)},
        "top_floor": floor,
    }
    dropped, below_floor = {}, {}
    for h in lows[0]:
        lv = [score.metric_values(r[h]) for r in lows]
        tv = [score.metric_values(r[h]) for r in tops]
        anchors["halves"][h] = {}
        for k in lv[0]:
            l_vals, t_vals = [x[k] for x in lv], [x[k] for x in tv]
            sd = max(
                statistics.pstdev(l_vals) if len(l_vals) > 1 else 0.0,
                statistics.pstdev(t_vals) if len(t_vals) > 1 else 0.0,
            )
            measured = statistics.mean(t_vals)
            rec = {
                "low": statistics.mean(l_vals),
                "oracle": measured,
                "delta": max(DELTA_FLOOR, 3 * sd),
            }
            anchors["halves"][h][k] = rec
            if not score._live(k, rec):
                span = rec["oracle"] - rec["low"] - 2 * rec["delta"]
                dropped.setdefault(h, []).append([k, round(span, 4)])
            if measured < floor and n_items(tops[0][h], k) > 0:
                below_floor.setdefault(h, []).append([k, round(measured, 4)])
    anchors["dropped"] = dropped
    anchors["reference_below_floor"] = below_floor
    return anchors


def holdout_gaps(tops, holds, gap):
    """Metrics on which the reference's mean on the held-out draw differs from its mean on next quarter's by more
    than gap (metrics with items in both draws)."""
    out = {}
    for h in tops[0]:
        a, b = means(tops, h), means(holds, h)
        for k in a:
            both = n_items(tops[0][h], k) > 0 and n_items(holds[0][h], k) > 0
            if both and abs(a[k] - b[k]) > gap:
                out.setdefault(h, []).append([k, round(a[k], 4), round(b[k], 4)])
    return out


def over_limits(top_runs, caps):
    out = []
    for r in top_runs:
        t = sum(r["timing"]["seconds"].values())
        s = r["timing"]["index_bytes"] / max(1, r["timing"]["pages"])
        if t > caps["t_sec"] or s > caps["s_bytes_per_page"]:
            out.append([r["path"], round(t, 1), round(s)])
    return out


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--gpu", required=True, choices=["H100", "H200"])
    ap.add_argument("--low", nargs="+", required=True)
    ap.add_argument("--top", nargs="+", required=True)
    ap.add_argument("--holdout", nargs="+", required=True)
    ap.add_argument("--reach", nargs="*", default=[])
    ap.add_argument("--top-floor", type=float, default=0.90)
    ap.add_argument("--holdout-gap", type=float, default=0.05)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    lows, tops, holds = runs(a.low), runs(a.top), runs(a.holdout)
    reach = runs(a.reach) if a.reach else []
    refusals = {}
    digests = {r["digest"] for r in lows + tops + reach}
    if len(digests) != 1 or None in digests:
        refusals["draws"] = "low, top and reach runs must all be on one draw"
    elif {r["digest"] for r in holds} & digests:
        refusals["draws"] = "the held-out runs must be on another draw"
    anchors = build(
        [r["raw"] for r in lows],
        [r["raw"] for r in tops],
        a.gpu,
        STATED_CAPS,
        a.top_floor,
    )
    if anchors["reference_below_floor"]:
        refusals["reference_below_floor"] = anchors["reference_below_floor"]
    gaps = holdout_gaps(
        [r["raw"] for r in tops], [r["raw"] for r in holds], a.holdout_gap
    )
    if gaps:
        refusals["holdout_gap"] = gaps
    over = over_limits(tops, STATED_CAPS)
    if over:
        refusals["reference_over_limits"] = over
    report = {"dropped": anchors["dropped"], "refused": refusals}
    if reach and not refusals:
        report["reach_reward"] = [
            round(score.reward(r["raw"], anchors, r["timing"])[0], 4) for r in reach
        ]
    print(json.dumps(report, indent=1))
    if refusals:
        print("refused: see 'refused'; fix the reference first", file=sys.stderr)
        return 2
    del anchors["reference_below_floor"]
    with open(a.out, "w") as fh:
        json.dump(anchors, fh, indent=1, sort_keys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
