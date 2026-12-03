"""Hand-built fixtures for tests/verifier/score.py. The fixtures are written from the scoring rules, not from any
validator's output. Run: python checks/scorer_fixtures.py"""

import copy
import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests")
)

from verifier import score  # noqa: E402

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


def main():
    results = []
    s, c, _ = score.score_case(copy.deepcopy(GOLD), GOLD)
    results.append(check("identical report", s, 1.0))
    results.append(check("identical crjson share", c, 1.0))
    s, c, _ = score.score_case(None, GOLD)
    results.append(check("no report", s, 0.0))
    results.append(check("no report crjson", c, 0.0))
    # one gold failure missing: the fi pool has 4 gold entries (A info, A failure, A delta failure, B failure)
    a = copy.deepcopy(GOLD)
    a["crjson"]["manifests"][0]["validationResults"]["failure"] = []
    s, _, _ = score.score_case(a, GOLD)
    j_fi = 3 / 4
    results.append(check("missing failure entry", s, j_fi * 1.0))
    # an extra entry with a known code and a wrong url counts against; an unknown code does not
    a = copy.deepcopy(GOLD)
    a["crjson"]["manifests"][1]["validationResults"]["failure"].append(
        {"code": "claimSignature.mismatch", "url": SIG_B}
    )
    a["crjson"]["manifests"][1]["validationResults"]["failure"].append(
        {"code": "com.example.note", "url": SIG_B}
    )
    s, _, _ = score.score_case(a, GOLD)
    results.append(check("extra known code", s, 4 / 5))
    # wrong url on the failure: one miss plus one extra
    a = copy.deepcopy(GOLD)
    a["crjson"]["manifests"][0]["validationResults"]["failure"][0]["url"] = SIG_A
    s, _, _ = score.score_case(a, GOLD)
    results.append(check("wrong url", s, 3 / 5))
    # delta keyed by the wrong ingredient URI
    a = copy.deepcopy(GOLD)
    a["crjson"]["manifests"][0]["ingredientDeltas"][0]["ingredientAssertionURI"] = ACT_A
    s, _, _ = score.score_case(a, GOLD)
    j_fi = 3 / 5
    j_s = 3 / 5
    results.append(
        check(
            "delta under wrong ingredient", s, j_fi * (0.65 + 0.15 * j_s + 0.10 + 0.10)
        )
    )
    # states and verdict
    a = copy.deepcopy(GOLD)
    a["states"] = {A: "Rejected", B: "Trusted"}
    a["asset"]["verdict"] = "Valid"
    s, _, _ = score.score_case(a, GOLD)
    results.append(check("one state and verdict wrong", s, 0.65 + 0.15 + 0.10 * 0.5))
    # duplicates count once, order free
    a = copy.deepcopy(GOLD)
    vr = a["crjson"]["manifests"][0]["validationResults"]
    vr["success"] = list(reversed(vr["success"])) + vr["success"]
    s, _, _ = score.score_case(a, GOLD)
    results.append(check("duplicates and order", s, 1.0))
    # empty gold failure set: only a report with no failure/info entries and good success entries earns it
    g2 = copy.deepcopy(GOLD)
    for m in g2["crjson"]["manifests"]:
        m["validationResults"]["failure"] = []
        m["validationResults"]["informational"] = []
        m.pop("ingredientDeltas", None)
    g2["states"] = {A: "Trusted", B: "Trusted"}
    a = copy.deepcopy(g2)
    s, _, _ = score.score_case(a, g2)
    results.append(check("empty set, exact", s, 1.0))
    a["crjson"]["manifests"][0]["validationResults"]["informational"] = [
        {"code": "signingCredential.ocsp.skipped", "url": SIG_A}
    ]
    s, _, _ = score.score_case(a, g2)
    results.append(check("empty set, one extra", s, 0.0))
    a = copy.deepcopy(g2)
    for m in a["crjson"]["manifests"]:
        m["validationResults"]["success"] = []
    s, _, _ = score.score_case(a, g2)
    results.append(check("empty set, no success entries", s, 0.0))
    # crjson share: B is not Rejected, so it is the only eligible manifest
    a = copy.deepcopy(GOLD)
    a["crjson"]["manifests"][1]["assertions"] = {"y": {}}
    _, c, _ = score.score_case(a, GOLD)
    results.append(check("crjson mismatch on the eligible manifest", c, 0.0))
    a = copy.deepcopy(GOLD)
    a["crjson"]["manifests"][0]["assertions"] = {"y": {}}
    _, c, _ = score.score_case(a, GOLD)
    results.append(
        check("crjson mismatch on a rejected manifest is not counted", c, 1.0)
    )
    # reward: fixed denominators; a missing case counts zero
    fams = {"a": "F1", "b": "F1", "c": "F2", "d": "F3", "e": "F4"}
    per = {"a": (1.0, 1.0), "c": (0.5, None), "d": (1.0, 0.0), "e": (0.0, None)}
    total, fam, cm = score.reward(per, fams)
    want = 0.05 * 0.5 + 0.15 * 0.5 + 0.25 * 0.5 + 0.25 * 1.0 + 0.30 * 0.0
    results.append(check("reward with a missing case", total, want))
    print("all fixtures pass" if all(results) else "FIXTURE FAILURES")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
