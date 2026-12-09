"""A ladder of partial validators, simulated from the expected reports, to see what the reward gives for each level
of coverage.

Each rung implements only some rule families: every entry (and delta) whose code belongs to a family the rung lacks is
dropped, and the states and the verdict are recomputed from what is left with the rules of docs/OUTPUT.md. A real
validator at that level also errs inside the families it has, so each rung is an upper bound for its level.

Run: python3 checks/ladder.py   (needs the staged private cases in tests/private)
"""

import collections
import copy
import hashlib
import itertools
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TASK = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(TASK, "tests"))

from verifier import score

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


def recompute(r, gold):
    """States and verdict of a degraded report, from what is left (OUTPUT.md sections 5 and 6)."""
    states = {}
    for m in r["crjson"]["manifests"]:
        if m["label"] in gold["states"] and m.get("validated", True):
            states[m["label"]] = state_of(m["validationResults"])
        m.pop("validated", None)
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


def active_only(gold, keep=None, wrong_url_share=0.0, salt=0):
    """Only the active manifest is validated (no ingredient recursion, so no ingredient manifest results and no
    deltas); optionally only the families in `keep`, with a share of the urls wrong."""
    r = copy.deepcopy(gold)
    act = r["asset"]["activeManifest"]
    for m in r["crjson"]["manifests"]:
        m.pop("ingredientDeltas", None)
        vr = m["validationResults"]
        for cat in ("success", "informational", "failure"):
            if m["label"] != act:
                vr[cat] = []
                continue
            kept = [e for e in vr[cat] if keep is None or family_of(e["code"]) in keep]
            for e in kept:
                h = hashlib.sha256(
                    f"{salt}|{m['label']}|{cat}|{e['code']}|{e['url']}".encode()
                ).digest()
                if h[0] < 256 * wrong_url_share:
                    e["url"] = e["url"] + "/x"
            vr[cat] = kept
        m["validated"] = m["label"] == act
    return recompute(r, gold)


def slipped(gold, codes):
    """A validator that systematically never reports the codes in `codes` (entries and deltas)."""
    r = copy.deepcopy(gold)
    for m in r["crjson"]["manifests"]:
        vr = m["validationResults"]
        for cat in ("success", "informational", "failure"):
            vr[cat] = [e for e in vr[cat] if e["code"] not in codes]
        for d in m.get("ingredientDeltas", []):
            for cat in ("success", "informational", "failure"):
                d["validationDeltas"][cat] = [
                    e for e in d["validationDeltas"][cat] if e["code"] not in codes
                ]
        m["ingredientDeltas"] = [
            d
            for d in m.get("ingredientDeltas", [])
            if any(
                d["validationDeltas"][c]
                for c in ("success", "informational", "failure")
            )
        ]
        if not m["ingredientDeltas"]:
            m.pop("ingredientDeltas")
    return recompute(r, gold)


def defect_codes(gold):
    out = collections.Counter()
    for m in gold["crjson"]["manifests"]:
        for cat in ("informational", "failure"):
            for e in m["validationResults"][cat]:
                if e["code"] not in score.ROUTINE_INFORMATIONAL:
                    out[e["code"]] += 1
        for d in m.get("ingredientDeltas", []):
            for cat in ("informational", "failure"):
                for e in d["validationDeltas"][cat]:
                    if e["code"] not in score.ROUTINE_INFORMATIONAL:
                        out["delta:" + e["code"]] += 1
    return out


def run(golds, families, fn):
    per = {}
    for cid, g in golds.items():
        s, ca, _ = score.score_case(fn(g), g)
        per[cid] = (s, ca)
    return score.reward(per, families)


def show(total, fam, cm, name):
    fams = " ".join(f"{k} {v:.3f}" for k, v in sorted(fam.items()))
    print(f"{total:.3f}  [{fams} crjson {cm:.3f}]  {name}")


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
        show(*run(golds, families, lambda g, keep=keep: degrade(g, keep)), name)
    show(
        *run(golds, families, active_only),
        "active manifest only, no ingredient recursion",
    )
    show(
        *run(
            golds,
            families,
            lambda g: active_only(g, {"signature", "binding", "hashes"}, 0.2),
        ),
        "signature and binding on the active manifest, 20% of urls wrong",
    )
    freq = collections.Counter()
    for g in golds.values():
        freq.update(defect_codes(g))
    top = []
    for c, _ in freq.most_common():
        c = c.removeprefix("delta:")
        if c not in top:
            top.append(c)
        if len(top) == 15:
            break
    print("slip ladder over the 15 most frequent defect codes:", ", ".join(top))
    for k in (1, 2, 3):
        combos = list(itertools.combinations(top, k))
        if len(combos) > 60:
            rnd = random.Random(k)
            combos = rnd.sample(combos, 60)
        vals = [
            run(golds, families, lambda g, s=set(c): slipped(g, s))[0] for c in combos
        ]
        print(
            f"  {k} systematic slip(s): mean {sum(vals) / len(vals):.3f}, best {max(vals):.3f}, "
            f"worst {min(vals):.3f} over {len(vals)} choices"
        )
    single = collections.Counter()
    for c in cases:
        g = golds[c["id"]]
        if (
            c["family"] in ("F1", "F2")
            and len(g["crjson"]["manifests"]) == 1
            and sum(defect_codes(g).values()) == 1
        ):
            single[c["family"]] += 1
    print("single-manifest, single-defect assets:", dict(sorted(single.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
