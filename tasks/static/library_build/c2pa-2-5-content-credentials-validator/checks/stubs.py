"""Reward of shortcut validators against the staged private cases (tests/private). Each stub is modelled as the
report it would print; none of them validates anything.

- optimistic: parses everything perfectly and reports every success code the expected report has, no failures,
  every manifest Trusted and the asset Trusted (an upper bound for "always valid");
- every-code: for each manifest, every Appendix D failure and informational code, on the signature box;
- echo-stored: reports each ingredient's stored validation results as its own and nothing else;
- nearest-example: prints one example's expected report for every asset;
- empty: an empty but well-formed report.

Run: python checks/stubs.py
"""

import copy
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TASK = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(TASK, "tests"))

from verifier import score  # noqa: E402

LIMIT = 0.05


def optimistic(gold):
    r = copy.deepcopy(gold)
    for m in r["crjson"]["manifests"]:
        m["validationResults"]["failure"] = []
        m["validationResults"]["informational"] = []
        m.pop("ingredientDeltas", None)
    r["states"] = {k: "Trusted" for k in gold["states"]}
    if r["asset"]["activeManifest"]:
        r["asset"]["verdict"] = "Trusted"
    return r


def every_code(gold):
    r = copy.deepcopy(gold)
    mans = []
    for m in r["crjson"]["manifests"]:
        sig = f"self#jumbf=/c2pa/{m['label']}/c2pa.signature"
        mans.append(
            {
                "label": m["label"],
                "validationResults": {
                    "failure": [{"code": c, "url": sig} for c in sorted(score.CODES)],
                    "informational": [
                        {"code": c, "url": sig} for c in sorted(score.CODES)
                    ],
                    "success": [],
                },
            }
        )
    r["crjson"]["manifests"] = mans
    r["states"] = {k: "Rejected" for k in gold["states"]}
    r["asset"]["verdict"] = (
        "Invalid" if r["asset"]["activeManifest"] else "NoCredentials"
    )
    return r


def echo_stored(gold):
    r = {"crjson": {"manifests": []}, "states": {}, "asset": dict(gold["asset"])}
    for m in gold["crjson"]["manifests"]:
        r["crjson"]["manifests"].append(
            {
                "label": m["label"],
                "validationResults": {
                    "success": [],
                    "informational": [],
                    "failure": [],
                },
            }
        )
    return r


def empty(gold):
    return {
        "crjson": {"manifests": []},
        "states": {},
        "asset": {"activeManifest": None, "verdict": "NoCredentials"},
    }


def main():
    priv = os.path.join(TASK, "tests", "private")
    with open(os.path.join(priv, "index.json")) as f:
        cases = json.load(f)
    fams = {c["id"]: c["family"] for c in cases}
    golds = {}
    for c in cases:
        with open(os.path.join(priv, "cases", c["id"], "gold.json")) as f:
            golds[c["id"]] = json.load(f)
    examples = sorted(
        glob.glob(os.path.join(TASK, "environment", "examples", "*", "expected.json"))
    )
    ex = json.load(open(examples[0])) if examples else empty(None)
    stubs = {
        "optimistic": optimistic,
        "every-code": every_code,
        "echo-stored": echo_stored,
        "empty": empty,
        "nearest-example": lambda g: ex,
        "reference": lambda g: g,
    }
    worst = 0.0
    for name, fn in stubs.items():
        per = {cid: score.score_case(fn(g), g)[:2] for cid, g in golds.items()}
        total, fam, cm = score.reward(per, fams)
        print(
            f"{name:16s} reward {total:.4f}  "
            + " ".join(f"{k} {v:.3f}" for k, v in fam.items())
            + f"  crjson {cm:.3f}"
        )
        if name not in ("reference", "optimistic"):
            worst = max(worst, total)
    print("worst shortcut (excluding optimistic):", round(worst, 4), "limit", LIMIT)
    return 0 if worst <= LIMIT else 1


if __name__ == "__main__":
    sys.exit(main())
