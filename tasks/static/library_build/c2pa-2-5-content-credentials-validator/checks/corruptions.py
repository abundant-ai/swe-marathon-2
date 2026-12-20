"""Report-padding corruptions applied to every staged private case's expected report, scored with the task's scorer:
a state for a label that is not in the store, a fabricated manifest object appended, the manifests that were not
validated dropped, the manifest list reversed (store order), and the objects of Rejected and unvalidated manifests
blanked. None may keep s_a = 1 and C_a = 1. Run: python3 checks/corruptions.py"""

import copy
import json
import os
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))

from verifier import score

FAKE = "urn:c2pa:ffffffff-ffff-4fff-8fff-ffffffffffff"


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def extra_state(g):
    a = copy.deepcopy(g)
    a["states"][FAKE] = "Trusted"
    return a


def fabricated_manifest(g):
    a = copy.deepcopy(g)
    a["crjson"]["manifests"].append({"label": FAKE})
    return a


def drop_unvalidated(g):
    a = copy.deepcopy(g)
    a["crjson"]["manifests"] = [
        m for m in a["crjson"]["manifests"] if m["label"] in g["states"]
    ]
    return a


def reverse(g):
    a = copy.deepcopy(g)
    a["crjson"]["manifests"].reverse()
    return a


def blank_rejected_unvalidated(g):
    a = copy.deepcopy(g)
    for m in a["crjson"]["manifests"]:
        if g["states"].get(m["label"]) in (None, "Rejected"):
            m["assertions"] = {}
            m["claim.v2"] = {}
            m["signature"] = {}
            m["isUpdateManifest"] = True
    return a


CORRUPTIONS = (
    extra_state,
    fabricated_manifest,
    drop_unvalidated,
    reverse,
    blank_rejected_unvalidated,
)


def main():
    priv = os.path.join(TASK, "tests", "private")
    index = load(os.path.join(priv, "index.json"))
    golds = [load(os.path.join(priv, "cases", c["id"], "gold.json")) for c in index]
    bad = 0
    for fn in CORRUPTIONS:
        changed = full = 0
        for g in golds:
            a = fn(g)
            if json.dumps(a, sort_keys=True) == json.dumps(g, sort_keys=True):
                continue
            changed += 1
            s, c, _ = score.score_case(a, g)
            full += s == 1.0 and c == 1.0
        bad += full > 0
        print(
            f"{'ok ' if not full else 'BAD'} {fn.__name__}: {changed} cases changed, {full} keep s_a = 1 and C_a = 1"
        )
    per = {
        c["id"]: score.score_case(copy.deepcopy(g), g)[:2] for c, g in zip(index, golds)
    }
    total = score.reward(per, {c["id"]: c["family"] for c in index})[0]
    print(
        f"{'ok ' if total == 1.0 else 'BAD'} expected reports against themselves: {total}"
    )
    return 1 if bad or total != 1.0 else 0


if __name__ == "__main__":
    sys.exit(main())
