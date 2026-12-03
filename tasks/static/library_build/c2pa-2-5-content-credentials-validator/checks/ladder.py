"""A ladder of partial validators, simulated from the expected reports, to see what the reward gives for each level
of coverage.

Each rung implements only some rule families: every entry (and delta) whose code belongs to a family the rung lacks is
dropped, and the states and the verdict are recomputed from what is left with the rules of docs/OUTPUT.md. A real
validator at that level also errs inside the families it has, so each rung is an upper bound for its level.

Run: python3 checks/ladder.py   (needs the staged private cases in tests/private)
"""

import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TASK = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(TASK, "tests"))

from verifier import score  # noqa: E402

FAMILIES = {
    "signature": (
        "claimSignature.validated",
        "claimSignature.mismatch",
        "claimSignature.missing",
        "algorithm.",
    ),
    "trust": (
        "signingCredential.trusted",
        "signingCredential.untrusted",
        "signingCredential.invalid",
    ),
    "validity": ("claimSignature.insideValidity", "claimSignature.outsideValidity"),
    "timestamp": ("timeStamp.",),
    "iat": ("timeOfSigning.",),
    "ocsp": ("signingCredential.ocsp.",),
    "binding": (
        "assertion.dataHash.",
        "claim.hardBindings.missing",
        "assertion.multipleHardBindings",
    ),
    "hashes": (
        "assertion.hashedURI.",
        "assertion.missing",
        "assertion.undeclared",
        "assertion.outsideManifest",
        "hashedURI.",
    ),
    "claim": (
        "claim.malformed",
        "claim.cbor.invalid",
        "claim.multiple",
        "claim.missing",
    ),
    "decode": ("assertion.cbor.invalid", "assertion.json.invalid"),
    "actions": ("assertion.action.", "claim.actions.missing"),
    "metadata": ("assertion.metadata.",),
    "redaction": (
        "assertion.redacted",
        "assertion.notRedacted",
        "assertion.selfRedacted",
    ),
    "ingredients": ("ingredient.", "assertion.ingredient.", "manifest.multipleParents"),
    "update": ("manifest.update.",),
}
ALL = set(FAMILIES)
RUNGS = [
    ("signature and binding only", {"signature", "binding", "hashes"}),
    (
        "mainstream (signature, trust, validity, time stamps, OCSP, binding, hashes, ingredient recursion)",
        {
            "signature",
            "trust",
            "validity",
            "timestamp",
            "iat",
            "ocsp",
            "binding",
            "hashes",
            "ingredients",
        },
    ),
    (
        "mainstream + deltas",
        {
            "signature",
            "trust",
            "validity",
            "timestamp",
            "iat",
            "ocsp",
            "binding",
            "hashes",
            "ingredients",
            "deltas",
        },
    ),
    (
        "all but actions, redaction, metadata",
        ALL - {"actions", "redaction", "metadata"} | {"deltas"},
    ),
    ("all but actions", ALL - {"actions"} | {"deltas"}),
    ("all but deltas", ALL),
    ("all but update rules", ALL - {"update"} | {"deltas"}),
    ("everything", ALL | {"deltas"}),
]
NON_REJECTING = {
    "claimSignature.mismatch",
    "claimSignature.outsideValidity",
    "signingCredential.invalid",
    "signingCredential.untrusted",
    "signingCredential.ocsp.revoked",
}


def family_of(code):
    for fam, prefixes in FAMILIES.items():
        if any(code == p or (p.endswith(".") and code.startswith(p)) for p in prefixes):
            return fam
    return "other"


def state_of(vr):
    fails = {e["code"] for e in vr["failure"]}
    succ = {e["code"] for e in vr["success"]}
    if fails - NON_REJECTING:
        return "Rejected"
    if (
        "claimSignature.validated" not in succ
        or "claimSignature.insideValidity" not in succ
        or fails & (NON_REJECTING - {"signingCredential.untrusted"})
    ):
        return "WellFormed"
    return "Trusted" if "signingCredential.trusted" in succ else "Valid"


def degrade(gold, keep):
    r = copy.deepcopy(gold)
    states = {}
    for m in r["crjson"]["manifests"]:
        vr = m["validationResults"]
        for cat in ("success", "informational", "failure"):
            vr[cat] = [e for e in vr[cat] if family_of(e["code"]) in keep]
        if "deltas" not in keep:
            m.pop("ingredientDeltas", None)
        else:
            for d in m.get("ingredientDeltas", []):
                for cat in ("success", "informational", "failure"):
                    d["validationDeltas"][cat] = [
                        e
                        for e in d["validationDeltas"][cat]
                        if family_of(e["code"]) in keep
                    ]
        if m["label"] in gold["states"]:
            states[m["label"]] = state_of(vr)
    r["states"] = states
    act = r["asset"]["activeManifest"]
    if act is not None and r["asset"]["verdict"] != "NoCredentials":
        am = next(m for m in r["crjson"]["manifests"] if m["label"] == act)
        ok = any(
            e["code"] == "assertion.dataHash.match"
            for e in am["validationResults"]["success"]
        )
        st = states.get(act)
        r["asset"]["verdict"] = st if st in ("Trusted", "Valid") and ok else "Invalid"
    return r


def main():
    priv = os.path.join(TASK, "tests", "private")
    with open(os.path.join(priv, "index.json")) as f:
        cases = json.load(f)
    families = {c["id"]: c["family"] for c in cases}
    golds = {}
    for c in cases:
        with open(os.path.join(priv, "cases", c["id"], "gold.json")) as f:
            golds[c["id"]] = json.load(f)
    for name, keep in RUNGS:
        per = {}
        for cid, g in golds.items():
            s, ca, _ = score.score_case(degrade(g, keep), g)
            per[cid] = (s, ca)
        total, fam, cm = score.reward(per, families)
        fams = " ".join(f"{k} {v:.3f}" for k, v in sorted(fam.items()))
        print(f"{total:.3f}  [{fams} crjson {cm:.3f}]  {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
