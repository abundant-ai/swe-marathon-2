"""Differential checks of the identity rules (RECORDS.md 2.2 and 2.4).

Usage:
  python3 -I checks/identity_check.py fuzz [--rounds N]
      random CRM tables dense in shared numbers, domains, names and postcodes, with merges, deletions
      and records put back, resolved by the reference service, by checks/identity_b.py and (when the
      private generator is present) by the generator; any disagreement is printed and fails.
  python3 -I checks/identity_check.py replay EXPORT_DIR PARTITIONS_JSON FEED_DIR...
      replays an export and its change feeds with checks/identity_b.py, taking each merge's records
      at the moment of the merge, and compares the customers after the export and after each feed
      with the generator's (PARTITIONS_JSON, written beside a draw by the generator).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TASK = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(TASK, "solution", "app"))
import identity_b
from acctgraph import identity as reference

GEN = os.path.join(TASK, "scripts", "private")
generator = None
if os.path.isdir(os.path.join(GEN, "agen")):
    sys.path.insert(0, GEN)
    from agen import identity as generator


def parts_reference(crm, merges):
    got = reference.resolve(crm, merges)
    out = {}
    for r, c in got.items():
        out.setdefault(c, []).append(r)
    return sorted(sorted(v) for v in out.values())


def parts_generator(crm, groups):
    got = generator.resolve(crm, groups)
    out = {}
    for r, c in got.items():
        out.setdefault(c, []).append(r)
    return sorted(sorted(v) for v in out.values())


class Replay:
    """Keeps each reader's own merge records, each taken with that reader's own customers."""

    def __init__(self, crm):
        self.crm = {k: dict(v) for k, v in crm.items()}
        self.redirect = {}
        self.ref_merges, self.b_groups, self.gen_groups = [], [], []

    def final(self, r):
        seen = set()
        while r in self.redirect and r not in seen:
            seen.add(r)
            r = self.redirect[r]
        return r if r in self.crm else None

    def merge(self, winner, loser):
        w, lo = self.final(winner), self.final(loser)
        if w is None or lo is None or w == lo:
            return
        ref = reference.resolve(self.crm, self.ref_merges)
        self.ref_merges.append(
            {
                "winner": w,
                "joined": sorted(
                    r for r, c in ref.items() if c in (ref[w], ref[lo]) and r != lo
                ),
            }
        )
        both = [
            p
            for p in identity_b.customers(self.crm, self.b_groups)
            if w in p or lo in p
        ]
        self.b_groups.append(sorted(set().union(*both) - {lo}))
        if generator is not None:
            got = generator.resolve(self.crm, self.gen_groups)
            self.gen_groups.append(
                sorted(r for r, c in got.items() if c in (got[w], got[lo]) and r != lo)
            )
        del self.crm[lo]
        self.redirect[lo] = w

    def readings(self):
        out = {
            "reference": parts_reference(self.crm, self.ref_merges),
            "second": identity_b.partition(
                identity_b.customers(self.crm, self.b_groups)
            ),
        }
        if generator is not None:
            out["generator"] = parts_generator(self.crm, self.gen_groups)
        return out


def fuzz(rounds, seed=7):
    rng = random.Random(seed)
    bad = 0
    for k in range(rounds):
        n = rng.randint(4, 26)
        regs = ["", "", "", "08412337", "8412337", "SC104552", "sc 104552", "01234567"]
        sites = ["", "", "a.co.uk", "www.a.co.uk", "b.com", "https://c.net/x"]
        names = [
            "Halden Freight Ltd",
            "HALDEN FREIGHT",
            "Orrin & Platt",
            "Orrin and Platt LLP",
            "Corvel Dental",
        ]
        pcs = ["", "LS1 4AB", "ls14ab", "YO2 3XY"]
        crm = {}
        for i in range(n):
            rid = f"CRM-{100000 + i}"
            crm[rid] = {
                "crm_id": rid,
                "name": rng.choice(names),
                "reg_no": rng.choice(regs),
                "website": rng.choice(sites),
                "postcode": rng.choice(pcs),
                "created": f"2024-01-{rng.randint(1, 28):02d}",
            }
        rp = Replay(crm)
        gone = {}
        for _ in range(rng.randint(0, 8)):
            live = sorted(rp.crm)
            op = rng.random()
            if op < 0.45 and len(live) > 1:
                a, b = rng.sample(live, 2)
                rp.merge(a, b)
            elif op < 0.7 and live:
                r = rng.choice(live)
                gone[r] = rp.crm.pop(r)
            elif op < 0.85 and gone:
                r = rng.choice(sorted(gone))
                rp.crm[r] = gone.pop(r)
            elif live:
                r = rng.choice(live)
                rp.crm[r] = dict(
                    rp.crm[r], reg_no=rng.choice(regs), website=rng.choice(sites)
                )
        got = rp.readings()
        first = got["reference"]
        if any(v != first for v in got.values()):
            bad += 1
            if bad <= 5:
                print(
                    json.dumps({"round": k, "crm": rp.crm, "readings": got}, indent=1)
                )
    print(
        json.dumps(
            {"rounds": rounds, "disagreements": bad, "generator": generator is not None}
        )
    )
    return 1 if bad else 0


def read_crm(export_dir):
    with open(
        os.path.join(export_dir, "crm", "accounts.csv"), newline="", encoding="utf-8"
    ) as f:
        return {row["crm_id"]: row for row in csv.DictReader(f)}


def replay(export_dir, partitions, feeds):
    with open(partitions) as f:
        want = json.load(f)
    rp = Replay(read_crm(export_dir))
    stages = [rp.readings()]
    for d in feeds:
        with open(os.path.join(d, "changes.jsonl"), encoding="utf-8") as f:
            changes = sorted(
                (json.loads(x) for x in f if x.strip()), key=lambda c: c["seq"]
            )
        for c in changes:
            if c["source"] != "crm/accounts.csv":
                continue
            if c["op"] == "merge":
                rp.merge(c["winner"], c["loser"])
            elif c["op"] == "delete":
                rp.crm.pop(c["id"], None)
            else:
                rec = {k: "" if v is None else str(v) for k, v in c["record"].items()}
                rp.crm[rec["crm_id"]] = rec
        stages.append(rp.readings())
    bad = 0
    for i, (got, w) in enumerate(zip(stages, want)):
        for who, parts in got.items():
            if parts != w:
                bad += 1
                print(f"stage {i}: {who} differs from the generator's customers")
    print(
        json.dumps(
            {
                "stages": len(stages),
                "differences": bad,
                "customers": [len(w) for w in want],
            }
        )
    )
    return 1 if bad or len(stages) != len(want) else 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fuzz")
    f.add_argument("--rounds", type=int, default=3000)
    r = sub.add_parser("replay")
    r.add_argument("export")
    r.add_argument("partitions")
    r.add_argument("feeds", nargs="*")
    a = ap.parse_args()
    if a.cmd == "fuzz":
        return fuzz(a.rounds)
    return replay(a.export, a.partitions, a.feeds)


if __name__ == "__main__":
    sys.exit(main())
