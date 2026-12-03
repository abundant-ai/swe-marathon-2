"""Write the scale's end points for one GPU type from runs of the unchanged service and of the reference service.

Usage: python3 -I scripts/make_anchors.py --gpu H100 --low m1.json m2.json --top r1.json r2.json \
           --caps-t SEC --caps-s BYTES --out anchors_H100.json [--top-floor 0.90]

Each input is a metrics.json written by tests/grade.py while no anchors were installed; the raw metrics of its
"final" copy are used. For every metric of each half (per family of question: the share right and the priced
share; then the page, box and table scores):

- low   = the mean over the unchanged-service runs;
- top   = the larger of the mean over the reference-service runs and --top-floor, so the scale is tied to the
          expected answers rather than to a reference that falls short of them: a reference that reads a metric
          below the floor scores below 1 on it, which shows up in its own runs;
- delta = max(0.01, 3 x the larger of the two sample standard deviations).

A metric whose span top - low - 2 delta is below the scorer's minimum is dropped from its half, and its weight is
spread over the rest; the dropped metrics are printed. The output goes in the private source's anchors/ folder
and is staged into tests/private/anchors/.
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


def raws(paths):
    out = []
    for p in paths:
        with open(p) as fh:
            m = json.load(fh)
        if not m.get("anchor_measurement"):
            raise SystemExit(
                f"{p} was graded with anchors installed; use runs made without them"
            )
        out.append(m["final"]["next"]["raw"])
    return out


def build(lows, tops, gpu, caps_t, caps_s, floor):
    anchors = {
        "gpu": gpu,
        "caps": {"t_sec": caps_t, "s_bytes_per_page": caps_s},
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
                "oracle": max(measured, floor),
                "oracle_measured": measured,
                "delta": max(0.01, 3 * sd),
            }
            anchors["halves"][h][k] = rec
            if measured < floor:
                below_floor.setdefault(h, []).append([k, round(measured, 4)])
            span = rec["oracle"] - rec["low"] - 2 * rec["delta"]
            if span < score.MIN_SPAN:
                dropped.setdefault(h, []).append([k, round(span, 4)])
    anchors["dropped"] = dropped
    anchors["reference_below_floor"] = below_floor
    return anchors


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--gpu", required=True, choices=["H100", "H200"])
    ap.add_argument("--low", nargs="+", required=True)
    ap.add_argument("--top", nargs="+", required=True)
    ap.add_argument("--caps-t", type=float, required=True)
    ap.add_argument("--caps-s", type=float, required=True)
    ap.add_argument("--top-floor", type=float, default=0.90)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    anchors = build(raws(a.low), raws(a.top), a.gpu, a.caps_t, a.caps_s, a.top_floor)
    with open(a.out, "w") as fh:
        json.dump(anchors, fh, indent=1, sort_keys=True)
    print(
        json.dumps(
            {
                "dropped": anchors["dropped"],
                "reference_below_floor": anchors["reference_below_floor"],
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
