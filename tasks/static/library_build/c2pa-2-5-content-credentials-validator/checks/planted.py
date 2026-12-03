"""Planted-broken validators: the staged reference validator (solution/validator) with one rule deliberately wrong,
graded against the staged private cases five times each. Each should lose mainly the family its rule belongs to, and
give the same reward every time.

- attested-time ignored: trust, validity and revocation are judged at `--now` even when a time stamp passed;
- private store as TSA anchors: certificates of the private credential store are accepted as time-stamp anchors;
- deleted read as removed: `c2pa.deleted` is checked with the rules of `c2pa.removed` (ingredients required);
- no ingredient deltas: deltas are never reported.

Run: python3 checks/planted.py [N_GRADINGS]
"""

import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TASK = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(TASK, "tests"))
sys.path.insert(0, os.path.join(TASK, "solution", "validator"))

from c2pav import report, validate
from verifier import score

NOW = dt.datetime(2027, 1, 15, tzinfo=dt.UTC)


def attested_time_ignored():
    orig = validate.Validator.validate_time_stamp

    def patched(self, *a):
        codes, _attested, tsa = orig(self, *a)
        return codes, None, tsa

    validate.Validator.validate_time_stamp = patched
    return lambda: setattr(validate.Validator, "validate_time_stamp", orig)


def private_as_tsa_anchor():
    """A time-stamp authority whose own certificate is in the private credential store is taken as trusted."""
    crypto = validate.crypto
    orig_init, orig_path = validate.Trust.__init__, crypto.build_path

    def patched_init(self, cfg):
        orig_init(self, cfg)
        for pem in cfg.get("private", []) or []:
            self.tsa.append(
                (crypto.x509.load_pem_x509_certificate(pem.encode()), None, None)
            )

    def patched_path(leaf, pool, anchors):
        if any(crypto.cert_der(a) == crypto.cert_der(leaf) for a in anchors):
            return [], leaf
        return orig_path(leaf, pool, anchors)

    validate.Trust.__init__ = patched_init
    crypto.build_path = patched_path

    def undo():
        validate.Trust.__init__ = orig_init
        crypto.build_path = orig_path

    return undo


def deleted_as_removed():
    orig = validate.Validator.validate_actions

    def patched(self, m, aurl, bucket, blab, data, actions_order, decoded):
        if isinstance(data.get("actions"), list):
            data = dict(
                data,
                actions=[
                    dict(a, action="c2pa.removed")
                    if isinstance(a, dict) and a.get("action") == "c2pa.deleted"
                    else a
                    for a in data["actions"]
                ],
            )
        return orig(self, m, aurl, bucket, blab, data, actions_order, decoded)

    validate.Validator.validate_actions = patched
    return lambda: setattr(validate.Validator, "validate_actions", orig)


def no_deltas():
    orig = validate.Validator.deltas
    validate.Validator.deltas = lambda self, t: None
    return lambda: setattr(validate.Validator, "deltas", orig)


PLANTS = {
    "attested-time ignored": attested_time_ignored,
    "private store as TSA anchors": private_as_tsa_anchor,
    "deleted read as removed": deleted_as_removed,
    "no ingredient deltas": no_deltas,
}


def grade(cases, priv):
    per, fams = {}, {}
    for c in cases:
        d = os.path.join(priv, "cases", c["id"])
        with open(os.path.join(d, c["asset"]), "rb") as f:
            data = f.read()
        with open(os.path.join(d, "trust.json")) as f:
            trust = validate.Trust(json.load(f))
        with open(os.path.join(d, "gold.json")) as f:
            gold = json.load(f)
        rep = json.loads(json.dumps(report.build_report(data, trust, NOW, "T")))
        per[c["id"]] = score.score_case(rep, gold)[:2]
        fams[c["id"]] = c["family"]
    return score.reward(per, fams)


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    priv = os.path.join(TASK, "tests", "private")
    with open(os.path.join(priv, "index.json")) as f:
        cases = json.load(f)
    base, base_fam, _ = grade(cases, priv)
    print(
        f"reference {base:.4f}  "
        + " ".join(f"{k} {v:.3f}" for k, v in base_fam.items())
    )
    bad = 0
    for name, plant in PLANTS.items():
        undo = plant()
        try:
            runs = [grade(cases, priv) for _ in range(n)]
        finally:
            undo()
        totals = {round(r[0], 9) for r in runs}
        total, fam, _ = runs[0]
        drops = {k: base_fam[k] - v for k, v in fam.items()}
        same = len(totals) == 1
        bad += not same or total >= base
        print(
            f"{name:30s} {total:.4f}  drop "
            + " ".join(f"{k} {v:.3f}" for k, v in drops.items())
            + f"  identical over {n} gradings: {same}"
        )
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
