"""Differential checks of the identity rules (RECORDS.md section 2 and the rulings).

Usage:
  python3 -I checks/identity_check.py fuzz [--rounds N]
      random CRM tables dense in shared numbers, domains, names and postcodes (with the odd forms
      people type: ports, trailing dots, fragments, upper-case hosts, other schemes, one-word and
      legal-form-only names, short or lettered numbers), with merges, unmerges, erasures by key,
      deletions and records put back, resolved by the reference service, by checks/identity_b.py
      and (when the private generator is present) by the generator; any disagreement fails.
  python3 -I checks/identity_check.py replay EXPORT_DIR PARTITIONS_JSON FEED_DIR...
      replays an export and its change feeds with every reading, taking each merge's records at the
      moment of the merge, and compares the customers after the export and after each feed with the
      generator's (PARTITIONS_JSON, written beside a draw by the generator).

A merge's customers are worked out on the records linked to the merge's two records (by a number,
web domain, name and postcode, or an earlier merge, directly or through others), which decides
them exactly as the whole table would and keeps a replay of thousands of merges quick.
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

READERS = ("reference", "second", "generator")


def parts_of(got):
    out = {}
    for r, c in got.items():
        out.setdefault(c, []).append(r)
    return sorted(sorted(v) for v in out.values())


def read(who, crm, groups):
    """The customers of one reader, as a sorted list of sorted record lists."""
    if who == "reference":
        return parts_of(reference.resolve(crm, groups))
    if who == "second":
        return identity_b.partition(identity_b.customers(crm, groups))
    return parts_of(generator.resolve(crm, groups))


def oldest(crm, rows):
    return min(rows, key=lambda r: (crm[r]["created"], r))


class Replay:
    """Keeps each reader's own merge records, each taken with that reader's own customers."""

    def __init__(self, crm):
        self.crm = {}
        self.by = {}  # normal-form key -> records on file carrying it
        self.in_merge = {}  # record -> merges in force whose group (in any reading) holds it
        self.redirect = {}
        self.readers = [w for w in READERS if w != "generator" or generator is not None]
        self.groups = {w: [] for w in self.readers}
        self.merges = []  # {"loser", "row", "undone"} aligned with every reader's groups
        for v in crm.values():
            self.put(dict(v))

    def put(self, row):
        r = row["crm_id"]
        self.delete(r)
        self.crm[r] = row
        for k in self.keys(row):
            self.by.setdefault(k, set()).add(r)

    def delete(self, r):
        row = self.crm.pop(r, None)
        if row is not None:
            for k in self.keys(row):
                self.by[k].discard(r)
        return row

    def final(self, r):
        seen = set()
        while r in self.redirect and r not in seen:
            seen.add(r)
            r = self.redirect[r]
        return r if r in self.crm else None

    def linked(self, seeds):
        """The records linked to the seeds, and the indexes of the merges among them."""
        by, in_merge = self.by, self.in_merge
        seen, todo, merges = set(), [s for s in seeds if s in self.crm], set()
        while todo:
            r = todo.pop()
            if r in seen:
                continue
            seen.add(r)
            for k in self.keys(self.crm[r]):
                todo.extend(by[k] - seen)
            for i in in_merge.get(r, ()):
                if i not in merges:
                    merges.add(i)
                    for w in self.readers:
                        todo.extend(
                            x
                            for x in self.groups[w][i]
                            if x in self.crm and x not in seen
                        )
        return seen, merges

    @staticmethod
    def keys(row):
        s = reference.signature(row)
        return [k for k in (("r", s[0]), ("d", s[1]), ("n", s[2])) if k[1]]

    def near(self, who, seeds):
        rows, merges = self.linked(seeds)
        sub = {r: self.crm[r] for r in rows}
        groups = [g for i, g in enumerate(self.groups[who]) if i in merges]
        return read(who, sub, groups)

    def merge(self, winner, loser):
        w, lo = self.final(winner), self.final(loser)
        if w is None or lo is None or w == lo:
            return
        for who in self.readers:
            both = [set(p) for p in self.near(who, [w, lo]) if w in p or lo in p]
            self.groups[who].append([w] + sorted(set().union(*both) - {lo, w}))
        self.merges.append({"loser": lo, "row": dict(self.crm[lo]), "undone": False})
        i = len(self.merges) - 1
        for who in self.readers:
            for r in self.groups[who][i]:
                self.in_merge.setdefault(r, set()).add(i)
        self.delete(lo)
        self.redirect[lo] = w

    def unmerge(self, loser):
        for i in range(len(self.merges) - 1, -1, -1):
            m = self.merges[i]
            if m["loser"] == loser and not m["undone"]:
                break
        else:
            return
        if loser in self.crm:
            return
        m["undone"] = True
        for who in self.readers:
            for r in self.groups[who][i]:
                self.in_merge.get(r, set()).discard(i)
            self.groups[who][i] = []
        self.redirect.pop(loser, None)
        self.put(dict(m["row"]))

    def erase(self, key):
        """Erase the customer whose key `key` is, as the second reading sees it."""
        if key not in self.crm:
            return
        part = next(p for p in self.near("second", [key]) if key in p)
        if oldest(self.crm, part) == key:
            for r in part:
                self.delete(r)

    def readings(self):
        return {who: read(who, self.crm, self.groups[who]) for who in self.readers}


def fuzz(rounds, seed=7):
    rng = random.Random(seed)
    bad = 0
    regs = [
        "",
        "",
        "",
        "08412337",
        "8412337",
        "0841-2337",
        "08 412 337",
        "SC104552",
        "sc 104552",
        "sc-104552",
        "01234567",
        "123",
        "AB12",
        "ni012345",
    ]
    sites = [
        "",
        "",
        "a.co.uk",
        "www.a.co.uk",
        "A.CO.UK.",
        "HTTP://WWW.A.CO.UK:8080/",
        "https://a.co.uk/#x",
        "ftp://a.co.uk",
        "b.com",
        "https://c.net/x",
        "c.net:443",
        "www.c.net./?q=1",
    ]
    names = [
        "Halden Freight Ltd",
        "HALDEN FREIGHT",
        "Orrin & Platt",
        "Orrin and Platt LLP",
        "Corvel Dental",
        "Ltd",
        "LIMITED",
        "Holdings Ltd",
        "Holdings",
        "plc plc",
    ]
    pcs = ["", "LS1 4AB", "ls14ab", "YO2 3XY"]
    for k in range(rounds):
        n = rng.randint(4, 26)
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
        for _ in range(rng.randint(0, 10)):
            live = sorted(rp.crm)
            op = rng.random()
            if op < 0.35 and len(live) > 1:
                a, b = rng.sample(live, 2)
                rp.merge(a, b)
            elif op < 0.45 and rp.merges:
                rp.unmerge(rng.choice(rp.merges)["loser"])
            elif op < 0.52 and live:
                rp.erase(rng.choice(live))
            elif op < 0.7 and live:
                r = rng.choice(live)
                gone[r] = rp.delete(r)
            elif op < 0.85 and gone:
                r = rng.choice(sorted(gone))
                rp.put(gone.pop(r))
            elif live:
                r = rng.choice(live)
                rp.put(
                    dict(rp.crm[r], reg_no=rng.choice(regs), website=rng.choice(sites))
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
            elif c["op"] == "unmerge":
                rp.unmerge(c["loser"])
            elif c["op"] == "erase":
                rp.erase(c["customer"])
            elif c["op"] == "delete":
                rp.delete(c["id"])
            else:
                rp.put({k: "" if v is None else str(v) for k, v in c["record"].items()})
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
