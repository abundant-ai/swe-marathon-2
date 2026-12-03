"""Hand-built fixtures for tests/verifier/score.py. The fixtures are written from the scoring rules, not from any
validator's output. Run: python checks/scorer_fixtures.py"""

import copy
import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests")
)

from verifier import score

A = "urn:c2pa:11111111-1111-4111-8111-111111111111"
B = "urn:c2pa:22222222-2222-4222-8222-222222222222"
SIG_A = f"self#jumbf=/c2pa/{A}/c2pa.signature"
ACT_A = f"self#jumbf=/c2pa/{A}/c2pa.assertions/c2pa.actions.v2"
ING_A = f"self#jumbf=/c2pa/{A}/c2pa.assertions/c2pa.ingredient.v3"
SIG_B = f"self#jumbf=/c2pa/{B}/c2pa.signature"


def manifest(label, success, info, failure, deltas=None, extra=None):
    m = {
        "label": label,
        "isUpdateManifest": False,
        "isCompressedManifest": False,
        "assertions": {"x": {}},
        "claim.v2": {"instanceID": "i"},
        "signature": {},
        "validationResults": {
            "success": [{"code": c, "url": u} for c, u in success],
            "informational": [{"code": c, "url": u} for c, u in info],
            "failure": [{"code": c, "url": u} for c, u in failure],
            "specVersion": "2.5.0",
            "validationTime": "t",
        },
    }
    if deltas:
        m["ingredientDeltas"] = deltas
    if extra:
        m.update(extra)
    return m


GOLD = {
    "crjson": {
        "manifests": [
            manifest(
                A,
                [
                    ("claimSignature.validated", SIG_A),
                    ("assertion.hashedURI.match", ACT_A),
                ],
                [("timeOfSigning.insideValidity", SIG_A)],
                [("assertion.action.malformed", ACT_A)],
                deltas=[
                    {
                        "ingredientAssertionURI": ING_A,
                        "validationDeltas": {
                            "success": [
                                {"code": "assertion.dataHash.match", "url": "u"}
                            ],
                            "informational": [],
                            "failure": [
                                {"code": "signingCredential.untrusted", "url": SIG_B}
                            ],
                        },
                    }
                ],
            ),
            manifest(
                B,
                [("claimSignature.validated", SIG_B)],
                [],
                [("signingCredential.untrusted", SIG_B)],
            ),
        ]
    },
    "states": {A: "Rejected", B: "Valid"},
    "asset": {"activeManifest": A, "verdict": "Invalid"},
}


def near(a, b):
    return abs(a - b) < 1e-9


def check(name, got, want):
    ok = near(got, want)
    print(f"{'ok ' if ok else 'BAD'} {name}: {got:.6f} (want {want:.6f})")
    return ok


def formula(exact, j_d, j_r, st, av):
    w = score
    partial = j_d * (
        (1 - w.W_ROUTINE - w.W_STATES - w.W_VERDICT)
        + w.W_ROUTINE * j_r
        + w.W_STATES * st
        + w.W_VERDICT * av
    )
    return w.W_EXACT * exact + (1 - w.W_EXACT) * partial


def main():
    # Gold pools: defect entries = A failure, A delta failure, B failure (3); routine entries = A's two success
    # entries, A's timeOfSigning.insideValidity, A's dataHash.match delta, B's success entry (5).
    results = []
    s, c, d = score.score_case(copy.deepcopy(GOLD), GOLD)
    results.append(check("identical report", s, 1.0))
    results.append(check("identical report is exact", d["exact"], 1.0))
    results.append(check("identical crjson share", c, 1.0))
    s, c, _ = score.score_case(None, GOLD)
    results.append(check("no report", s, 0.0))
    results.append(check("no report crjson", c, 0.0))
    a = copy.deepcopy(GOLD)
    a["crjson"]["manifests"][0]["validationResults"]["failure"] = []
    s, _, _ = score.score_case(a, GOLD)
    results.append(check("missing failure entry", s, formula(0, 2 / 3, 1, 1, 1)))
    a = copy.deepcopy(GOLD)
    a["crjson"]["manifests"][1]["validationResults"]["failure"].append(
        {"code": "claimSignature.mismatch", "url": SIG_B}
    )
    a["crjson"]["manifests"][1]["validationResults"]["failure"].append(
        {"code": "com.example.note", "url": SIG_B}
    )
    s, _, _ = score.score_case(a, GOLD)
    results.append(
        check("extra known code, unknown code ignored", s, formula(0, 3 / 4, 1, 1, 1))
    )
    a = copy.deepcopy(GOLD)
    a["crjson"]["manifests"][0]["validationResults"]["failure"][0]["url"] = SIG_A
    s, _, _ = score.score_case(a, GOLD)
    results.append(check("wrong url", s, formula(0, 2 / 4, 1, 1, 1)))
    a = copy.deepcopy(GOLD)
    a["crjson"]["manifests"][0]["ingredientDeltas"][0]["ingredientAssertionURI"] = ACT_A
    s, _, _ = score.score_case(a, GOLD)
    results.append(
        check("delta under wrong ingredient", s, formula(0, 2 / 4, 4 / 6, 1, 1))
    )
    a = copy.deepcopy(GOLD)
    a["crjson"]["manifests"][0]["validationResults"]["informational"] = []
    s, _, _ = score.score_case(a, GOLD)
    results.append(check("routine entry missing", s, formula(0, 1, 4 / 5, 1, 1)))
    a = copy.deepcopy(GOLD)
    a["crjson"]["manifests"][0]["ingredientDeltas"][0]["validationDeltas"][
        "success"
    ].append({"code": "assertion.hashedURI.match", "url": ACT_A})
    s, _, _ = score.score_case(a, GOLD)
    results.append(
        check("extra success delta is routine", s, formula(0, 1, 5 / 6, 1, 1))
    )
    a = copy.deepcopy(GOLD)
    a["states"] = {A: "Rejected", B: "Trusted"}
    a["asset"]["verdict"] = "Valid"
    s, _, _ = score.score_case(a, GOLD)
    results.append(check("one state and verdict wrong", s, formula(0, 1, 1, 0.5, 0)))
    a = copy.deepcopy(GOLD)
    vr = a["crjson"]["manifests"][0]["validationResults"]
    vr["success"] = list(reversed(vr["success"])) + vr["success"]
    s, _, _ = score.score_case(a, GOLD)
    results.append(check("duplicates and order", s, 1.0))
    g2 = copy.deepcopy(GOLD)
    for m in g2["crjson"]["manifests"]:
        m["validationResults"]["failure"] = []
        m["validationResults"]["informational"] = []
        m.pop("ingredientDeltas", None)
    g2["states"] = {A: "Trusted", B: "Trusted"}
    a = copy.deepcopy(g2)
    s, _, _ = score.score_case(a, g2)
    results.append(check("empty defect set, exact", s, 1.0))
    a["crjson"]["manifests"][0]["validationResults"]["informational"] = [
        {"code": "timeStamp.untrusted", "url": SIG_A}
    ]
    s, _, _ = score.score_case(a, g2)
    results.append(check("empty defect set, one extra defect entry", s, 0.0))
    a = copy.deepcopy(g2)
    for m in a["crjson"]["manifests"]:
        m["validationResults"]["success"] = []
    s, _, _ = score.score_case(a, g2)
    results.append(check("empty defect set, no success entries", s, 0.0))
    a = copy.deepcopy(GOLD)
    a["crjson"]["manifests"][1]["assertions"] = {"y": {}}
    _, c, _ = score.score_case(a, GOLD)
    results.append(check("crjson mismatch on the eligible manifest", c, 0.0))
    a = copy.deepcopy(GOLD)
    a["crjson"]["manifests"][1]["extra"] = 1
    _, c, _ = score.score_case(a, GOLD)
    results.append(check("crjson extra member", c, 0.0))
    a = copy.deepcopy(GOLD)
    a["crjson"]["manifests"][0]["assertions"] = {"y": {}}
    _, c, _ = score.score_case(a, GOLD)
    results.append(
        check("crjson mismatch on a rejected manifest is not counted", c, 1.0)
    )
    g3 = copy.deepcopy(GOLD)
    g3["crjson"]["manifests"][1]["assertions"] = {"x": {"n": 2, "flag": True}}
    a = copy.deepcopy(g3)
    a["crjson"]["manifests"][1]["assertions"] = {"x": {"n": 2.0, "flag": True}}
    _, c, _ = score.score_case(a, g3)
    results.append(check("integral float equals integer", c, 1.0))
    a["crjson"]["manifests"][1]["assertions"] = {"x": {"n": 2, "flag": 1}}
    _, c, _ = score.score_case(a, g3)
    results.append(check("true is not 1", c, 0.0))
    fams = {"a": "F1", "b": "F1", "c": "F2", "d": "F3", "e": "F4"}
    per = {"a": (1.0, 1.0), "c": (0.5, None), "d": (1.0, 0.0), "e": (0.0, None)}
    total, _, _ = score.reward(per, fams)
    w = score.FAMILY_WEIGHTS
    want = (
        score.CRJSON_WEIGHT * 0.5
        + w["F1"] * 0.5
        + w["F2"] * 0.5
        + w["F3"] * 1.0
        + w["F4"] * 0.0
    )
    results.append(check("reward with a missing case", total, want))
    results.append(
        check("weights sum to one", score.CRJSON_WEIGHT + sum(w.values()), 1.0)
    )
    print("all fixtures pass" if all(results) else "FIXTURE FAILURES")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
