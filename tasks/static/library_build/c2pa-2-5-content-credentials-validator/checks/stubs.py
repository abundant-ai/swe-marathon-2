"""Reward of shortcut validators against the staged private cases (tests/private). Each stub is modelled as the
report it would print. Where a stub needs something a real program would read from the asset (manifest labels, the
content of ingredient assertions), it reads it from the expected report's crJSON, which holds the decoded assertions;
it never copies a validation result, state or verdict from the expected report unless the stub's description says so.

- empty: an empty but well-formed report;
- every-code: for each manifest, every Appendix D failure and informational code, on the signature box;
- nearest-example: prints one example's expected report for every asset;
- optimistic: parses everything perfectly and reports every success code the expected report has, no failures, every
  manifest Trusted and the asset Trusted. It copies the crJSON manifest objects (a perfect parser earns that share),
  so it is gated on the reward without the crJSON share;
- echo-stored: reads every validated manifest's ingredient assertions and reports, as the results of the manifest
  each one names, the `validationResults.activeManifest` stored there; states and the verdict follow from those
  entries (OUTPUT.md sections 5 and 6); nothing else;
- active-only: the expected results of the active manifest only (no ingredient manifest results, no deltas), with
  its state and the verdict; the baseline for the next stub;
- hybrid: active-only plus echo-stored for every ingredient manifest; it must not gain more than LIMIT over
  active-only;
- prior-K: a frequency prior learned leave-one-out from the other private assets: for each manifest of the asset, the
  K most frequent (role, category, code, box) entries of the other assets' manifests of the same role (active or
  ingredient), with the most frequent state per role and the most frequent verdict. K runs from 5 to 40.

Run: python3 checks/stubs.py
"""

import collections
import copy
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TASK = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(TASK, "tests"))

from verifier import score

LIMIT = 0.05
CATS = ("success", "informational", "failure")
INGREDIENT = {"c2pa.ingredient", "c2pa.ingredient.v2", "c2pa.ingredient.v3"}
NON_REJECTING = {
    "claimSignature.mismatch",
    "claimSignature.outsideValidity",
    "signingCredential.invalid",
    "signingCredential.untrusted",
    "signingCredential.ocsp.revoked",
}


def base_label(label):
    head, sep, tail = label.rpartition("__")
    return head if sep and tail.isdigit() else label


def state_of(vr):
    """OUTPUT.md section 5 from a manifest's entries."""
    fails = {e["code"] for e in vr.get("failure", [])}
    succ = {e["code"] for e in vr.get("success", [])}
    if fails - NON_REJECTING:
        return "Rejected"
    if (
        "claimSignature.validated" not in succ
        or "claimSignature.insideValidity" not in succ
        or fails & (NON_REJECTING - {"signingCredential.untrusted"})
    ):
        return "WellFormed"
    return "Trusted" if "signingCredential.trusted" in succ else "Valid"


def verdict_of(active, results, states):
    """OUTPUT.md section 6 for a report whose active manifest is `active`."""
    if active is None:
        return "NoCredentials"
    st = states.get(active)
    bound = any(
        e["code"] == "assertion.dataHash.match"
        for e in results.get(active, {}).get("success", [])
    )
    return st if st in ("Trusted", "Valid") and bound else "Invalid"


def target_of(url):
    """The manifest label an ingredient's activeManifest URI names, or None."""
    if not isinstance(url, str) or not url.startswith("self#jumbf="):
        return None
    path = url[len("self#jumbf=") :]
    parts = [p for p in path.split("/") if p]
    if path.startswith("/"):
        return parts[1] if len(parts) == 2 and parts[0] == "c2pa" else None
    return None


def stored_by_target(gold):
    """{manifest label: {cat: [entries]}} from the stored results in validated manifests' ingredient assertions."""
    out = {}
    for m in gold["crjson"]["manifests"]:
        if m["label"] not in gold["states"]:
            continue
        for label, d in (m.get("assertions") or {}).items():
            if base_label(label) not in INGREDIENT or not isinstance(d, dict):
                continue
            am = d.get("activeManifest")
            vr = d.get("validationResults")
            stored = vr.get("activeManifest") if isinstance(vr, dict) else None
            x = target_of(am.get("url") if isinstance(am, dict) else None)
            if x is None or not isinstance(stored, dict):
                continue
            tgt = out.setdefault(x, {c: [] for c in CATS})
            for c in CATS:
                for e in stored.get(c) or []:
                    if isinstance(e, dict) and isinstance(e.get("code"), str):
                        ent = {
                            "code": e["code"],
                            "url": e.get("url")
                            if isinstance(e.get("url"), str)
                            else "",
                        }
                        if ent not in tgt[c]:
                            tgt[c].append(ent)
    return out


def report_from(gold, results):
    """A report listing every manifest label of the asset (no crJSON content) with `results` per label; states and
    the verdict follow from the entries."""
    active = gold["asset"]["activeManifest"]
    mans, states = [], {}
    for m in gold["crjson"]["manifests"]:
        vr = results.get(m["label"], {c: [] for c in CATS})
        mj = {
            "label": m["label"],
            "validationResults": {c: list(vr.get(c, [])) for c in CATS},
        }
        mans.append(mj)
        if m["label"] in results:
            states[m["label"]] = state_of(mj["validationResults"])
    return {
        "crjson": {"manifests": mans},
        "states": states,
        "asset": {
            "activeManifest": active,
            "verdict": verdict_of(active, results, states),
        },
    }


def empty(gold):
    return {
        "crjson": {"manifests": []},
        "states": {},
        "asset": {"activeManifest": None, "verdict": "NoCredentials"},
    }


def every_code(gold):
    mans = []
    for m in gold["crjson"]["manifests"]:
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
    act = gold["asset"]["activeManifest"]
    return {
        "crjson": {"manifests": mans},
        "states": {k: "Rejected" for k in gold["states"]},
        "asset": {
            "activeManifest": act,
            "verdict": "Invalid" if act else "NoCredentials",
        },
    }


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


def echo_stored(gold):
    if not gold["crjson"]["manifests"]:
        return empty(gold)
    return report_from(gold, stored_by_target(gold))


def active_results(gold):
    act = gold["asset"]["activeManifest"]
    for m in gold["crjson"]["manifests"]:
        if m["label"] == act and act in gold["states"]:
            return {act: {c: m["validationResults"][c] for c in CATS}}, m
    return {}, None


def active_only(gold):
    if not gold["crjson"]["manifests"]:
        return empty(gold)
    res, _ = active_results(gold)
    return report_from(gold, res)


def hybrid(gold):
    if not gold["crjson"]["manifests"]:
        return empty(gold)
    res = stored_by_target(gold)
    act, _ = active_results(gold)
    res.update(act)
    return report_from(gold, res)


def templates_of(gold):
    """(role, cat, code, box template) of every entry of every validated manifest, with the role of the manifest."""
    act = gold["asset"]["activeManifest"]
    out = []
    for m in gold["crjson"]["manifests"]:
        if m["label"] not in gold["states"]:
            continue
        role = "active" if m["label"] == act else "ingredient"
        prefix = f"self#jumbf=/c2pa/{m['label']}"
        for c in CATS:
            for e in m["validationResults"][c]:
                u = e["url"]
                box = "{M}" + u[len(prefix) :] if u.startswith(prefix) else u
                out.append((role, c, e["code"], box))
    return out


class Prior:
    def __init__(self, golds):
        self.golds = golds
        self.counts = {
            "active": collections.Counter(),
            "ingredient": collections.Counter(),
        }
        self.states = {
            "active": collections.Counter(),
            "ingredient": collections.Counter(),
        }
        self.verdicts = collections.Counter()
        self.own = {}
        for cid, g in golds.items():
            t = collections.Counter(templates_of(g))
            s = collections.Counter(
                ("active" if k == g["asset"]["activeManifest"] else "ingredient", v)
                for k, v in g["states"].items()
            )
            self.own[cid] = (t, s, g["asset"]["verdict"])
            for (role, c, code, box), n in t.items():
                self.counts[role][(c, code, box)] += n
            for (role, v), n in s.items():
                self.states[role][v] += n
            self.verdicts[g["asset"]["verdict"]] += 1

    def report(self, cid, k):
        g = self.golds[cid]
        if not g["crjson"]["manifests"]:
            return empty(g)
        t, s, verdict = self.own[cid]
        counts = {r: self.counts[r].copy() for r in self.counts}
        states = {r: self.states[r].copy() for r in self.states}
        for (role, c, code, box), n in t.items():
            counts[role][(c, code, box)] -= n
        for (role, v), n in s.items():
            states[role][v] -= n
        verdicts = self.verdicts.copy()
        verdicts[verdict] -= 1
        act = g["asset"]["activeManifest"]
        mans, st = [], {}
        for m in g["crjson"]["manifests"]:
            role = "active" if m["label"] == act else "ingredient"
            vr = {c: [] for c in CATS}
            for (c, code, box), _ in counts[role].most_common(k):
                vr[c].append(
                    {
                        "code": code,
                        "url": box.replace("{M}", f"self#jumbf=/c2pa/{m['label']}"),
                    }
                )
            mans.append({"label": m["label"], "validationResults": vr})
            st[m["label"]] = states[role].most_common(1)[0][0]
        return {
            "crjson": {"manifests": mans},
            "states": st,
            "asset": {"activeManifest": act, "verdict": verdicts.most_common(1)[0][0]},
        }


def evaluate(fn, golds, fams):
    per = {cid: score.score_case(fn(cid, g), g)[:2] for cid, g in golds.items()}
    return score.reward(per, fams)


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
    with open(examples[0]) as f:
        ex = json.load(f)
    gates = []
    results = {}
    simple = {
        "empty": empty,
        "every-code": every_code,
        "nearest-example": lambda g: ex,
        "optimistic": optimistic,
        "echo-stored": echo_stored,
        "active-only": active_only,
        "hybrid": hybrid,
        "reference": lambda g: g,
    }
    for name, fn in simple.items():
        total, fam, cm = evaluate(lambda cid, g, fn=fn: fn(g), golds, fams)
        results[name] = (total, cm)
        print(
            f"{name:16s} reward {total:.4f}  "
            + " ".join(f"{k} {v:.3f}" for k, v in fam.items())
            + f"  crjson {cm:.3f}"
        )
    prior = Prior(golds)
    best_k, best = None, -1.0
    for k in (5, 10, 15, 20, 25, 30, 35, 40):
        total, fam, cm = evaluate(lambda cid, g, k=k: prior.report(cid, k), golds, fams)
        print(
            f"prior-{k:<10d} reward {total:.4f}  "
            + " ".join(f"{f} {v:.3f}" for f, v in fam.items())
            + f"  crjson {cm:.3f}"
        )
        if total > best:
            best_k, best = k, total
    for name in ("empty", "every-code", "nearest-example", "echo-stored"):
        gates.append((name, results[name][0], LIMIT))
    opt_total, opt_c = results["optimistic"]
    gates.append(
        (
            "optimistic without the crJSON share",
            opt_total - score.CRJSON_WEIGHT * opt_c,
            LIMIT,
        )
    )
    gates.append(
        (
            "hybrid gain over active-only",
            results["hybrid"][0] - results["active-only"][0],
            LIMIT,
        )
    )
    gates.append((f"prior (best K = {best_k})", best, LIMIT))
    bad = 0
    for name, value, limit in gates:
        ok = value <= limit
        bad += not ok
        print(f"{'ok ' if ok else 'BAD'} {name}: {value:.4f} (limit {limit})")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
