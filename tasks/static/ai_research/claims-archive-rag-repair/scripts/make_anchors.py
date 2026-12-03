"""Write the scale's end points for one GPU type from runs of the unchanged service and of the reference service.

Usage: python3 -I scripts/make_anchors.py --gpu H100 --low d1.json d2.json --top r1.json r2.json \
           --out anchors_H100.json [--top-floor 0.90] [--caps-factor 1.8]

Each input is a detail.json written by tests/grade.py while no anchors were installed; the raw metrics and timing
of its "final" copy are used. For every metric of each half (per family of question: the share right and the
priced share; then the page, box and table scores):

- low   = the mean over the unchanged-service runs;
- top   = the mean over the reference-service runs, which must be at least --top-floor on every metric, so the
          scale is tied to the expected answers; the tool refuses to write anchors otherwise and lists the
          metrics below the floor;
- delta = max(0.03, 3 x the larger of the two sample standard deviations).

A metric whose span top - low - 2 delta is below the scorer's minimum is dropped from its half, and its weight is
spread over the rest; the dropped metrics are printed.

The time and index-size limits are --caps-factor times the reference runs' largest total time and largest index
bytes per page, rounded up to a whole minute and a whole KiB, unless --caps-t and --caps-s are given. The brief
states the limits, so the tool prints the two phrases the brief must carry.

The output goes in the private source's anchors/ folder and is staged into tests/private/anchors/.
"""

import argparse
import json
import math
import os
import statistics
import sys

sys.path.insert(
    0,
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests"),
)
import score

DELTA_FLOOR = 0.03


def runs(paths):
    out = []
    for p in paths:
        with open(p) as fh:
            d = json.load(fh)
        if not d.get("anchor_measurement"):
            raise SystemExit(
                f"{p} was counted with anchors installed; use runs made without them"
            )
        final = d.get("final") or {}
        if "next" not in final:
            raise SystemExit(f"{p} has no counted final copy ({final.get('zero')!r})")
        out.append({"raw": final["next"]["raw"], "timing": final["next"]["timing"]})
    return out


def measured_caps(tops, factor):
    t = max(sum(r["timing"]["seconds"].values()) for r in tops)
    s = max(r["timing"]["index_bytes"] / max(1, r["timing"]["pages"]) for r in tops)
    return 60 * math.ceil(factor * t / 60), 1024 * math.ceil(factor * s / 1024)


def n_items(raw_half, k):
    """How many items a metric of one half is computed over (0 means the metric carries no signal)."""
    if k.startswith("A:"):
        return raw_half["slices"][k.split(":")[1]]["n"]
    counts = raw_half.get("counts") or {}
    return counts.get("checks", 0) if k == "T" else counts.get("queries", 0)


def build(lows, tops, gpu, caps_t, caps_s, floor):
    """lows and tops are lists of raw metrics (one dict per run, keyed by half)."""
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
                "oracle": measured,
                "delta": max(DELTA_FLOOR, 3 * sd),
            }
            anchors["halves"][h][k] = rec
            span = rec["oracle"] - rec["low"] - 2 * rec["delta"]
            if span < score.MIN_SPAN:
                dropped.setdefault(h, []).append([k, round(span, 4)])
            if measured < floor and n_items(tops[0][h], k) > 0:
                below_floor.setdefault(h, []).append([k, round(measured, 4)])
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
    ap.add_argument("--caps-t", type=float)
    ap.add_argument("--caps-s", type=float)
    ap.add_argument("--caps-factor", type=float, default=1.8)
    ap.add_argument("--top-floor", type=float, default=0.90)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    lows, tops = runs(a.low), runs(a.top)
    caps_t, caps_s = measured_caps(tops, a.caps_factor)
    caps_t = a.caps_t or caps_t
    caps_s = a.caps_s or caps_s
    anchors = build(
        [r["raw"] for r in lows],
        [r["raw"] for r in tops],
        a.gpu,
        caps_t,
        caps_s,
        a.top_floor,
    )
    print(
        json.dumps(
            {
                "dropped": anchors["dropped"],
                "reference_below_floor": anchors["reference_below_floor"],
                "brief": [
                    f"at most {int(caps_t // 60)} minutes",
                    f"at most {int(caps_s // 1024)} KiB per page",
                ],
            },
            indent=1,
        )
    )
    if anchors["reference_below_floor"]:
        print(
            "refused: the reference reads below the floor on the metrics listed; fix the reference first",
            file=sys.stderr,
        )
        return 2
    with open(a.out, "w") as fh:
        json.dump(anchors, fh, indent=1, sort_keys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
